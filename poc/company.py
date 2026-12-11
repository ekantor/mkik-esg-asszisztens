"""Company-level extraction and deterministic competition metrics."""
from collections import defaultdict
from datetime import date
from decimal import Decimal as D, ROUND_HALF_UP
from hashlib import sha256
from pathlib import Path
import json
import re
import unicodedata
from statistics import median
from typing import Any, NamedTuple

from .documents import load_document

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'versenyanyag/MKIK_ESG_versenyzoi_csomag'
def resource(name):
    return json.loads((PACKAGE / name).read_text())

CAT = resource('kimeneti_formatum/mezok.json')
FIELDS = {f['id']: f for f in CAT['mezok']}
FACT = resource('tamogato_anyagok/emisszios_tenyezok_verseny_konvencio.json')['tenyezok']
QUESTIONS = resource('tamogato_anyagok/esg_kerdoiv_verseny_valtozat.json')['kerdesek']
NUMBER = r'([\d][\d \xa0]*(?:[.,]\d+)?)'
DERIVED = {'E08','E09','E10','E11','G01','G02','G03','G04','S04','H07','M04'}
OWNER = {'P01','P02','P03','P04','P05','P06','T03','C01','C02'}


def num(value):
    return D(str(value).replace(' ', '').replace('\xa0','').replace(',', '.').replace('−', '-'))


def ratio(a,b):
    return 100*a/b if b else 0


YEAR_START, YEAR_END = date(2025, 1, 1), date(2025, 12, 31)
PB_BOTTLE_KG = D('11.5')        # módszertan: PB-gáz palack = 11,5 kg
GJ_TO_MWH_HEAT = D('0.27778')   # módszertan: 1 GJ távhő = 277,78 kWh
MINIMUM_WAGE = 290800           # módszertan: 2025-ös minimálbér, Ft/hó, 40 órás hétre
MONTHS = ['január', 'február', 'március', 'április', 'május', 'június', 'július',
          'augusztus', 'szeptember', 'október', 'november', 'december']
DATE = r'(\d{4}\.?\s?[.\-/]?\s?\d{1,2}\.?\s?[.\-/]?\s?\d{1,2})'
PERIOD = re.compile(r'időszak\w*\s*:?\s*' + DATE + r'\.?(?:-?t[óő]l)?\s*(?:[–—-]|\s)\s*' + DATE, re.I)
SIGNED = r'((?:[−-](?=\d))?\d[\d \xa0]*(?:[.,]\d+)?)'
TARIFF = re.compile(r'nappali|éjszakai|csúcs|völgy|zóna|tarifa|ebből|HMV|melegvíz|fűtés', re.I)
DISTRACTOR = re.compile(r'átlag|előző|tavaly|bázis|összehasonlít|napi\b|/\s*nap|díj|Ft\b', re.I)
MONTH_IN_TITLE = re.compile(r'kivonat\s*[–-]?\s*\d{4}\.?\s*(' + '|'.join(MONTHS) + ')', re.I)
FUEL_DOC = re.compile(r'üzemanyag-?kártya|tankolási\s+kivonat|tranzakciós\s+kivonat', re.I)
FUEL_LINE = re.compile(
    r'(?P<product>\b(?:\w*(?:Gázolaj|Dízel|Diesel)\w*|\w*Benzin\w*|Super|ESZ[- ]?\d*|Autógáz|LPG)'
    r'(?:[ \t]+(?:\d{2,3}(?:-ös)?|\(?[A-Za-z0-9ÁÉÍÓÖŐÚÜŰáéíóöőúüű+]+\)?))*?)'
    r'[ \t]+(?P<qty>\d{1,4}(?:[.,]\d+)?)[ \t]*(?:l|liter)\b', re.I)
PLATE = re.compile(r'\b[A-Z]{2,4}(?: [A-Z]{2})?-\d{3}\b|\bTARGONCA-\d+\b')
KIND_WORDS = [
    ('pb', r'PB-gáz|palack|propán'),
    ('tavho', r'távhő|távfűt|hőszolgáltat|fűtőmű'),
    ('gaz', r'földgáz|gázszolgáltat|gázszámla|gázmű'),
    ('aram', r'villamos|áram'),
    ('viz', r'\bvíz|csatorna'),
]
ENERGY_LINE = re.compile(
    r'^[^\n]*?(?:energia|hőmennyiség|hőenergia|fogyasztás|hőfogyasztás|energiamennyiség|mennyiség)'
    r'(?:[^\n\d]{0,40}?' + SIGNED + r'[ \t]*(?:kWh|MWh|MJ|GJ)\b(?!\s*/)|\s*\((?:kWh|MWh|MJ|GJ)\)\s*:?\s*\d)[^\n]*', re.I | re.M)
QUANTITY = re.compile(SIGNED + r'[ \t]*(kWh|MWh|MJ|GJ|m³|m3)\b(?!\s*/)', re.I)


def parse_date(text):
    year, month, day = [int(x) for x in re.findall(r'\d+', text)[:3]]
    return date(year, month, day)


def invoice_kind(text):
    """A számla típusa az elsőként előforduló jellemző kulcsszó szerint (fejléc, szolgáltató)."""
    hits = [(m.start(), kind) for kind, pattern in KIND_WORDS for m in [re.search(pattern, text, re.I)] if m]
    return min(hits)[1] if hits else None


def to_mwh(kind, amount, unit):
    unit = unit.lower()
    if unit == 'kwh':
        return amount / 1000, ''
    if unit == 'mwh':
        return amount, ''
    if unit == 'mj':
        return amount / 3600, 'MJ / 3,6 = kWh'
    if unit == 'gj':
        if kind == 'tavho':
            return amount * GJ_TO_MWH_HEAT, '1 GJ = 277,78 kWh'
        return amount / D('3.6'), 'GJ × 1000 / 3,6 = kWh'
    return None, ''


def thousands(raw, unit):
    """„28.764 MJ”: kWh-nál és MJ-nál a pont ezres tagolás, MWh-nál és GJ-nál tizedesjel."""
    if unit.lower() in ('kwh', 'mj') and re.fullmatch(r'-?\d{1,3}(?:\.\d{3})+', raw.strip()):
        return raw.replace('.', '')
    return raw


def best_energy(kind, line):
    """Egy sor mennyiségei közül a kWh-t választja, utána MWh, MJ, GJ sorrendben."""
    pairs = [(num(thousands(m[1], m[2])), m[2]) for m in QUANTITY.finditer(line)]
    before = re.search(r'\((kWh|MWh|MJ|GJ)\)\s*:?\s*' + NUMBER, line, re.I)
    if before:
        pairs.append((num(thousands(before[2], before[1])), before[1]))
    for unit in ('kwh', 'mwh', 'mj', 'gj'):
        for amount, u in pairs:
            if u.lower() == unit:
                return to_mwh(kind, amount, u)
    return None, ''


def gas_from_volume(text, line=None):
    volume = re.search(NUMBER + r'[ \t]*m(?:³|3)', line) if line else re.search(
        r'(?:gáz\w*|elszámolt\s+mennyiség|fogyasztás)[^\n\d]{0,20}?' + NUMBER + r'[ \t]*m(?:³|3)', text, re.I)
    calorific = re.search(r'(?:hőérték|égéshő|fűtőérték)\w*[^\n\d]{0,20}?' + NUMBER + r'[ \t]*(?:MJ\s*/\s*m)?', text, re.I)
    if volume and calorific:
        return (num(volume[1]) * num(calorific[1]) / D('3.6') / 1000,
                f'{volume[0].strip()} × {calorific[1]} MJ/m³ / 3,6 = kWh')
    return None, ''


def extract_quantity(kind, text, is_correction):
    """(mező, érték MWh-ban vagy m³-ben, idézet, átváltás) vagy None."""
    if kind == 'viz':
        m = re.search(r'Vízfogyasztás\s*:?\s*' + NUMBER + r'[ \t]*m(?:³|3)', text, re.I) or \
            re.search(r'(?:Ivóvíz|Víz)[^\n]*?' + NUMBER + r'[ \t]*m(?:³|3)', text, re.I)
        return ('V01', num(m[1]), m[0].strip(), '') if m else None
    if kind == 'pb':
        for line in text.splitlines():
            if not re.search(r'palack|PB|propán', line, re.I) or re.search(r'betét|kaució|bérleti', line, re.I):
                continue
            count = re.search(NUMBER + r'[ \t]*db\b', line)
            if count:
                bottle = re.search(r'(\d+(?:,\d+)?)[ \t]*kg', line)
                kg_each = num(bottle[1]) if bottle else PB_BOTTLE_KG
                kg = num(count[1]) * kg_each
                return ('E07', kg * num(FACT['lpg_kg']['kwh']) / 1000, line.strip(),
                        f'{count[1]} db × {kg_each} kg × {FACT["lpg_kg"]["kwh"]} kWh/kg')
            weight = re.search(NUMBER + r'[ \t]*kg\b', line)
            if weight and re.search(r'mennyiség|töltet|gáz', line, re.I):
                return ('E07', num(weight[1]) * num(FACT['lpg_kg']['kwh']) / 1000, line.strip(),
                        f'kg × {FACT["lpg_kg"]["kwh"]} kWh/kg')
        return None
    key = {'aram': 'E01', 'gaz': 'E03', 'tavho': 'E04'}[kind]
    lines = []
    if is_correction:
        lines += [m[0] for m in re.finditer(r'^[^\n]*Helyes(?:bített)?\s+(?:mennyiség|fogyasztás|energia)[^\n]*', text, re.I | re.M)]
        if not lines:
            delta = re.search(r'^[^\n]*(?:Különbözet|Módosítás|Változás)[^\n]*', text, re.I | re.M)
            if delta:
                value, note = best_energy(kind, delta[0])
                if value is not None:
                    return key, value, delta[0].strip(), 'különbözet: az eredeti számlához adva'
    candidates = [m[0] for m in ENERGY_LINE.finditer(text)]
    consumption = list(dict.fromkeys(l for l in candidates if not DISTRACTOR.search(l)))
    if not is_correction and len(consumption) > 1:
        totals = [l for l in consumption if re.search(r'összes', l, re.I) or not TARIFF.search(l)]
        if len(totals) == 1:
            consumption = totals
        elif all(TARIFF.search(l) for l in consumption):
            parts = [(best_energy(kind, l), l) for l in consumption]
            if all(v is not None for (v, _), _ in parts):
                return (key, sum(v for (v, _), _ in parts), ' + '.join(l.strip() for _, l in parts),
                        'tarifazónák/részek összege')
    if not consumption and not is_correction:
        # Tartalék: zónánkénti díjtételek (csúcs/völgy, nappali/éjszakai) összege.
        zones = list(dict.fromkeys(l.strip() for l in text.splitlines()
                                   if TARIFF.search(l) and re.search(r'energia|díj', l, re.I)
                                   and not re.search(r'alapdíj|teljesítmény|rendszerhasználat', l, re.I)))
        zone_values = [(best_energy(kind, l)[0], l) for l in zones]
        zone_values = [(v, l) for v, l in zone_values if v is not None]
        if len(zone_values) > 1:
            return key, sum(v for v, _ in zone_values), ' + '.join(l for _, l in zone_values), 'zónánkénti díjtételek összege'
    lines += [l for l in consumption if re.match(r'\s*Elszámolt', l, re.I)] + consumption + candidates
    for line in lines:
        value, note = best_energy(kind, line)
        if value is None and kind == 'gaz':
            value, note = gas_from_volume(text, line)
        if value is not None:
            return key, value, line.strip(), note
    if kind == 'gaz':
        value, note = gas_from_volume(text)
        if value is not None:
            return key, value, 'gázmennyiség és hőérték', note
    # Végső tartalék: az első díjtétel mennyisége (pl. „Hődíj 85,4 GJ”).
    for line in text.splitlines():
        if re.search(r'díj|energia|hő', line, re.I) and not re.search(r'Ft/(?:hó|év)|alapdíj|teljesítmény', line, re.I):
            value, note = best_energy(kind, line)
            if value is not None:
                return key, value, line.strip(), (note + ' · ' if note else '') + 'díjtétel mennyisége'
    return None


def fuel_factor(product):
    if 'lpg' in product or 'autógáz' in product:
        return 'E07', 'lpg_l'
    if 'benzin' in product or product.startswith(('esz', 'super')):
        return 'E06', 'benzin'
    if 'gázolaj' in product or 'dízel' in product or 'diesel' in product:
        return 'E05', 'gazolaj'
    return None


def neighbour_outliers(series, factor=2):
    """Hónapok, amelyek a két szomszédjuk mindegyikétől legalább factor-szorosan eltérnek."""
    out = []
    for i in range(1, len(series) - 1):
        prev, cur, nxt = series[i - 1][1], series[i][1], series[i + 1][1]
        if prev > 0 and nxt > 0 and (cur > factor * max(prev, nxt) or cur * factor < min(prev, nxt)):
            out.append(series[i][0])
    return out


class Period(NamedTuple):
    start: date
    end: date
    opening: Any
    closing: Any
    calorific: Any
    meter: str
    name: str
    number: str
    value: Any
    correction: bool


NAV_UNITS = {'KWH': 'kWh', 'LITER': 'l', 'CUBIC_METER': 'm³', 'PIECE': 'db', 'KILOGRAM': 'kg', 'TON': 't'}


def nav_invoice_text(data):
    """NAV Online Számla (3.0) XML számla átalakítása a helyi számlaolvasó szöveges formájára."""
    import base64
    from xml.etree import ElementTree
    if len(data) > 5 * 1024 * 1024 or b'<!DOCTYPE' in data[:2048] or b'<!ENTITY' in data:
        raise ValueError('Nem támogatott XML.')
    root = ElementTree.fromstring(data)

    def strip(tree):
        for element in tree.iter():
            element.tag = element.tag.split('}')[-1]
        return tree

    root = strip(root)
    encoded = root.find('.//invoiceData')
    if encoded is not None and (encoded.text or '').strip():
        root = strip(ElementTree.fromstring(base64.b64decode(encoded.text)))

    def get(path):
        node = root.find('.//' + path)
        return (node.text or '').strip() if node is not None else ''

    if not get('invoiceNumber'):
        raise ValueError('Nem NAV Online Számla XML.')
    lines = [get('supplierName'), 'NAV Online Számla adatai', f"Számla sorszáma {get('invoiceNumber')}",
             f"Vevő {get('customerName')}"]
    if get('originalInvoiceNumber'):
        lines.append(f"Helyesbített számla {get('originalInvoiceNumber')}")
    start, end = get('invoiceDeliveryPeriodStart'), get('invoiceDeliveryPeriodEnd')
    if start and end:
        lines.append(f'Elszámolási időszak {start} – {end}')
    for line in root.iter('line'):
        description = (line.findtext('lineDescription') or '').strip()
        quantity = (line.findtext('quantity') or '').strip()
        unit = (line.findtext('unitOfMeasure') or '').strip()
        unit = line.findtext('unitOfMeasureOwn') or unit if unit == 'OWN' else NAV_UNITS.get(unit, unit)
        if description and quantity:
            prefix = 'Helyes mennyiség ' if get('originalInvoiceNumber') else ''
            lines.append(f'{prefix}{description} {quantity} {unit.strip()}')
    return '\n'.join(lines)


FAILED_HINTS = [
    (('uzemanyag', 'tankol', 'kivonat'), ('E05', 'E06', 'E07')),
    (('foldgaz', 'gazszamla'), ('E03',)),
    (('villamos', 'aram'), ('E01',)),
    (('tavho', 'futes'), ('E04',)),
    (('viz',), ('V01',)),
    (('pb', 'palack'), ('E07',)),
    (('hulladek',), ('H01', 'H02', 'H03', 'H04', 'H05', 'H06')),
]

HEADER_KEYS = {'Törzsszám', 'Dátum', 'Hónap', 'Igazolás száma', 'Rendszám / azonosító'}


def iso_dates(header, value):
    """Dátumoszlopok egységesítése ÉÉÉÉ-HH-NN formára (2014.02.20., 2014-02-20 00:00:00)."""
    if 'dátum' not in str(header).lower() or value in (None, ''):
        return value
    parts = re.findall(r'\d+', str(value))
    if len(parts) >= 3 and len(parts[0]) == 4:
        return f'{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}'
    return value


COMPANIES = {company['azonosito']: company['cegnev'] for company in CAT['cegek']}


def normalized_name(text):
    folded = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in folded if not unicodedata.combining(c))))


def identify_company(text):
    candidate = normalized_name(text)
    for cid, name in COMPANIES.items():
        expected = normalized_name(name)
        if candidate == expected or candidate.startswith(expected + " "):
            return cid
    return None


class MixedCompanies(ValueError):
    pass


class Company:
    def __init__(self, cid=None):
        self.cid = cid
        self.company_source = None
        self.values = {}
        self.sources = defaultdict(list)
        self.flags = set()
        self.warnings = []
        self.invoices = {}
        self.replaced = set()
        self.grid = defaultdict(list)
        self.revenue = None
        self.seen = set()
        self.flag_sources = defaultdict(list)
        self.periods = defaultdict(list)
        self.fuel_plates = set()
        self.fuel_months = defaultdict(D)
        self.fleet_plates = None
        self.fleet_source = ''
        self.failed = []

    def flags_for(self, code, source):
        """Anomália rögzítése a kiváltó dokumentummal együtt."""
        self.flags.add(code)
        if source not in self.flag_sources[code]:
            self.flag_sources[code].append(source)

    def record_company(self, text, source):
        cid = identify_company(text)
        if cid is None:
            return
        if self.cid and self.cid != cid:
            raise MixedCompanies(
                f"Két cég dokumentumai szerepelnek a csomagban: {COMPANIES[self.cid]} "
                f"({self.company_source or 'mintacég'}) és {COMPANIES[cid]} ({source}). "
                "Egy feldolgozáshoz egy cég fájljait töltsd fel."
            )
        self.cid = cid
        if self.company_source is None:
            self.company_source = source

    def set(self, key, value, source):
        self.values[key] = value
        self.sources[key].append(source)

    def add(self, key, amount, source):
        self.set(key, self.values.get(key, 0) + amount, source)

    def ingest(self, name, data, model=None):
        path = Path(name)
        if path.name == 'tulajdonosi_valaszok.md' or 'referencia' in name.lower():
            return
        fingerprint = sha256(data).digest()
        if fingerprint in self.seen:
            return
        self.seen.add(fingerprint)
        if path.suffix.lower() == '.json':
            meta = json.loads(data)
            if not isinstance(meta, dict) or not any(k in meta for k in ('cegnev', 'telephelyek', 'netto_arbevetel_mft')):
                raise ValueError('Ismeretlen JSON.')
            if isinstance(meta.get('cegnev'), str):
                self.record_company(meta['cegnev'], f'{name} · cégnév')
            if meta.get('netto_arbevetel_mft') is not None:
                self.revenue = meta['netto_arbevetel_mft']
            sites = meta.get('telephelyek') or []
            for key, prop in [('T01','osszterulet_m2'),('T02','burkolt_beepitett_terulet_m2')]:
                if sites and all(s.get(prop) is not None for s in sites):
                    self.set(key,sum(num(s[prop]) for s in sites),f'{name} · {prop}')
            return
        if path.suffix.lower() == '.xml':
            text = nav_invoice_text(data)
            for buyer in re.finditer(r'^Vevő (.+)$', text, re.M):
                self.record_company(buyer[1], f'{name} · NAV Online Számla vevő')
            if not self.invoice(name + ' · NAV Online Számla', text):
                raise ValueError('A NAV-számla tételei között nem találtunk energia-, víz- vagy üzemanyag-mennyiséget.')
            return
        doc = load_document(name, data)
        if path.suffix.lower() == '.xlsx':
            for cell, text in doc.sources.items():
                if cell.endswith('!A1'):
                    self.record_company(text, f'{name} · {cell}')
            if self.excel(name,doc.sources):
                return
        else:
            body = '\n'.join(doc.sources.values()).replace('\r','')
            for buyer in re.finditer(r'^(?:Vevő|Ügyfél|Megrendelő)[ \t]*:?[ \t]*(?:\n)?([^\n]+)', body, re.I | re.M):
                self.record_company(buyer[1], f'{name} · {buyer[0]}')
            if self.invoice(name,body):
                return
        if doc.images:
            self.flags_for('SZKENNELT_DOKUMENTUM', f'{name} · csak képként olvasható oldal')
        if model is None:
            raise ValueError('A dokumentum csak képként vagy ismeretlen szerkezetben olvasható. '
                             'Kapcsold be az MI-értelmezést, vagy add meg kézzel az érintett adatot.')
        result, _ = model.interpret(doc)
        self.from_model(name, result)

    def from_model(self, name, result):
        """A modell tételeit ugyanazokkal a szabályokkal számolja, mint a helyi olvasót."""
        kind = result['tipus']
        key = {'aram': 'E01', 'foldgaz': 'E03', 'tavho': 'E04', 'viz': 'V01'}.get(kind)
        share, period_note = D(1), ''
        dates = re.findall(DATE, result.get('idoszak') or '')
        if len(dates) == 2:
            a, b = [parse_date(x) for x in dates]
            days = (min(b, YEAR_END) - max(a, YEAR_START)).days + 1
            if days <= 0:
                self.warnings.append(f'{name} · a tárgyéven kívüli időszak, nem számítottuk be.')
                return
            share = D(days) / ((b - a).days + 1)
            if share != 1:
                period_note = f' · időarányosan {days}/{(b - a).days + 1} nap'
                self.flags_for('IDOSZAK_ATNYULIK', f'{name} · MI · {result["idoszak"]}')
        number = result.get('bizonylatszam') or name
        if result.get('helyesbiti'):
            self.replaced.add(result['helyesbiti'])
            self.flags_for('HELYESBITO_SZAMLA', f'{name} · MI · a(z) {result["helyesbiti"]} számlát helyettesíti')
        matched = False
        energy = []
        for row in result['tetelek']:
            role, unit = row['szerep'], (row['egyseg'] or '').lower().replace('m3', 'm³')
            label = row['megnevezes'].lower()
            quote = f"{name} · MI · {row['forrashely']} · {row['idezet']}"
            if role == 'nem_uzemanyag_tetel':
                self.flags_for('NEM_UZEMANYAG_TETEL', quote)
                continue
            if role == 'uzemanyag_tetel' and unit in ('l', 'liter'):
                factor = fuel_factor(label)
                if factor:
                    fkey, fuel = factor
                    self.add(fkey, num(row['mennyiseg']) * num(FACT[fuel]['kwh']) / 1000, quote)
                    matched = True
                    plate = PLATE.search(row['idezet'])
                    if plate:
                        self.fuel_plates.add(plate[0])
                continue
            if role == 'helyben_felhasznalt' and unit in ('kwh', 'mwh'):
                self.add('E02', num(row['mennyiseg']) / (1000 if unit == 'kwh' else 1), quote)
                matched = True
                continue
            if role != 'elszamolt_fogyasztas' or not key:
                continue
            amount = num(row['mennyiseg'])
            if key == 'V01':
                if unit == 'm³':
                    energy.append((amount, quote, ''))
                continue
            if kind == 'foldgaz' and unit == 'db':
                continue
            value, note = to_mwh('tavho' if key == 'E04' else 'gaz', amount, unit)
            if value is None and kind == 'foldgaz' and unit == 'm³':
                value, note = gas_from_volume(row['idezet'] + '\n' + ' '.join(result['ellenorizendo']), row['idezet'])
            if value is None:
                self.warnings.append(f'{quote} · ismeretlen mértékegység ({unit}), kézzel ellenőrizd.')
                continue
            if unit == 'mj':
                self.flags_for('MERTEKEGYSEG_MJ', quote)
            if unit == 'gj' and key == 'E04':
                self.flags_for('MERTEKEGYSEG_GJ', quote)
            energy.append((value, quote, note))
        if energy and key:
            # Számlánként egy összeg: több azonos szerepű sor esetén összeadjuk őket.
            total = sum(v for v, _, _ in energy)
            source = ' + '.join(q + (f' · {n}' if n else '') for _, q, n in energy) + period_note
            self.invoices[number] = (key, total * share, source)
            matched = True
        if kind == 'uzemanyag' and re.search(r'AdBlue|mosás', json.dumps(result, ensure_ascii=False), re.I):
            self.flags_for('NEM_UZEMANYAG_TETEL', f'{name} · MI')
        self.warnings.extend(f'{name} · {s}' for s in result['ellenorizendo'])
        if not matched:
            raise ValueError('A modell nem adott összegezhető tételt; az érintett adatot add meg kézzel.')
        self.warnings.append(f'{name} · Az MI által kiolvasott tételeket vesd össze az eredeti dokumentummal.')

    def invoice(self, name, text):
        """Determinisztikus számlaolvasás a dokumentum típusa szerint."""
        if not text:
            return False
        if FUEL_DOC.search(text) or len(FUEL_LINE.findall(text)) >= 2:
            return self.fuel(name, text)
        kind = invoice_kind(text)
        if kind is None:
            return False
        invoice = re.search(r'^\s*Számla\s+(?:sor)?száma\s*:?\s*(\S+)', text, re.I | re.M)
        number = invoice[1] if invoice else name
        correction = re.search(r'(?:Helyesbített|Eredeti|Módosított|Hivatkozott|Helyesbítendő)\s+számla(?:\s+(?:sor)?száma)?\s*:?\s*(\S+)', text, re.I) \
            or re.search(r'Helyesbítő\s+számla\s+(?:a|az|a\(z\))\s+(\S+)\s+(?:sz\.\s+)?számlához', text, re.I)
        period = PERIOD.search(text)
        share = D(1)
        a = b = None
        if period:
            a, b = [parse_date(x) for x in period.groups()]
            days = (min(b, YEAR_END) - max(a, YEAR_START)).days + 1
            if days <= 0:
                self.warnings.append(f'{name} · a számla időszaka a tárgyéven kívül esik, nem számítottuk be.')
                return True
            share = D(days) / ((b - a).days + 1)
            if share != 1:
                self.flags_for('IDOSZAK_ATNYULIK', f'{name} · {period[0]} · {days} nap / {(b - a).days + 1} nap')
        found = extract_quantity(kind, text, correction is not None)
        if found is None:
            return False
        key, value, quote, note = found
        source = f'{name} · {quote}'
        if note:
            source += f' · {note}'
        if share != 1:
            source += f' · időarányosan {days}/{(b - a).days + 1} nap'
        self.invoices[number] = (key, value * share, source)
        if correction and note.startswith('különbözet'):
            self.flags_for('HELYESBITO_SZAMLA', f'{name} · különbözeti helyesbítés a(z) {correction[1]} számlához')
        elif correction:
            self.replaced.add(correction[1])
            self.flags_for('HELYESBITO_SZAMLA', f'{name} · a(z) {correction[1]} számlát helyettesíti')
        if key == 'E07' and ' db' in quote:
            self.flags_for('MERTEKEGYSEG_DARAB_KG', source)
        if key == 'E03' and re.search(r'\bMJ\b', quote) and not re.search(r'kWh', quote):
            self.flags_for('MERTEKEGYSEG_MJ', source)
        if key == 'E04' and re.search(r'\bGJ\b', quote):
            self.flags_for('MERTEKEGYSEG_GJ', source)
        if key in ('E01', 'E03', 'E04') and period:
            unit = {'E01': '(kWh)', 'E03': '(m³|m3)', 'E04': r'(GJ|kWh|MWh)'}[key]
            start = re.search(r'Nyitó\s+mérőállás\s*:?\s*' + NUMBER + r'\s*' + unit, text, re.I)
            end = re.search(r'Záró\s+mérőállás\s*:?\s*' + NUMBER + r'\s*' + unit, text, re.I)
            if key == 'E04' and start and end:
                start = (to_mwh('tavho', num(start[1]), start[2])[0],)
                end = (to_mwh('tavho', num(end[1]), end[2])[0],)
            calorific = re.search(r'hőérték\s*:?\s*' + NUMBER + r'\s*MJ\s*/\s*m', text, re.I)
            meter = re.search(r'Mérő\s+gyári\s+száma\s*:?\s*(\S+)', text, re.I)
            self.periods[key].append(Period(
                a, b, (start[0] if key == 'E04' else num(start[1])) if start else None,
                (end[0] if key == 'E04' else num(end[1])) if end else None,
                num(calorific[1]) if calorific else None, meter[1] if meter else '', name,
                number, value * share, correction is not None))
        return True

    def fuel(self, name, text):
        """Üzemanyagkártya-kivonat: literből MWh a kiadott energiatartalommal."""
        matched = False
        month = MONTH_IN_TITLE.search(text)
        totals = defaultdict(D)
        for m in FUEL_LINE.finditer(text):
            product = m['product'].lower()
            factor = fuel_factor(product)
            if factor is None:
                continue
            key, fuel = factor
            liters = num(m['qty'])
            line = text[text.rfind('\n', 0, m.start()) + 1:].split('\n', 1)[0].strip()
            self.add(key, liters * num(FACT[fuel]['kwh']) / 1000,
                     f'{name} · {line} · {m["qty"]} l × {str(FACT[fuel]["kwh"]).replace(".", ",")} kWh/l')
            totals[key] += liters
            matched = True
            plate = PLATE.search(text[text.rfind('\n', 0, m.start()) + 1:m.start()])
            if plate:
                self.fuel_plates.add(plate[0])
        if re.search(r'AdBlue|autómosás|ablakmosó|motorolaj|kávé|élelmiszer', text, re.I):
            self.flags_for('NEM_UZEMANYAG_TETEL', f'{name} · nem üzemanyag tétel kihagyva')
        if matched and month:
            self.fuel_months[MONTHS.index(month[1].lower()) + 1] += sum(totals.values())
        return matched

    def excel(self,name,cells):
        sheets=defaultdict(lambda:defaultdict(dict))
        for ref,value in cells.items():
            sheet,cell=ref.rsplit('!',1)
            col,row=re.fullmatch(r'([A-Z]+)(\d+)',cell).groups()
            sheets[sheet][int(row)][col]=value
        handled=False
        for sheet,lines in sheets.items():
            for row in lines.values():
                for col,value in row.items():
                    row[col]=value.strip() if isinstance(value,str) else value
            header=next((i for i,row in sorted(lines.items()) if HEADER_KEYS & set(row.values())),None)
            if header is None:
                continue
            headers={k:v for k,v in lines[header].items() if isinstance(v,str) and v}
            data=[{headers[k]:iso_dates(headers[k],v) for k,v in row.items() if k in headers and headers[k]}
                  for i,row in lines.items() if i>header and len(row)>1]
            src=f'{name} · {sheet} · {header+1}–{max(lines)}. sor'
            if 'Törzsszám' in headers.values():
                self.workforce(data,src)
            elif 'Munkaképtelenség (nap)' in headers.values():
                accidents=[r for r in data if str(r.get('Dátum','')).startswith('2025')
                           and num(r.get('Munkaképtelenség (nap)') or 0)>=1]
                self.set('S01',len(accidents),src+' · 2025-ös, legalább 1 nap munkaképtelenség')
                self.set('S02',sum(str(r.get('Halálos','')).lower()=='igen' for r in accidents),src)
            elif 'Helyben felhasznált (kWh)' in headers.values():
                months=[r for r in data if str(r.get('Hónap','')).lower() not in ('összesen','éves összesen')
                        and r.get('Helyben felhasznált (kWh)') not in (None,'')]
                self.set('E02',sum(num(r['Helyben felhasznált (kWh)']) for r in months)/1000,src+' · helyben felhasznált kWh / 1000')
                for column in [c for c in headers.values() if '(kWh)' in c]:
                    series=[(r.get('Hónap'),num(r[column])) for r in months if r.get(column) not in (None,'')]
                    for month in neighbour_outliers(series):
                        self.flags_for('KIUGRO_ERTEK',f'{name} · {sheet} · {month} · {column}')
            elif any(v.startswith('Ledolgozott órák') for v in headers.values()):
                hours=next(v for v in headers.values() if v.startswith('Ledolgozott órák'))
                self.set('S03',sum(num(r[hours]) for r in data
                                   if 'összes' not in str(r.get('Hónap','')).lower() and r.get(hours) not in (None,'')),src)
            elif 'Hulladékkód (HAK)' in headers.values():
                sums=[D(0)]*6
                for r in data:
                    if not str(r.get('Átadás dátuma','')).startswith('2025'):
                        continue
                    tons=num(r['Mennyiség'])
                    unit=str(r['Mértékegység']).strip().lower()
                    if unit in ('kg','kilogramm'):
                        tons/=1000
                    elif unit in ('t','tonna'):
                        self.flags_for('MERTEKEGYSEG_TONNA',f"{name} · {r.get('Hulladékkód (HAK)')} · {r['Mennyiség']} {r['Mértékegység']}")
                    else:
                        self.warnings.append(f"{name} · {r.get('Hulladékkód (HAK)')} · {r['Mennyiség']} {r['Mértékegység']}: "
                                             'nem tömegegység, tonnára váltva kézzel add hozzá a hulladék mezőihez.')
                        continue
                    code=str(r['Kezelési kód']).replace(' ','').upper()
                    sums[0]+=tons
                    sums[1 if '*' in r['Hulladékkód (HAK)'] else 2]+=tons
                    if code in {f'R{i}' for i in range(2,12)}:
                        sums[3]+=tons
                    elif code=='R1':
                        sums[4]+=tons
                    elif code.startswith('D'):
                        sums[5]+=tons
                for i,v in enumerate(sums,1):
                    self.set(f'H{i:02}',v,src+' · átadások tonnában, kezelési kód szerint')
            elif 'Rendszám / azonosító' in headers.values():
                self.fleet_source=name
                self.fleet_plates=(self.fleet_plates or set())|{str(r['Rendszám / azonosító']).strip() for r in data if r.get('Rendszám / azonosító')}
                for r in data:
                    if re.search(r'elad|értékesít|kivon|selejt|forgalomba|új beszerzés|2025[.-]\d',str(r),re.I):
                        self.flags_for('FLOTTA_VALTOZAS',f"{name} · {r.get('Rendszám / azonosító')} · {' · '.join(map(str,r.values()))}")
            else:
                continue
            handled=True
        return handled

    def workforce(self,rows,src):
        def active(r,day):
            return r['Belépés dátuma'][:10]<=day and (not r.get('Kilépés dátuma') or r['Kilépés dátuma'][:10]>=day)
        end=[r for r in rows if active(r,'2025-12-31')]
        men=[r for r in end if r['Nem']=='férfi']
        women=[r for r in end if r['Nem']=='nő']
        def avg(records,fn):
            return sum(fn(r) for r in records)/len(records) if records else 0
        def wage(r):
            return num(r['Havi bruttó alapbér (Ft)'])/(num(r['Heti munkaóra'])*52/12)
        def hours(r):
            return num(r['Képzési órák 2025'])
        left=sum(r.get('Kilépés dátuma','').startswith('2025') for r in rows)
        values=[len(end),len(men),len(women),ratio(len(women),len(end)),
                sum(r['Munkaszerződés']=='határozatlan' for r in end),
                sum(r['Munkaszerződés']=='határozott' for r in end),
                sum(num(r['Heti munkaóra'])==40 for r in end),
                sum(num(r['Heti munkaóra'])<40 for r in end),left,
                ratio(2*left,len(end)+sum(active(r,'2025-01-01') for r in rows))]
        for i,v in enumerate(values,1):
            self.set(f'M{i:02}',v,src+' · év végi állomány / tárgyévi változások')
        below=[r for r in end if num(r['Havi bruttó alapbér (Ft)'])<MINIMUM_WAGE*num(r['Heti munkaóra'])/40]
        pay=not below
        for r in below:
            self.flags_for('MINIMALBER_ALATT',f"{src} · törzsszám {r.get('Törzsszám')} · {r['Havi bruttó alapbér (Ft)']} Ft, heti {r['Heti munkaóra']} óra")
        for i,v in enumerate([pay,ratio(avg(men,wage)-avg(women,wage),avg(men,wage)),
                              ratio(sum(r['Kollektív szerződés hatálya alá tartozik']=='igen' for r in end),len(end)),
                              avg(men,hours),avg(women,hours),avg(end,hours)],1):
            self.set(f'J{i:02}',v,src+' · év végi állomány')

    def finish(self):
        for number,(key,value,source) in self.invoices.items():
            if number not in self.replaced:
                self.add(key,value,source)
            else:
                self.sources[key].append(f'KIHAGYVA (helyesbítő számla felülírja): {source}')
        for failed in self.failed:
            lowered=normalized_name(failed)
            for words,keys in FAILED_HINTS:
                if any(w in lowered for w in words):
                    for key in keys:
                        self.sources[key].append(f'FIGYELEM: kimaradt, fel nem dolgozott dokumentum: {failed}')
        self.check_periods()
        if self.fleet_plates is not None and self.fuel_plates - self.fleet_plates:
            for plate in sorted(self.fuel_plates - self.fleet_plates):
                self.flags_for('FLOTTA_VALTOZAS', f'{plate} · tankolt az üzemanyag-kivonatokon, de a flottalistán ({self.fleet_source}) nem szerepel')
        months=sorted(self.fuel_months.items())
        for month in neighbour_outliers([(MONTHS[m-1],v) for m,v in months if m-1 in range(12)],3):
            self.flags_for('KIUGRO_ERTEK', f'Üzemanyag-kivonat · {month} · havi literösszeg')
        return {'ceg':self.cid,'ertekek':{k:typed(k,v) for k,v in self.values.items()},
                'forrasok':{k:'\n'.join(v) for k,v in self.sources.items()},
                'anomaliak':sorted(self.flags),'anomalia_forrasok':{k:v for k,v in self.flag_sources.items()},
                'warnings':self.warnings,'revenue':self.revenue,
                'raw':{k:str(v) for k,v in self.values.items()}}

    def check_periods(self):
        """Hiányzó számla pótlása mérőállásból, a pótolhatatlan hiány jelzése, kiugró hónapok."""
        labels={'E01':'villamos energia','E03':'földgáz','E04':'távhő'}
        for key,records in self.periods.items():
            records=[r for r in records if r.number not in self.replaced]
            by_meter=defaultdict(list)
            for r in records:
                by_meter[r.meter].append(r)
            for readings in by_meter.values():
                readings.sort()
                for prev,nxt in zip(readings,readings[1:]):
                    gap=(nxt.start-prev.end).days
                    if gap<=1:
                        continue
                    where=f'{prev.name} és {nxt.name} között ({gap-1} nap)'
                    if key=='E01' and prev.closing is not None and nxt.opening is not None and nxt.opening>=prev.closing:
                        self.flags_for('HIANYZO_SZAMLA',where+' · pótolva a mérőállásokból')
                        self.add('E01',(nxt.opening-prev.closing)/1000,f'{prev.name} + {nxt.name} · mérőállások különbsége ({prev.closing} → {nxt.opening} kWh)')
                    elif key=='E03' and prev.closing is not None and nxt.opening is not None and nxt.opening>=prev.closing \
                            and (prev.calorific or nxt.calorific):
                        heat=[h for h in (prev.calorific,nxt.calorific) if h]
                        calorific=sum(heat)/len(heat)
                        self.flags_for('HIANYZO_SZAMLA',where+' · pótolva a mérőállásokból')
                        self.add('E03',(nxt.opening-prev.closing)*calorific/D('3.6')/1000,
                                 f'{prev.name} + {nxt.name} · mérőállás-különbség {nxt.opening-prev.closing} m³ × {calorific} MJ/m³ / 3,6')
                        self.warnings.append(f'Hiányzó földgázszámla: {where}. A mennyiséget a mérőállásokból, a szomszédos hőértékkel pótoltuk; ellenőrizd.')
                    elif key=='E04' and prev.closing is not None and nxt.opening is not None and nxt.opening>=prev.closing:
                        self.flags_for('HIANYZO_SZAMLA',where+' · pótolva a hőmennyiségmérő állásaiból')
                        self.add('E04',nxt.opening-prev.closing,f'{prev.name} + {nxt.name} · hőmennyiségmérő-állások különbsége')
                    else:
                        self.flags_for('HIANYZO_SZAMLA',where+' · nem pótolható')
                        self.warnings.append(f'Hiányzó {labels[key]}-számla: {where}. Töltsd fel, vagy add meg kézzel a mennyiséget.')
                first,last=min(r.start for r in readings),max(r.end for r in readings)
                if (first-YEAR_START).days>1 or (YEAR_END-last).days>1:
                    self.flags_for('HIANYZO_SZAMLA',f'{labels[key]} · a számlák csak {first:%Y.%m.%d.}–{last:%Y.%m.%d.} időszakot fedik le')
                    self.warnings.append(f'A {labels[key]}-számlák nem fedik le a teljes 2025-ös évet ({first:%Y.%m.%d.}–{last:%Y.%m.%d.}). Pótold a hiányzó számlát.')
                monthly=[r for r in readings if (r.end-r.start).days<=31]
                if key=='E01' and len(monthly)>3:
                    values=[r.value for r in monthly]
                    for r in monthly:
                        if r.value>2*median(values):
                            self.flags_for('KIUGRO_ERTEK',f'{r.name} · a havi medián több mint kétszerese')


def breakdown(parts):
    """Energiahordozónkénti levezetés: MWh × kg CO2e/kWh = t CO2e."""
    rows=[]
    for mwh,fuel,label in parts:
        f=FACT[fuel]
        factor=num(f['kgco2e'])/num(f['kwh'])
        rows.append(f'{label}: {mwh:.3f} MWh × {factor:.4f} kg CO2e/kWh = {mwh*factor:.3f} t CO2e')
    return '\n'.join(rows)


def typed(key,value):
    f=FIELDS[key]
    if f['tipus']=='logikai':
        if type(value) is not bool:
            raise ValueError(f'{key}: igen/nem válasz szükséges.')
        return value
    d=num(value)
    if not d.is_finite() or (f['tipus']=='egesz' and d!=int(d)):
        raise ValueError(f'{key}: hibás szám.')
    d=d.quantize(D(1).scaleb(-f['tizedes']),rounding=ROUND_HALF_UP)
    return int(d) if f['tipus']=='egesz' else float(d)


def review_defaults(draft):
    return {
        'fields': {k: (False if field['tipus'] == 'logikai' else 0)
                   for k, field in FIELDS.items() if k not in DERIVED and k not in draft['ertekek']},
        'green': 0,
        'revenue': 1 if draft.get('revenue') is None else draft['revenue'],
    }


def finalize(draft,answers,revenue,green):
    raw=draft['raw']
    values={k:(draft['ertekek'][k] if FIELDS[k]['tipus']=='logikai' else num(v)) for k,v in raw.items()}
    sources=dict(draft['forrasok'])
    defaults = review_defaults(draft)
    for k, v in defaults['fields'].items():
        values[k] = v
        sources[k] = 'Automatikus alapérték (a dokumentumokból nem derült ki, és nem érkezett rá válasz)'
    if green is None:
        green = defaults['green']
    if revenue is None:
        revenue = defaults['revenue']
    for k,v in answers.items():
        if k not in FIELDS or k in DERIVED:
            raise ValueError('Ismeretlen vagy számított mező.')
        values[k]=typed(k,v)
        if FIELDS[k]['tipus']!='logikai':
            values[k]=num(v)
        sources[k]='Felhasználói válasz a jóváhagyáskor'
    missing=set(FIELDS)-DERIVED-values.keys()
    if missing:
        raise ValueError('Hiányzó adatok: '+', '.join(sorted(missing)))
    e=[num(values[f'E{i:02}']) for i in range(1,8)]
    def ghg(mwh,fuel):
        f=FACT[fuel]
        return mwh*num(f['kgco2e'])/num(f['kwh'])
    green=num(green)
    if green<0 or green>e[0] or num(revenue)<=0:
        raise ValueError('Ellenőrizd az árbevételt és az igazolt zöldáram mennyiségét.')
    scope1=sum(ghg(e[index],fuel) for index,fuel in [(2,'foldgaz'),(4,'gazolaj'),(5,'benzin'),(6,'lpg_kg')])
    scope2=ghg(e[0],'villamos_halozat')+ghg(e[3],'tavho')
    formulas={
        'E08':(sum(e),'E01–E07 összege'),'E09':(e[1]+green,f'E02 + igazolt zöldáram ({green} MWh)'),
        'E10':(sum(e)-e[1]-green,'E08 − E09'),'E11':(ratio(e[1]+green,sum(e)),'100 × E09 / E08'),
        'G01':(scope1,breakdown([(e[2],'foldgaz','E03 földgáz'),(e[4],'gazolaj','E05 gázolaj'),(e[5],'benzin','E06 benzin'),(e[6],'lpg_kg','E07 PB-gáz')])),
        'G02':(scope2,breakdown([(e[0],'villamos_halozat','E01 hálózati áram'),(e[3],'tavho','E04 távhő')])),'G03':(scope1+scope2,'G01 + G02'),
        'G04':((scope1+scope2)/num(revenue),f"G03 / {str(revenue).replace('.', ',')} millió Ft árbevétel"),
        'M04':(ratio(values['M03'],values['M01']),'100 × M03 / M01'),
        'S04':(ratio(values['S01'],values['S03'])*10000,'1 000 000 × S01 / S03'),
        'H07':(ratio(values['H04'],values['H01']),'100 × H04 / H01')}
    if draft.get('revenue') is None and num(revenue) == defaults['revenue']:
        v, source = formulas['G04']
        formulas['G04'] = (v, source + ' · árbevétel hiányában becsült érték')
    for k,(v,s) in formulas.items():
        values[k]=v
        sources[k]=s
    return {'formatum':CAT['formatum'],'ceg':draft['ceg'],'ertekek':{k:typed(k,values[k]) for k in FIELDS},
            'anomaliak':draft['anomaliak'],'forrasok':sources}
