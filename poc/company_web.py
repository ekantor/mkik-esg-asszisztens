from io import BytesIO
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, is_zipfile
from xml.sax.saxutils import escape

from flask import Blueprint, Response, jsonify, render_template, request, send_file
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
import reportlab

from .company import COMPANIES, MixedCompanies, CAT, DERIVED, FIELDS, QUESTIONS, Company, finalize, review_defaults, num, PACKAGE, resource
from .documents import MAX_FILE, load_document
from .model import ChatModel

site=Blueprint('company',__name__)
STORE=TemporaryDirectory(prefix='mkik-poc-')
ALLOWED={'.pdf','.xlsx','.json','.png','.jpg','.jpeg'}
SAMPLE_DIR=Path(__file__).resolve().parents[1]/'versenyanyag/MKIK_ESG_versenyzoi_csomag/mintacegek'


DEPENDENCIES = {
    'E08': ['E01','E02','E03','E04','E05','E06','E07'], 'E09':['E02','green'],
    'E10':['E08','E09'], 'E11':['E09','E08'], 'G01':['E03','E05','E06','E07'],
    'G02':['E01','E04'], 'G03':['G01','G02'], 'G04':['G03','revenue'],
    'M04':['M03','M01'], 'S04':['S01','S03'], 'H07':['H04','H01'],
}
SECTIONS = resource('tamogato_anyagok/vsme_alapmodul_adatpontok_egyszerusitett.json')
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
        import os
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


@site.get('/')
def home():
    m=ChatModel()
    return render_template('company.html', companies=CAT['cegek'], catalog=FIELDS, model=m.model, host=m.hostname,
                           flag_labels={a['kod']: a['jelentes'] for a in CAT['anomalia_kodok']},
                           ready=bool(m.key) or not m.openai)


@site.post('/company/import')
def process():
    cid = request.form.get('cid') if request.form.get('sample') == 'yes' else None
    if (request.form.get('sample') == 'yes' and cid not in COMPANIES) or request.headers.get('X-MKIK')!='1':
        return jsonify(error='Hibás cég vagy kérés.'),400
    use_ai = request.form.get('ai') == 'on'
    # Multipart streams are closed at request teardown, before the response is iterated.
    try:
        documents = [(name, data) for name, data in files() if 'referencia' not in name.lower()]
    except Exception as e:
        return jsonify(error=str(e)[:250]), 400
    events = import_events(cid, use_ai, documents)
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


def import_events(cid, use_ai, documents):
    c = Company(cid)
    try:
        model = ChatModel() if use_ai else None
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
                c.ingest(name,data,model)
            except MixedCompanies:
                raise
            except Exception as e:
                c.warnings.append(f'{name} · {str(e)[:250]}')
        yield {'type': 'finalizing', 'count': count}
        draft = c.finish()
        draft['documents'] = names
        (Path(STORE.name) / token).write_text(json.dumps(draft))
    except Exception as e:
        yield {'type': 'error', 'error': str(e)[:250]}
        return
    yield {'type': 'result', 'draft': dict(
        token=token, count=count, company_id=c.cid, company_source=c.company_source,
        defaults=review_defaults(draft), values=draft['ertekek'], warnings=draft['warnings'],
        documents=names, fuel_checks=draft['fuel_checks'], report_questions=report_questions(draft), sources=draft['forrasok'], flags=draft['anomaliak'], evidence=draft['evidence'], revenue=c.revenue,
        fields=[v for k, v in FIELDS.items() if k not in DERIVED],
    )}


def pdf(title,lines):
    buf=BytesIO()
    style=getSampleStyleSheet()['BodyText']
    font=Path(reportlab.__file__).parent/'fonts/Vera.ttf'
    pdfmetrics.registerFont(TTFont('Vera',str(font)))
    style.fontName='Vera'
    story=[Paragraph(escape(title),style),Spacer(1,14)]
    for line in lines:
        story.append(Paragraph(escape(str(line)),style))
    SimpleDocTemplate(buf,title=title).build(story)
    return buf.getvalue()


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
            image = load_document(filename, path.read_bytes()).images[f'oldal:{page}']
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
    d=request.get_json(silent=True) or {}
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
        result = finalize(draft, answers,d.get('revenue'),d.get('green'),trace=exact,confirmed=confirmed)
        required = required_checks(draft, answers, d.get('green'), notes)
        if preview:
            defaults = review_defaults(draft)
            revenue = d.get('revenue',defaults['revenue'])
            green = d.get('green',defaults['green'])
            sources = dict(result['forrasok'])
            for key in answers:
                if key in draft['forrasok']:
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
    except (ValueError,TypeError,KeyError,ArithmeticError,OSError) as e:
        return jsonify(error=str(e)[:300]),400
    encoded=json.dumps(result,ensure_ascii=False,indent=2).encode()
    if d.get('format')=='json':
        return send_file(BytesIO(encoded),download_name='MKIK-'+draft['ceg']+'.json',as_attachment=True,mimetype='application/json')
    vals=result['ertekek']
    qmap='P01 P02 E08 E11 G01 G02 V01 H01 H02 H07 T03 M01 M04 S01 S02 P03 J03 J06 P04 K20 P05 P06'.split()
    def hu(v):
        return ('igen' if v else 'nem') if isinstance(v,bool) else str(v)
    def metric(k):
        f=FIELDS[k]
        return f"{k} · {f['megnevezes']}: {hu(vals[k])} {f['mertekegyseg']}"
    company=next(c['cegnev'] for c in CAT['cegek'] if c['azonosito']==result['ceg'])
    lines=[company,'2025 · MKIK-versenyminta · VSME-mutatószámok','Mesterséges intelligenciával is támogatott versenyprototípus. Nem szakértői tanácsadás.']
    profile = draft.get('profile',{})
    groups = {'B1':[], 'B2':[k for k in FIELDS if k.startswith('P')], 'B3':[k for k in FIELDS if k[0] in 'EG'],
              'B4':[], 'B5':['T01','T02','T03'],'B6':['V01']}
    for section,prefix in [('B7','H'),('B8','M'),('B9','S'),('B10','J'),('B11','C')]:
        groups[section] = [k for k in FIELDS if k.startswith(prefix)]
    for section, keys in groups.items():
        lines.append(section+' · '+SECTIONS[section]['cim'])
        if section=='B1':
            for key,title in PROFILE_LABELS.items():
                lines.append(title+' · '+(profile.get(key) or notes.get(key,'').strip() or 'Nincs megadott adat'))
            lines.extend([f"Nettó árbevétel (millió Ft) · {d.get('revenue',review_defaults(draft)['revenue'])}",
                          metric('M01')])
        lines.extend(metric(k) for k in keys)
        if section == 'B10':
            lines.append('A J01 mutató a verseny 2025-ös, heti 40 órára vetített 290 800 Ft-os minimálbérküszöbét vizsgálja. A munkakörönkénti garantált bérminimum külön vizsgálatot igényel.')
        if section in REPORT_QUESTIONS:
            lines.append(REPORT_QUESTIONS[section]+' '+(notes.get(section,'').strip() or 'Nincs megadott adat.'))
    questions=[company,'2025 · MKIK-versenykérdőív, K01–K22','Fiktív adatokon készült versenyminta.']
    for q,k in zip(QUESTIONS,qmap):
        answer=vals['C01']>0 or vals['C02']>0 if k=='K20' else vals[k]
        questions.append(f"{q['id']} · {q['kerdes']} — {hu(answer)} {q.get('mertekegyseg','')}")
    buf=BytesIO()
    with ZipFile(buf,'w') as z:
        z.writestr('kimenet.json',encoded)
        z.writestr('jelentes.pdf',pdf('Fenntarthatósági jelentés',lines))
        z.writestr('kerdoiv.pdf',pdf('Beszállítói ESG-kérdőív',questions))
    buf.seek(0)
    return send_file(buf,download_name='MKIK-'+result['ceg']+'.zip',as_attachment=True,mimetype='application/zip')
