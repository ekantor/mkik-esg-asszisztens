"""Magyar nyelvű PDF-jelentés és beszállítói kérdőív a jóváhagyott adatokból."""
from datetime import date
from io import BytesIO
import json
import os
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .company import CAT, FACT, FIELDS, QUESTIONS

FONT_DIR = Path(__file__).resolve().parent / 'fonts'
pdfmetrics.registerFont(TTFont('DejaVu', str(FONT_DIR / 'DejaVuSans.ttf')))
pdfmetrics.registerFont(TTFont('DejaVu-Bold', str(FONT_DIR / 'DejaVuSans-Bold.ttf')))
pdfmetrics.registerFontFamily('DejaVu', normal='DejaVu', bold='DejaVu-Bold')

GREEN = colors.HexColor('#21553e')
PALE = colors.HexColor('#eef3ec')
AMBER = colors.HexColor('#fff7e2')
BODY = ParagraphStyle('body', fontName='DejaVu', fontSize=9.5, leading=13, alignment=TA_LEFT)
SMALL = ParagraphStyle('small', parent=BODY, fontSize=8, leading=10.5, textColor=colors.HexColor('#3d4f45'))
CELL = ParagraphStyle('cell', parent=BODY, fontSize=8.5, leading=11)
H1 = ParagraphStyle('h1', parent=BODY, fontName='DejaVu-Bold', fontSize=20, leading=24, textColor=GREEN, spaceAfter=4)
H2 = ParagraphStyle('h2', parent=BODY, fontName='DejaVu-Bold', fontSize=13, leading=17, textColor=GREEN,
                    spaceBefore=12, spaceAfter=5)

DISCLAIMER = ('A dokumentumot mesterséges intelligenciával is támogatott szoftver készítette a feltöltött dokumentumokból. '
              'Nem minősül szakértői, jogi vagy könyvvizsgálói véleménynek; felhasználás előtt ellenőrizd az adatokat.')

SECTIONS = [
    ('Általános információk (VSME B1)', 'B1', ''),
    ('Szabályzatok és irányítás (VSME B2)', 'P', ''),
    ('Energia (VSME B3)', 'E', 'Mennyi energiát használt a cég, és ebből mennyi megújuló.'),
    ('Üvegházhatású gázok (VSME B3)', 'G',
     'Scope 1: a cég saját tüzeléséből és járműveiből származó kibocsátás. Scope 2: a vásárolt áram és távhő '
     'előállításakor keletkező kibocsátás. tCO2e: tonna szén-dioxid-egyenérték.'),
    ('Szennyezés (VSME B4)', 'B4', ''),
    ('Telephely és biológiai sokféleség (VSME B5)', 'T', ''),
    ('Víz (VSME B6)', 'V', ''),
    ('Hulladék (VSME B7)', 'H', 'R2–R11: anyagában újrahasznosított; R1: energetikai hasznosítás; D: ártalmatlanítás (pl. lerakás).'),
    ('Munkavállalók (VSME B8)', 'M', ''),
    ('Munkabiztonság (VSME B9)', 'S', ''),
    ('Bérezés, kollektív szerződés, képzés (VSME B10)', 'J',
     'A J01 mutató a verseny heti 40 órára vetített 290 800 Ft-os minimálbérküszöbét vizsgálja.'),
    ('Korrupció és vesztegetés (VSME B11)', 'C', ''),
]

GLOSSARY = [
    ('VSME', 'Az EU önkéntes fenntarthatósági jelentési standardja kis- és középvállalkozásoknak; ez a jelentés az alapmodul mutatóit tartalmazza.'),
    ('MWh', 'Megawattóra = 1000 kWh. Minden energiafajtát ebben az egységben adunk meg, hogy összeadhatók legyenek.'),
    ('tCO2e', 'Tonna szén-dioxid-egyenérték: a különböző üvegházhatású gázok közös mértékegysége.'),
    ('Scope 1', 'Közvetlen kibocsátás: földgáz, gázolaj, benzin és PB-gáz elégetése a cég eszközeiben.'),
    ('Scope 2', 'Közvetett kibocsátás: a hálózatból vásárolt áram és távhő (helyalapú módszer).'),
    ('ÜHG-intenzitás', 'A teljes (Scope 1 + 2) kibocsátás egymillió forint nettó árbevételre vetítve.'),
]


def hu_number(value, decimals):
    """Magyar számformátum: ezres tagolás szóközzel, tizedesvessző."""
    text = f'{value:,.{decimals}f}'.replace(',', ' ').replace('.', ',')
    return text


def show(key, value):
    field = FIELDS.get(key)
    if isinstance(value, bool):
        return 'igen' if value else 'nem'
    if value is None:
        return '–'
    if field is None:
        return str(value)
    return hu_number(value, field['tizedes'] or 0)


def unit(key):
    u = FIELDS[key]['mertekegyseg']
    return '' if u == '–' else u


def markup(text):
    """Biztonságos XML-szöveg a ReportLabnek; a CO2 alsó indexe <sub> jelöléssel (nem Unicode)."""
    return escape(str(text)).replace('CO2', 'CO<sub>2</sub>').replace('\n', '<br/>')


def para(text, style=CELL):
    return Paragraph(markup(text), style)


def table(rows, widths, header=True, shade=PALE):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ('FONTNAME', (0, 0), (-1, -1), 'DejaVu'),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, -1), 0.25, colors.HexColor('#c9d4c9')),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]
    if header:
        style += [('BACKGROUND', (0, 0), (-1, 0), shade), ('FONTNAME', (0, 0), (-1, 0), 'DejaVu-Bold')]
    t.setStyle(TableStyle(style))
    return t


def boxed(text, background=AMBER):
    t = Table([[Paragraph(escape(text), SMALL)]], colWidths=[174 * mm])
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), background),
                           ('BOX', (0, 0), (-1, -1), 0.6, colors.HexColor('#965705')),
                           ('LEFTPADDING', (0, 0), (-1, -1), 8), ('TOPPADDING', (0, 0), (-1, -1), 6),
                           ('BOTTOMPADDING', (0, 0), (-1, -1), 6)]))
    return t


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont('DejaVu', 7.5)
    canvas.setFillColor(colors.HexColor('#5b6b61'))
    canvas.drawString(18 * mm, 10 * mm, doc.title)
    canvas.drawRightString(192 * mm, 10 * mm, f'{doc.page}. oldal · MI-vel támogatott, nem szakértői tanácsadás')
    canvas.restoreState()


def build(title, story):
    buf = BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, title=title, author='MKIK ESG-asszisztens',
                      leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=18 * mm
                      ).build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def change(now, before):
    if isinstance(now, bool) or isinstance(before, bool) or before in (None, 0):
        return '–' if before is None else ('változatlan' if now == before else 'változott')
    pct = (now - before) / abs(before) * 100
    return ('+' if pct > 0 else '') + hu_number(pct, 1) + ' %'


def suggestions(v):
    """Egyszerű, szabályalapú fejlesztési javaslatok a cégvezetőnek."""
    out = []
    energy = v['E08'] or 0
    if energy and v['E11'] < 20:
        out.append(('Megújuló energia', f"A megújuló energia aránya {show('E11', v['E11'])} %. Tetőre szerelt napelem vagy "
                    'származási garanciával igazolt zöldáram-szerződés gyorsan javítja ezt a mutatót. Érdemes figyelni '
                    'az aktuális hazai és uniós energiahatékonysági pályázatokat (pl. GINOP Plusz, KEHOP Plusz felhívások).'))
    if energy and (v['E05'] + v['E06']) / energy > 0.4:
        out.append(('Flotta', 'Az energiafelhasználás nagy része üzemanyag. Útvonal-optimalizálás, vezetéstechnikai képzés, '
                    'illetve a flottacserénél elektromos vagy hibrid járművek csökkentik a Scope 1 kibocsátást.'))
    if energy and v['E03'] / energy > 0.3:
        out.append(('Fűtés és technológiai hő', 'A földgáz jelentős tétel. Épületszigetelés, hővisszanyerés vagy hőszivattyú '
                    'mérsékelheti a fogyasztást és a kibocsátást.'))
    if v['E01'] and v['G02'] > v['G01']:
        out.append(('Villamos energia', 'A kibocsátás nagyobb része a vásárolt áramból ered. LED-világítás, '
                    'frekvenciaváltós hajtások és a készenléti fogyasztás csökkentése a leggyorsabban megtérülő lépések.'))
    if v['H01'] and v['H07'] < 50:
        out.append(('Hulladék', f"Az újrahasznosítási arány {show('H07', v['H07'])} %. Szelektív gyűjtéssel és "
                    'hasznosító átvevővel (R-kód) javítható.'))
    if v['J01'] is False:
        out.append(('Bérezés', 'Van a minimálbér alatti alapbérű munkavállaló. Ez jogszabályi kötelezettséget érint, sürgősen rendezendő.'))
    if v['J02'] > 10:
        out.append(('Bérszakadék', f"A nemek közötti bérszakadék {show('J02', v['J02'])} %. Érdemes munkakörönként felülvizsgálni a béreket."))
    if v['M10'] > 20:
        out.append(('Megtartás', f"A fluktuáció {show('M10', v['M10'])} %. Kilépési interjúk és képzési lehetőségek segíthetnek."))
    if v['S01']:
        out.append(('Munkabiztonság', f"{v['S01']} munkabaleset történt. Kockázatértékelés és célzott oktatás ajánlott."))
    if v['J06'] < 8:
        out.append(('Képzés', 'Az egy főre jutó képzési óraszám alacsony; évi legalább egy-két belső képzés is javítja a mutatót.'))
    missing = [FIELDS[k]['megnevezes'] for k in ('P01', 'P03', 'P04', 'P05', 'P06') if v[k] is False]
    if missing:
        out.append(('Szabályzatok', 'Hiányzó írásos szabályzatok: ' + ', '.join(missing).lower() + '. Ezeket a nagyvállalati '
                    'vevők beszállítói kérdőívei rendszeresen kérik; 50 fő felett a visszaélés-bejelentési rendszer kötelező.'))
    return out


KPI_VALUE = ParagraphStyle('kpi', parent=BODY, fontName='DejaVu-Bold', fontSize=15, leading=19, textColor=GREEN)


def glance(v):
    """Négy fő szám nagy betűvel, hogy a cégvezető lapozás nélkül lássa a lényeget."""
    items = [(show('E08', v['E08']) + ' MWh', 'teljes energiafelhasználás'),
             (show('G03', v['G03']) + ' t', 'CO2-egyenérték kibocsátás (Scope 1 + 2)'),
             (show('E11', v['E11']) + ' %', 'megújuló energia aránya'),
             (show('H07', v['H07']) + ' %', 'újrahasznosított hulladék')]
    cells = [[Paragraph(markup(a), KPI_VALUE), para(b, SMALL)] for a, b in items]
    t = Table([cells], colWidths=[43.5 * mm] * 4)
    t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), PALE), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                           ('LINEAFTER', (0, 0), (-2, -1), 2, colors.white),
                           ('TOPPADDING', (0, 0), (-1, -1), 8), ('BOTTOMPADDING', (0, 0), (-1, -1), 8)]))
    return t


def summary_text(company, v):
    return (f"{company} 2025-ben összesen {show('E08', v['E08'])} MWh energiát használt fel, ennek "
            f"{show('E11', v['E11'])} %-a megújuló. Az üvegházhatású gázok kibocsátása {show('G03', v['G03'])} tonna "
            f"CO2-egyenérték (közvetlen: {show('G01', v['G01'])}, vásárolt energia: {show('G02', v['G02'])}), ami "
            f"{show('G04', v['G04'])} tonna egymillió forint árbevételenként. Az év végén {v['M01']} fő dolgozott a cégnél, "
            f"a keletkezett hulladék {show('H01', v['H01'])} tonna volt, ennek {show('H07', v['H07'])} %-át hasznosították újra.")


def report_pdf(company, result, flag_sources=None, previous=None, *, profile=(), disclosures=None):
    v = result['ertekek']
    sources = result.get('forrasok', {})
    labels = {a['kod']: a['jelentes'] for a in CAT['anomalia_kodok']}
    story = [Paragraph('Fenntarthatósági jelentés 2025', H1),
             Paragraph(escape(f'{company} · VSME alapmodul mutatószámai · készült: {date.today():%Y.%m.%d.}'), SMALL),
             Spacer(1, 6), boxed(DISCLAIMER), Spacer(1, 4),
             Paragraph('Egy pillantásra', H2), glance(v),
             Paragraph('Összefoglaló', H2), para(summary_text(company, v), BODY)]
    for title, prefix, note in SECTIONS:
        keys = [k for k in FIELDS if k.startswith(prefix)]
        header = ['Mutató', 'Érték', 'Egység'] + (['Előző év', 'Változás'] if previous else [])
        rows = [header]
        for k in keys:
            row = [para(FIELDS[k]['megnevezes']), para(show(k, v[k])), para(unit(k))]
            if previous:
                before = previous.get(k)
                row += [para(show(k, before) if before is not None else '–'), para(change(v[k], before))]
            rows.append(row)
        widths = [74 * mm, 30 * mm, 24 * mm] + ([22 * mm, 24 * mm] if previous else [])
        block = [Paragraph(escape(title), H2)]
        if note:
            block.append(para(note, SMALL))
            block.append(Spacer(1, 3))
        if keys:
            block.append(table(rows, widths))
        elif prefix == 'B1' and profile:
            block.append(table([[para(label), para(value or 'Nincs megadott adat')]
                                for label, value in profile], [60 * mm, 114 * mm], header=False))
        story.append(KeepTogether(block))
        section = {'P': 'B2', 'V': 'B6', 'H': 'B7', 'M': 'B8'}.get(prefix, prefix)
        if section in (disclosures or {}):
            question, value = disclosures[section]
            story.append(para(question + ' ' + (value or 'Nincs megadott adat'), BODY))
    tips = suggestions(v)
    if tips:
        story.append(Paragraph('Fejlesztési javaslatok', H2))
        story.append(para('Automatikus, szabályalapú ötletek a fenti mutatók alapján. Nem helyettesítik a szakértői tanácsadást.', SMALL))
        story.append(Spacer(1, 3))
        story.append(table([['Terület', 'Javaslat']] + [[para(a), para(b)] for a, b in tips], [36 * mm, 138 * mm]))
    story.append(Paragraph('Feldolgozás során jelzett rendellenességek', H2))
    if result.get('anomaliak'):
        rows = [['Jelzés', 'Kód és érintett dokumentumok']]
        for code in result['anomaliak']:
            where = (flag_sources or {}).get(code, [])
            more = f'<br/>… és további {len(where) - 6} előfordulás' if len(where) > 6 else ''
            text = f'<b>{escape(labels.get(code, code))}</b>' + ''.join('<br/>• ' + escape(w) for w in where[:6]) + more
            rows.append([para(labels.get(code, code), SMALL), Paragraph(text.replace(f'<b>{escape(labels.get(code, code))}</b>', f'<b>{code}</b>'), SMALL)])
        story.append(table(rows, [48 * mm, 126 * mm]))
    else:
        story.append(para('Nem találtunk rendellenességet.', BODY))
    story.append(Paragraph('Fogalmak', H2))
    story.append(table([[para(a), para(b)] for a, b in GLOSSARY], [30 * mm, 144 * mm], header=False))
    story.append(Paragraph('Számítási módszer és tényezők', H2))
    factor_rows = [['Energiahordozó', 'kWh / egység', 'kg CO2e / egység', 'Egység']]
    names = {'villamos_halozat': 'Hálózati villamos energia', 'foldgaz': 'Földgáz', 'tavho': 'Távhő', 'gazolaj': 'Gázolaj',
             'benzin': 'Benzin', 'lpg_l': 'LPG (liter)', 'lpg_kg': 'PB-gáz (kg)', 'napelem_sajat': 'Saját napelem'}
    for key, f in FACT.items():
        factor_rows.append([para(names.get(key, key)), para(hu_number(f['kwh'], 1)), para(hu_number(f['kgco2e'], 3)),
                            para(f['egyseg'].split(' ')[0])])
    story.append(para('A számítás az MKIK verseny módszertanát és kiadott emissziós tényezőit követi: Scope 1 = földgáz, '
                      'gázolaj, benzin és PB-gáz; Scope 2 = hálózati áram és távhő (helyalapú). MJ / 3,6 = kWh; '
                      '1 GJ távhő = 277,78 kWh; PB-gáz palack = 11,5 kg. Közbenső értéket nem kerekítünk.', SMALL))
    story.append(Spacer(1, 3))
    story.append(table(factor_rows, [62 * mm, 34 * mm, 38 * mm, 40 * mm]))
    story.append(Paragraph('Forrásmelléklet', H2))
    story.append(para('Minden mutató mellett a feldolgozott dokumentum, a kiolvasott sor vagy a számítás képlete áll.', SMALL))
    rows = [['Mező', 'Forrás']]
    for k in FIELDS:
        text = str(sources.get(k, ''))
        lines = sorted(text.splitlines(), key=lambda l: not l.startswith(('FIGYELEM', 'KIHAGYVA')))
        text = '\n'.join(lines)
        if len(lines) > 4:
            text = '\n'.join(lines[:4]) + f'\n… és további {len(lines) - 4} tétel (a JSON-ban teljes)'
        rows.append([para(f"{k} · {FIELDS[k]['megnevezes']}"), Paragraph(escape(text).replace('\n', '<br/>'), SMALL)])
    story.append(table(rows, [56 * mm, 118 * mm]))
    return build(f'{company} · Fenntarthatósági jelentés 2025', story)


def questionnaire_map():
    """A kérdőív és a mezők megfeleltetése külön JSON-ban, cserélhető sablonnal (KERDOIV_SABLON)."""
    path = Path(os.getenv('KERDOIV_SABLON', Path(__file__).resolve().parent / 'kerdoiv_megfeleltetes.json'))
    return json.loads(path.read_text())


def answer(rule, v):
    if 'mezo' in rule:
        return v[rule['mezo']], rule['mezo']
    if 'barmelyik_pozitiv' in rule:
        keys = rule['barmelyik_pozitiv']
        return any(v[k] > 0 for k in keys), ', '.join(keys)
    raise ValueError('Ismeretlen kérdőív-szabály.')


def questionnaire_pdf(company, result):
    v = result['ertekek']
    mapping = questionnaire_map()
    rows = [['#', 'Kérdés', 'Válasz', 'Adat']]
    for q in QUESTIONS:
        rule = mapping['kerdesek'].get(q['id'])
        if rule is None:
            value, key = None, ''
        else:
            value, key = answer(rule, v)
        shown = 'igen' if value is True else 'nem' if value is False else show(key, value) if key in FIELDS else '–'
        unit_text = q.get('mertekegyseg') or ''
        rows.append([para(q['id']), para(q['kerdes']), para(f'{shown} {unit_text}'.strip()), para(key, SMALL)])
    story = [Paragraph('Beszállítói ESG-kérdőív', H1),
             Paragraph(escape(f"{company} · {mapping.get('nev', 'K01–K22')} · tárgyév: 2025 · "
                              f'készült: {date.today():%Y.%m.%d.}'), SMALL),
             Spacer(1, 6), boxed(DISCLAIMER), Spacer(1, 8),
             table(rows, [12 * mm, 104 * mm, 34 * mm, 24 * mm])]
    return build(f'{company} · Beszállítói ESG-kérdőív 2025', story)
