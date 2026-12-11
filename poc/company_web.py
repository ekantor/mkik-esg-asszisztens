from io import BytesIO
import json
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

from .company import COMPANIES, MixedCompanies, CAT, DERIVED, FIELDS, QUESTIONS, Company, finalize, review_defaults
from .documents import MAX_FILE
from .model import ChatModel

site=Blueprint('company',__name__)
STORE=TemporaryDirectory(prefix='mkik-poc-')
ALLOWED={'.pdf','.xlsx','.json','.png','.jpg','.jpeg'}
SAMPLE_DIR=Path(__file__).resolve().parents[1]/'versenyanyag/MKIK_ESG_versenyzoi_csomag/mintacegek'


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
    return render_template('company.html', companies=CAT['cegek'], model=m.model, host=m.hostname,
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
        for index, (name, data) in enumerate(documents, 1):
            yield {'type': 'progress', 'index': index, 'count': count, 'filename': Path(name).name}
            try:
                c.ingest(name,data,model)
            except MixedCompanies:
                raise
            except Exception as e:
                c.warnings.append(f'{name} · {str(e)[:250]}')
        yield {'type': 'finalizing', 'count': count}
        draft = c.finish()
        token = uuid4().hex
        (Path(STORE.name) / token).write_text(json.dumps(draft))
    except Exception as e:
        yield {'type': 'error', 'error': str(e)[:250]}
        return
    yield {'type': 'result', 'draft': dict(
        token=token, count=count, company_id=c.cid, company_source=c.company_source,
        defaults=review_defaults(draft), values=draft['ertekek'], warnings=draft['warnings'],
        sources=draft['forrasok'], flags=draft['anomaliak'], revenue=c.revenue,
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
    lines.extend(metric(k) for k in FIELDS)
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
