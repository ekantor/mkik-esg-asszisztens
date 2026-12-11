from io import BytesIO
import json
import logging
import shutil
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, is_zipfile
import re
import time
import unicodedata

from flask import Blueprint, Response, jsonify, render_template, request, send_file

from .company import CAT, COMPANIES, DERIVED, FIELDS, PACKAGE, Company, MixedCompanies, finalize, num, review_defaults, typed
from .documents import MAX_FILE, load_document
from .model import ChatModel, ModelError
from .reports import questionnaire_pdf, report_pdf
from .vsme_export import vsme_xlsx

site=Blueprint('company',__name__)
log=logging.getLogger(__name__)
STORE=TemporaryDirectory(prefix='mkik-poc-')
ALLOWED={'.pdf','.xlsx','.json','.png','.jpg','.jpeg','.xml'}
SAMPLE_DIR=Path(__file__).resolve().parents[1]/'versenyanyag/MKIK_ESG_versenyzoi_csomag/mintacegek'


DEPENDENCIES = {
    'E08': ['E01','E02','E03','E04','E05','E06','E07'], 'E09':['E02','green'],
    'E10':['E08','E09'], 'E11':['E09','E08'], 'G01':['E03','E05','E06','E07'],
    'G02':['E01','E04'], 'G03':['G01','G02'], 'G04':['G03','revenue'],
    'M04':['M03','M01'], 'S04':['S01','S03'], 'H07':['H04','H01'],
}
REPORT_QUESTIONS = {
    'B1':'Milyen fenntarthatósági tanúsítványokkal rendelkezik a cég?',
    'B2':'Mely szabályzatok nyilvánosak, milyen intézkedéseket terveztek?',
    'B4':'Jelentetek szennyezőanyag-kibocsátást? Ha igen, mely anyagból mennyit?',
    'B6':'Érintett-e vízstresszes terület? Ha igen, mekkora az ottani vízfogyasztás?',
    'B7':'Milyen körforgásos gyakorlatokat alkalmaztok?',
    'B8':'Hogyan oszlik meg az év végi létszám országonként?',
}

PROFILE_LABELS = {'jogi_forma':'Jogi forma','fo_tevekenyseg_teaor08':'TEÁOR',
                  'orszag':'Működési ország','cimek':'Telephelyek','merlegfoosszeg_mft':'Mérlegfőösszeg (millió Ft)'}


def report_questions(draft):
    missing = {key: 'B1 · '+title for key,title in PROFILE_LABELS.items() if not draft.get('profile',{}).get(key)}
    return {**missing, **REPORT_QUESTIONS}


def files():
    uploads=[f for f in request.files.getlist('docs') if f.filename]
    if not uploads:
        if request.form.get('sample')!='yes':
            raise ValueError('Válassz fájlokat, mappát vagy mintacéggel történő indítást.')
        root=Path(os.getenv('SAMPLE_DIR',SAMPLE_DIR))
        folder=next(root.glob(request.form['cid']+'_*'),None)
        if folder is None:
            raise ValueError('Ehhez a céghez nincs beépített minta.')
        for p in sorted(folder.rglob('*')):
            if p.is_file() and p.suffix.lower() in ALLOWED:
                yield str(p.relative_to(folder)),p.read_bytes()
        return
    total=0
    for f in uploads:
        if f.filename.lower().endswith('.zip'):
            archive = BytesIO(f.read())
            if not is_zipfile(archive):
                raise ValueError('A ZIP-fájl sérült.')
            with ZipFile(archive) as z:
                if len(z.infolist())>1000:
                    raise ValueError('Túl sok fájl a ZIP-ben.')
                for i in z.infolist():
                    if Path(i.filename).suffix.lower() not in ALLOWED or '__MACOSX' in i.filename:
                        continue
                    total+=i.file_size
                    if i.file_size>MAX_FILE or total>80*1024**2:
                        raise ValueError('A kibontott csomag túl nagy.')
                    yield i.filename,z.read(i)
        elif Path(f.filename).suffix.lower() in ALLOWED:
            data=f.read(MAX_FILE+1)
            if len(data)>MAX_FILE:
                raise ValueError('Túl nagy fájl: '+f.filename)
            total += len(data)
            if total > 80 * 1024**2:
                raise ValueError('A csomag túl nagy.')
            yield f.filename,data


@site.before_app_request
def expire_drafts():
    cleanup_drafts()


@site.get('/')
def home():
    m=ChatModel()
    return render_template('company.html', companies=CAT['cegek'], catalog=FIELDS, model=m.model, host=m.hostname,
                           flag_labels={a['kod']: a['jelentes'] for a in CAT['anomalia_kodok']},
                           ready=bool(m.key) or not m.openai, local=m.local)


@site.post('/company/import')
def process():
    cid = request.form.get('cid') if request.form.get('sample') == 'yes' else None
    if (request.form.get('sample') == 'yes' and cid not in COMPANIES) or request.headers.get('X-MKIK')!='1':
        return jsonify(error='Hibás cég vagy kérés.'),400
    mode = request.form.get('processing_mode', 'hybrid' if request.form.get('ai') == 'on' else 'local')
    if mode not in {'local', 'hybrid', 'llm'}:
        return jsonify(error='Ismeretlen feldolgozási mód.'), 400
    # Multipart streams are closed at request teardown, before the response is iterated.
    try:
        documents = [(name, data) for name, data in files() if 'referencia' not in name.lower()]
    except (ValueError, OSError, BadZipFile) as e:
        return jsonify(error=str(e)[:250]), 400
    events = import_events(cid, mode, documents)
    if request.accept_mimetypes.best_match(['application/json', 'application/x-ndjson']) == 'application/x-ndjson':
        response = Response(
            (json.dumps(event, ensure_ascii=False) + '\n' for event in events),
            mimetype='application/x-ndjson',
        )
        response.headers.update({'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
        return response
    for event in events:
        if event['type'] == 'error':
            return jsonify(error=event['error']), 400
        if event['type'] == 'result':
            return jsonify(event['draft'])


def friendly(error):
    """Felhasználónak szóló magyar hibaüzenet; a technikai részlet a szervernaplóba kerül."""
    if isinstance(error, (ValueError, ModelError)):
        return str(error)[:250]
    return 'A dokumentum nem dolgozható fel automatikusan (' + type(error).__name__ + '). Add meg kézzel az érintett adatot.'


def cleanup_drafts(max_age=2 * 3600):
    """A feldolgozott vázlatok legfeljebb két óráig maradnak a szerver ideiglenes mappájában."""
    now = time.time()
    for path in Path(STORE.name).iterdir():
        if not re.fullmatch('[a-f0-9]{32}', path.name):
            continue
        try:
            if now - path.stat().st_mtime > max_age:
                path.unlink(missing_ok=True)
                shutil.rmtree(path.with_name(path.name + '-sources'), ignore_errors=True)
        except FileNotFoundError:
            continue


def import_events(cid, mode, documents):
    c = Company(cid)
    folder = None
    saved = False
    try:
        model = ChatModel() if mode != 'local' else None
        if mode == 'llm' and model.openai and not model.key:
            raise ValueError('Az LLM-feldolgozáshoz állítsd be az OpenAI-kulcsot a szerveren.')
        count = len(documents)
        if count == 0:
            raise ValueError('Üres csomag vagy nem támogatott fájlformátum.')
        token = uuid4().hex
        folder = Path(STORE.name) / (token + '-sources')
        folder.mkdir()
        names = []
        used = set()
        for index, (name, data) in enumerate(documents, 1):
            while name in used:
                name = f'{index}/{name}'
            used.add(name)
            names.append(name)
            (folder / str(index)).write_bytes(data)
            yield {'type': 'progress', 'index': index, 'count': count, 'filename': Path(name).name}
            try:
                c.ingest(name, data, model, llm_only=mode == 'llm')
            except MixedCompanies:
                raise
            except Exception as e:  # egy hibás dokumentum ne állítsa le a teljes csomagot
                log.warning('Dokumentum feldolgozási hiba: %s', name, exc_info=True)
                c.warnings.append(f'{name} · {friendly(e)}')
                c.failed.append(name)
        yield {'type': 'finalizing', 'count': count}
        draft = c.finish()
        draft['documents'] = names
        draft['processing_mode'] = mode
        pending = folder / 'draft.json'
        pending.write_text(json.dumps(draft))
        pending.replace(Path(STORE.name) / token)
        saved = True
    except Exception as e:  # a hibát a felületen magyarul jelezzük
        log.exception('Csomagfeldolgozási hiba')
        yield {'type': 'error', 'error': friendly(e)}
        return
    finally:
        if folder is not None and not saved:
            shutil.rmtree(folder, ignore_errors=True)
    yield {'type': 'result', 'draft': dict(
        token=token, count=count, processing_mode=mode, company_id=c.cid, company_source=c.company_source,
        defaults=review_defaults(draft), values=draft['ertekek'], warnings=draft['warnings'],
        documents=names, fuel_checks=draft['fuel_checks'], report_questions=report_questions(draft),
        revenue_source=draft['revenue_source'], sources=draft['forrasok'], flags=draft['anomaliak'], evidence=draft['evidence'], revenue=c.revenue,
        fields=[v for k, v in FIELDS.items() if k not in DERIVED],
    )}


@site.get('/company/source/<token>/<int:index>', defaults={'page':None})
@site.get('/company/source/<token>/<int:index>/page/<int:page>')
def source_document(token,index,page):
    if not re.fullmatch('[a-f0-9]{32}',token):
        return '',404
    root = Path(STORE.name)
    try:
        draft = json.loads((root/token).read_text())
        names = draft['documents']
        if not 1 <= index <= len(names):
            return '',404
        path = root/(token+'-sources')/str(index)
        filename = Path(names[index-1]).name
        if page is None:
            response = send_file(path, as_attachment=True, download_name=filename, mimetype='application/octet-stream')
        else:
            if not any(c['document']==names[index-1] and c['page']==f'oldal:{page}'
                       for c in draft.get('fuel_checks', [])):
                return '',404
            document = load_document(filename, path.read_bytes(), llm_only=draft.get('processing_mode') == 'llm')
            image = document.images[f'oldal:{page}']
            response = send_file(BytesIO(image), mimetype='image/jpeg')

        response.headers.update({'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})
        return response
    except (OSError, KeyError):
        return '',404


@site.get('/company/method/<kind>')
def method(kind):
    names = {'rules':'modszertan.md','factors':'emisszios_tenyezok_verseny_konvencio.json'}
    if kind not in names:
        return '',404
    return send_file(PACKAGE/'tamogato_anyagok'/names[kind],mimetype='text/plain; charset=utf-8')


def required_checks(draft, answers, green, notes):
    required = {'revenue','C02'}
    defaults = review_defaults(draft)
    if green is None or num(green) == defaults['green']:
        required.add('green')
    for key, default in defaults['fields'].items():
        value = answers.get(key,default)
        same = value is default if type(default) is bool else num(value)==default
        if same:
            required.add(key)
    required.update(key for key in report_questions(draft) if not notes.get(key,'').strip())
    return required


@site.post('/company/preview',defaults={'preview':True})
@site.post('/company/export',defaults={'preview':False})
def export(preview):
    d=request.get_json(silent=True)
    if not isinstance(d, dict):
        return jsonify(error='Hibás ellenőrzési adatok.'),400
    token=str(d.get('token',''))
    if len(token)!=32 or not all(c in '0123456789abcdef' for c in token):
        return jsonify(error='Érvénytelen feldolgozás.'),400
    try:
        draft=json.loads((Path(STORE.name)/token).read_text())
        cid = d.get('company_id') or draft['ceg']
        if not preview and cid not in COMPANIES:
            raise ValueError('Válaszd ki, melyik versenycéghez tartoznak a dokumentumok.')
        if draft['ceg'] and cid != draft['ceg']:
            raise ValueError('A választott cég eltér a dokumentumokban azonosított cégtől.')
        draft['ceg'] = cid
        answers = d.get('answers',{})
        notes = d.get('notes',{})
        checks = d.get('confirmed',[])
        if not isinstance(answers,dict) or not isinstance(notes,dict) or not isinstance(checks,list):
            raise ValueError('Hibás ellenőrzési adatok.')
        if any(k not in report_questions(draft) or not isinstance(v,str) or len(v)>1200 for k,v in notes.items()):
            raise ValueError('Hibás jelentéskiegészítés.')
        confirmed = set(checks)
        exact = {}
        defaults = review_defaults(draft)
        revenue = defaults['revenue'] if d.get('revenue') is None else d['revenue']
        green = defaults['green'] if d.get('green') is None else d['green']
        result = finalize(draft, answers,revenue,green,trace=exact,confirmed=confirmed)
        required = required_checks(draft, answers, d.get('green'), notes)
        if preview:
            sources = dict(result['forrasok'])
            for key in answers:
                if key in draft['ertekek']:
                    sources[key] += '\nEredeti beolvasás: '+str(draft['ertekek'][key])+'\n'+draft['forrasok'][key]
            sources['revenue'] = draft.get('revenue_source') or 'Forrás nélküli példaárbevétel'
            if num(revenue)!=num(defaults['revenue']):
                sources['revenue'] = 'Kézzel megadott árbevétel. Eredeti adat:\n'+sources['revenue']
            sources['green'] = 'Kézzel megadott mennyiség' if num(green) else 'Forrás nélküli alapérték'
            return jsonify(values=result['ertekek'],exact=dict(exact,revenue=str(revenue),green=str(green)),
                           sources=sources, dependencies=DEPENDENCIES,required=sorted(required))
        missing = required - confirmed
        if missing:
            raise ValueError('Külön megerősítés szükséges: '+', '.join(sorted(missing)))
        accepted = d.get('confirmed_anomalies',[])
        if not isinstance(accepted,list) or set(accepted) != set(draft['anomaliak']):
            raise ValueError('Minden felismert anomáliát külön meg kell erősíteni.')
        if d.get('approved') is not True:
            raise ValueError('A végső jóváhagyás szükséges az exporthoz.')
        if d.get('format') not in ('json', 'zip', None):
            raise ValueError('Ismeretlen exportformátum.')
        previous = d.get('previous')
        if previous is not None:
            if not isinstance(previous, dict) or any(k not in FIELDS for k in previous):
                raise ValueError('Az előző évi fájl nem MKIK-adatfájl.')
            previous = {k: typed(k, v) for k, v in previous.items() if v is not None}
    except (ValueError,TypeError,KeyError,ArithmeticError,OSError) as e:
        return jsonify(error=str(e)[:300]),400
    encoded=json.dumps(result,ensure_ascii=False,indent=2).encode()
    company=COMPANIES[result['ceg']]
    stem=f"MKIK-ESG-2025-{result['ceg']}-{slug(company)}"
    if d.get('format')=='json':
        return send_file(BytesIO(encoded),download_name=stem+'.json',as_attachment=True,mimetype='application/json')
    profile = {key: (draft.get('profile', {}).get(key) or notes.get(key, '').strip())
               for key in PROFILE_LABELS}
    profile_rows = [(label, profile[key]) for key, label in PROFILE_LABELS.items()]
    profile_rows.append(('Nettó árbevétel (millió Ft)', str(num(revenue))))
    disclosures = {key: (title, notes.get(key, '').strip()) for key, title in REPORT_QUESTIONS.items()}
    buf=BytesIO()
    with ZipFile(buf,'w') as z:
        z.writestr('kimenet.json',encoded)
        z.writestr('jelentes.pdf',report_pdf(company,result,draft.get('evidence'),previous,
                                           profile=profile_rows, disclosures=disclosures))
        z.writestr('kerdoiv.pdf',questionnaire_pdf(company,result))
        z.writestr('vsme_alapmodul.xlsx',vsme_xlsx(company,result,num(revenue),disclosures=disclosures,profile=profile_rows[:-1]))
    buf.seek(0)
    return send_file(buf,download_name=stem+'.zip',as_attachment=True,mimetype='application/zip')


def slug(text):
    folded=unicodedata.normalize('NFKD',text)
    return re.sub(r'[^A-Za-z0-9]+','_',''.join(c for c in folded if not unicodedata.combining(c))).strip('_')
