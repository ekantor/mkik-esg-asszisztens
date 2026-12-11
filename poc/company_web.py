from io import BytesIO
import json
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, is_zipfile
import re
import time
import unicodedata

from flask import Blueprint, Response, jsonify, render_template, request, send_file

from .company import COMPANIES, MixedCompanies, CAT, DERIVED, FIELDS, Company, finalize, review_defaults
from .reports import questionnaire_pdf, report_pdf
from .vsme_export import vsme_xlsx
from .documents import MAX_FILE
from .model import ChatModel, ModelError

site=Blueprint('company',__name__)
log=logging.getLogger(__name__)
STORE=TemporaryDirectory(prefix='mkik-poc-')
ALLOWED={'.pdf','.xlsx','.json','.png','.jpg','.jpeg','.xml'}
SAMPLE_DIR=Path(__file__).resolve().parents[1]/'versenyanyag/MKIK_ESG_versenyzoi_csomag/mintacegek'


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
    return render_template('company.html', companies=CAT['cegek'], model=m.model, host=m.hostname,
                           flag_labels={a['kod']: a['jelentes'] for a in CAT['anomalia_kodok']},
                           ready=bool(m.key) or not m.openai, local=m.local)


@site.post('/company/import')
def process():
    cid = request.form.get('cid') if request.form.get('sample') == 'yes' else None
    if (request.form.get('sample') == 'yes' and cid not in COMPANIES) or request.headers.get('X-MKIK')!='1':
        return jsonify(error='Hibás cég vagy kérés.'),400
    use_ai = request.form.get('ai') == 'on'
    # Multipart streams are closed at request teardown, before the response is iterated.
    try:
        documents = [(name, data) for name, data in files() if 'referencia' not in name.lower()]
    except (ValueError, OSError, BadZipFile) as e:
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


def friendly(error):
    """Felhasználónak szóló magyar hibaüzenet; a technikai részlet a szervernaplóba kerül."""
    if isinstance(error, (ValueError, ModelError)):
        return str(error)[:250]
    return 'A dokumentum nem dolgozható fel automatikusan (' + type(error).__name__ + '). Add meg kézzel az érintett adatot.'


def cleanup_drafts(max_age=2 * 3600):
    """A feldolgozott vázlatok legfeljebb két óráig maradnak a szerver ideiglenes mappájában."""
    now = time.time()
    for path in Path(STORE.name).iterdir():
        if now - path.stat().st_mtime > max_age:
            path.unlink(missing_ok=True)


def import_events(cid, use_ai, documents):
    c = Company(cid)
    try:
        model = ChatModel() if use_ai else None
        count = len(documents)
        if count == 0:
            raise ValueError('Üres csomag vagy nem támogatott fájlformátum.')
        for index, (name, data) in enumerate(documents, 1):
            yield {'type': 'progress', 'index': index, 'count': count, 'filename': Path(name).name}
            try:
                c.ingest(name,data,model)
            except MixedCompanies:
                raise
            except Exception as e:  # egy hibás dokumentum ne állítsa le a teljes csomagot
                log.warning('Dokumentum feldolgozási hiba: %s', name, exc_info=True)
                c.warnings.append(f'{name} · {friendly(e)}')
                c.failed.append(name)
        yield {'type': 'finalizing', 'count': count}
        draft = c.finish()
        token = uuid4().hex
        cleanup_drafts()
        (Path(STORE.name) / token).write_text(json.dumps(draft))
    except Exception as e:  # a hibát a felületen magyarul jelezzük
        log.exception('Csomagfeldolgozási hiba')
        yield {'type': 'error', 'error': friendly(e)}
        return
    yield {'type': 'result', 'draft': dict(
        token=token, count=count, company_id=c.cid, company_source=c.company_source,
        defaults=review_defaults(draft), values=draft['ertekek'], warnings=draft['warnings'],
        sources=draft['forrasok'], flags=draft['anomaliak'], flag_sources=draft['anomalia_forrasok'], revenue=c.revenue,
        fields=[v for k, v in FIELDS.items() if k not in DERIVED],
    )}


@site.post('/company/export')
def export():
    d=request.get_json(silent=True) or {}
    token=str(d.get('token',''))
    if len(token)!=32 or not all(c in '0123456789abcdef' for c in token):
        return jsonify(error='Érvénytelen feldolgozás.'),400
    try:
        draft=json.loads((Path(STORE.name)/token).read_text())
        cid = d.get('company_id') or draft['ceg']
        if cid not in COMPANIES:
            raise ValueError('Válaszd ki, melyik versenycéghez tartoznak a dokumentumok.')
        if draft['ceg'] and cid != draft['ceg']:
            raise ValueError('A választott cég eltér a dokumentumokban azonosított cégtől.')
        draft['ceg'] = cid
        result=finalize(draft,d['answers'],d.get('revenue'),d.get('green'))
    except (ValueError,TypeError,KeyError,ArithmeticError,OSError) as e:
        return jsonify(error=str(e)[:300]),400
    encoded=json.dumps(result,ensure_ascii=False,indent=2).encode()
    company=COMPANIES[result['ceg']]
    stem=f"MKIK-ESG-2025-{result['ceg']}-{slug(company)}"
    if d.get('format')=='preview':
        derived=[k for k in FIELDS if k in DERIVED]
        return jsonify(values={k:result['ertekek'][k] for k in derived},sources={k:result['forrasok'][k] for k in derived},
                       labels={k:FIELDS[k]['megnevezes'] for k in derived},units={k:FIELDS[k]['mertekegyseg'] for k in derived})
    if d.get('format')=='json':
        return send_file(BytesIO(encoded),download_name=stem+'.json',as_attachment=True,mimetype='application/json')
    previous=d.get('previous')
    if previous is not None and not (isinstance(previous,dict) and all(k in FIELDS for k in previous)):
        return jsonify(error='Az előző évi fájl nem MKIK-ESG-2026 formátumú.'),400
    buf=BytesIO()
    with ZipFile(buf,'w') as z:
        z.writestr('kimenet.json',encoded)
        z.writestr('jelentes.pdf',report_pdf(company,result,draft.get('anomalia_forrasok'),previous))
        z.writestr('kerdoiv.pdf',questionnaire_pdf(company,result))
        z.writestr('vsme_alapmodul.xlsx',vsme_xlsx(company,result,d.get('revenue') or draft.get('revenue')))
    buf.seek(0)
    return send_file(buf,download_name=stem+'.zip',as_attachment=True,mimetype='application/zip')


def slug(text):
    folded=unicodedata.normalize('NFKD',text)
    return re.sub(r'[^A-Za-z0-9]+','_',''.join(c for c in folded if not unicodedata.combining(c))).strip('_')
