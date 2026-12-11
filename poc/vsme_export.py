"""VSME alapmodul (B1–B11) táblázatos exportja Excelbe, az EFRAG digitális sablonjához igazított szerkezetben."""
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .company import FIELDS, resource

DISCLOSURES = [
    ('B1', ['M01', 'T01']),
    ('B2', ['P01', 'P02', 'P03', 'P04', 'P05', 'P06']),
    ('B3', ['E01', 'E02', 'E03', 'E04', 'E05', 'E06', 'E07', 'E08', 'E09', 'E10', 'E11', 'G01', 'G02', 'G03', 'G04']),
    ('B4', []),
    ('B5', ['T01', 'T02', 'T03']),
    ('B6', ['V01']),
    ('B7', ['H01', 'H02', 'H03', 'H04', 'H05', 'H06', 'H07']),
    ('B8', ['M01', 'M02', 'M03', 'M04', 'M05', 'M06', 'M07', 'M08', 'M09', 'M10']),
    ('B9', ['S01', 'S02', 'S03', 'S04']),
    ('B10', ['J01', 'J02', 'J03', 'J04', 'J05', 'J06']),
    ('B11', ['C01', 'C02']),
]


def vsme_xlsx(company, result, revenue=None, *, profile=(), disclosures=None):
    """Egy munkalap: közzétételi pont, adatpont, érték, mértékegység, MKIK-mező, forrás."""
    catalogue = resource('tamogato_anyagok/vsme_alapmodul_adatpontok_egyszerusitett.json')
    values, sources = result['ertekek'], result.get('forrasok', {})
    book = Workbook()
    sheet = book.active
    sheet.title = 'VSME alapmodul'
    sheet.append([f'{company} · VSME alapmodul · tárgyév 2025'])
    sheet.append(['Mesterséges intelligenciával támogatott összeállítás, nem szakértői tanácsadás. '
                  'Az egyszerűsített versenyváltozat szerint; mérvadó a 2025/1710 ajánlás hivatalos szövege.'])
    sheet.append([])
    header = ['Közzététel', 'Cím', 'Adatpont', 'Érték', 'Mértékegység', 'MKIK-mező', 'Forrás']
    sheet.append(header)
    for cell in sheet[4]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='21553E')
    sheet['A1'].font = Font(bold=True, size=14)
    sheet.append(['B1', catalogue['B1']['cim'], 'Cégnév', company, '', '', ''])
    sheet.append(['B1', catalogue['B1']['cim'], 'Választott modul', 'alapmodul', '', '', ''])
    if revenue is not None:
        sheet.append(['B1', catalogue['B1']['cim'], 'Nettó árbevétel', float(revenue), 'millió Ft', '', 'Felhasználói adat / cégadatok'])
    for label, value in profile:
        sheet.append(['B1', catalogue['B1']['cim'], label, value or 'Nincs megadott adat', '', '', ''])
    for code, keys in DISCLOSURES:
        title = catalogue[code]['cim']
        if code in (disclosures or {}):
            question, answer = disclosures[code]
            sheet.append([code, title, question, answer or 'Nincs megadott adat', '', '', ''])
        elif not keys:
            sheet.append([code, title, '; '.join(catalogue[code]['adatpontok']), 'nem releváns / nincs adat', '', '', ''])
        for key in keys:
            field = FIELDS[key]
            value = values[key]
            if isinstance(value, bool):
                value = 'igen' if value else 'nem'
            unit = '' if field['mertekegyseg'] == '–' else field['mertekegyseg']
            first_source = str(sources.get(key, '')).splitlines()[:1]
            sheet.append([code, title, field['megnevezes'], value, unit, key, first_source[0] if first_source else ''])
    for column, width in zip('ABCDEFG', (11, 34, 48, 16, 16, 11, 80)):
        sheet.column_dimensions[column].width = width
    for row in sheet.iter_rows(min_row=5):
        for cell in row:
            if cell.data_type == 'f':
                cell.data_type = 's'
            cell.alignment = Alignment(vertical='top', wrap_text=cell.column_letter in 'BCG')
    sheet.freeze_panes = 'A5'
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()
