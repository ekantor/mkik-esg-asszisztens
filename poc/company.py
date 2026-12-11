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

from .documents import load_document
from .fuel_check import check_fuel, printed_number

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
    return D(str(value).replace(' ', '').replace('\xa0','').replace(',', '.'))


def ratio(a,b):
    return 100*num(a)/num(b) if b else D(0)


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
        self.evidence = defaultdict(list)
        self.warnings = []
        self.fuel_checks = []
        self.invoices = {}
        self.replaced = set()
        self.grid = defaultdict(list)
        self.revenue = None
        self.seen = set()
        self.fleet = set()
        self.fleet_source = None
        self.fuel_plates = defaultdict(set)
        self.revenue_source = None
        self.profile = {}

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

    def flag(self, code, evidence):
        if evidence not in self.evidence[code]:
            self.evidence[code].append(evidence)

    def set(self, key, value, source):
        self.values[key] = value
        self.sources[key].append(source)

    def add(self, key, amount, source):
        self.set(key, self.values.get(key, 0) + amount,
                 f"{source} → {amount} {FIELDS[key]['mertekegyseg']}")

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
            for prop in ('jogi_forma','fo_tevekenyseg_teaor08','orszag','szekhely','merlegfoosszeg_mft'):
                if meta.get(prop) is not None:
                    self.profile[prop] = str(meta[prop])
            if meta.get('telephelyek'):
                self.profile['cimek'] = ', '.join(str(site['cim']) for site in meta['telephelyek'] if site.get('cim'))
            if meta.get('netto_arbevetel_mft') is not None:
                self.revenue_source = f'{name} · netto_arbevetel_mft'
                self.revenue = meta['netto_arbevetel_mft']
            sites = meta.get('telephelyek') or []
            for key, prop in [('T01','osszterulet_m2'),('T02','burkolt_beepitett_terulet_m2')]:
                if sites and all(s.get(prop) is not None for s in sites):
                    self.set(key,sum(num(s[prop]) for s in sites),f'{name} · telephelyek[*].{prop} · '+ ' + '.join(str(site[prop]) for site in sites))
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
            if self.invoice(name,body,doc.sources):
                return
        if doc.images:
            self.flag('SZKENNELT_DOKUMENTUM',name+' · képként beolvasott oldalak: '+', '.join(doc.images))
        if model is None:
            raise ValueError('A dokumentum értelmezéséhez modell vagy felhasználói ellenőrzés szükséges.')
        result, _ = model.interpret(doc)
        kind = result['tipus']
        matched = False
        for row in result['tetelek']:
            role,unit = row['szerep'],(row['egyseg'] or '').strip().lower()
            liters = None
            check = check_fuel(row, doc.images)
            if check:
                self.fuel_checks.append(dict(check, document=name))
                liters = printed_number(row['mennyiseg'])
                if liters is None:
                    self.warnings.append(f"{name} · {row['forrashely']} · olvashatatlan mennyiség, a sor kimaradt: {row['idezet']}")
                    continue
            label = row['megnevezes'].lower()
            key = {'aram':'E01','foldgaz':'E03','tavho':'E04','viz':'V01'}.get(kind)
            if role == 'nem_uzemanyag_tetel':
                self.flag('NEM_UZEMANYAG_TETEL',f"{name} · {row['forrashely']} · {row['idezet']}")
                continue
            if role == 'uzemanyag_tetel' and unit in ('l','liter'):
                key = 'E05' if 'gázolaj' in label or 'dízel' in label else 'E06' if 'benzin' in label else None
                if key:
                    factor = FACT['gazolaj' if key=='E05' else 'benzin']['kwh']
                    if liters is None:
                        liters = num(row['mennyiseg'])
                    amount = liters*num(factor)/1000
                    operation = f'× {factor} kWh/l / 1000'
            elif role == 'elszamolt_fogyasztas' and key:
                amount = num(row['mennyiseg'])
                operation = 'm³'
                if key != 'V01':
                    if unit == 'mj':
                        amount /= 3600
                        operation = 'MJ / 3600'
                    else:
                        scale = {'kwh':D('.001'),'mwh':1,'gj':D('.27778')}.get(unit)
                        if scale is None:
                            continue
                        amount *= scale
                        operation = f'× {scale} MWh/{unit}'
                    if (kind, unit) in {('foldgaz','mj'), ('tavho','gj')}:
                        self.flag('MERTEKEGYSEG_'+unit.upper(), f"{name} · {row['forrashely']} · {row['idezet']} · {operation}")
                elif unit not in ('m³','m3'):
                    continue
            else:
                continue
            if key:
                self.add(key, amount, f"{name} · MI · {row['forrashely']} · {row['idezet']} · {row['mennyiseg']} {operation}")
                matched = True
        self.warnings.extend(f'{name} · {s}' for s in result['ellenorizendo'])
        if not matched:
            raise ValueError('A modell nem adott összegezhető tételt.')
        self.warnings.append(f'{name} · Ellenőrizd a modell által értelmezett tételek időszakát és forrását.')

    def invoice(self,name,text,pages=None):
        if not text:
            return False
        def location(offset):
            for page, content in (pages or {}).items():
                length = len(content.replace('\r', ''))
                if offset < length:
                    return f'{name} · {page}'
                offset -= length + 1
            return name
        invoice = re.search(r'Számla sorszáma (\S+)',text)
        number = invoice[1] if invoice else name
        correction = re.search(r'Helyesbített számla (\S+)',text)
        period = re.search(r'időszak\s+(\d{4}\.\d\d\.\d\d)\.?\s*[–-]\s*(\d{4}\.\d\d\.\d\d)',text,re.I)
        days = total_days = 1
        if period:
            a,b = [date.fromisoformat(x.replace('.','-')) for x in period.groups()]
            days = (min(b,date(2025,12,31))-max(a,date(2025,1,1))).days+1
            if days <= 0:
                return True
            total_days = (b-a).days+1
            if days != total_days:
                self.flag('IDOSZAK_ATNYULIK',f'{name} · {a} – {b}, ebből {days} nap a tárgyévben')
        rules = [
            ('E01',r'Elszámolt fogyasztás '+NUMBER+r' kWh',D('.001')),
            ('E03',r'Helyes mennyiség [^\n]*?/ '+NUMBER+r' kWh',D('.001')),
            ('E03',r'Elszámolt (?:energia|hőmennyiség) '+NUMBER+r' kWh',D('.001')),
            ('E03',r'Elszámolt energia\s+'+NUMBER+r'\s+MJ',None),
            ('E04',r'(?:Elszámolt (?:hőenergia|energia|hőmennyiség)|Hőfogyasztás)\s+'+NUMBER+r'\s+GJ',D('.27778')),
            ('V01',r'Vízfogyasztás '+NUMBER+r' m³',D(1)),
            ('E07',r'Targoncagáz palack[^\n]*?\) '+NUMBER+r' db',D('11.5')*num(FACT['lpg_kg']['kwh'])/1000),
        ]
        for key,pattern,scale in rules:
            m=re.search(pattern,text,re.I)
            if not m:
                continue
            amount = num(m[1]) / 3600 if scale is None else num(m[1]) * scale
            operation = '/ 3600' if scale is None else f'× {scale}'
            ref = f'{location(m.start())} · {number} · {" ".join(m[0].split())} · {m[1]} {operation}'
            if key=='E07':
                ref += f" (11,5 kg/palack × {FACT['lpg_kg']['kwh']} kWh/kg / 1000)"
            if days != total_days:
                amount = amount * days / total_days
                ref += f' × {days}/{total_days} tárgyévi nap'
            if correction:
                ref += f' · az eredeti {correction[1]} helyébe lép'
            self.invoices[number]=(key,amount,ref)
            if correction:
                self.replaced.add(correction[1])
                self.flag('HELYESBITO_SZAMLA',ref)
            if key=='E07':
                self.flag('MERTEKEGYSEG_DARAB_KG',ref)
            unit = m[0][-2:].upper()
            if unit in ('MJ','GJ'):
                self.flag('MERTEKEGYSEG_'+unit,ref)
            if key=='E01' and period:
                meter=re.search(r'Mérő gyári száma (\S+)',text)
                start=re.search(r'Nyitó mérőállás '+NUMBER+r' kWh',text)
                end=re.search(r'Záró mérőállás '+NUMBER+r' kWh',text)
                if meter and start and end:
                    self.grid[meter[1]].append((a,b,num(start[1]),num(end[1]),name))
            return True
        fuel = list(re.finditer(r'(Gázolaj|Benzin(?: 95| 98| 100)?)\s+'+NUMBER+r' l\b',text,re.I))
        if fuel:
            for m in fuel:
                diesel=m[1].lower()=='gázolaj'
                key='E05' if diesel else 'E06'
                factor = num(FACT['gazolaj' if diesel else 'benzin']['kwh'])
                line = text[text.rfind('\n', 0, m.start())+1:m.end()]
                plate = re.search(r'\b([A-Z]{2,4}-?\d{3})\s*$',line[:-len(m[0])])
                if plate and re.match(r'^2025[.-]', line):
                    self.fuel_plates[plate[1]].add(name)
                self.add(key,num(m[2])*factor/1000,f'{location(m.start())} · {line} × {factor} kWh/l / 1000')
            excluded = re.search(r'AdBlue|autómosás|ablakmosó',text,re.I)
            if excluded:
                self.flag('NEM_UZEMANYAG_TETEL',f'{location(excluded.start())} · {excluded[0]} · kimarad az üzemanyagból')
            return True
        return False

    def excel(self,name,cells):
        sheets=defaultdict(lambda:defaultdict(dict))
        for ref,value in cells.items():
            sheet,cell=ref.rsplit('!',1)
            col,row=re.fullmatch(r'([A-Z]+)(\d+)',cell).groups()
            sheets[sheet][int(row)][col]=value
        handled=False
        for sheet,lines in sheets.items():
            header=next((i for i,row in lines.items() if row.get('A') in (
                'Törzsszám','Dátum','Hónap','Igazolás száma','Rendszám / azonosító')),None)
            if header is None:
                continue
            headers=lines[header]
            data=[dict({headers[k]:v for k,v in row.items() if k in headers}, _row=i)
                  for i,row in lines.items() if i>header and len(row)>1]
            src=f'{name} · {sheet} · {header+1}–{max(lines)}. sor'
            if 'Törzsszám' in headers.values():
                self.workforce(data,src)
            elif 'Munkaképtelenség (nap)' in headers.values():
                accidents=[r for r in data if str(r['Dátum']).startswith('2025') and num(r['Munkaképtelenség (nap)'])>=1]
                src += ' · 2025, munkaképtelenség ≥ 1 nap · figyelembe vett sorok: ' + ', '.join(str(r['_row']) for r in accidents)
                self.set('S01',len(accidents),src)
                self.set('S02',sum(r['Halálos']=='igen' for r in accidents),src+' · Halálos = igen')
            elif 'Helyben felhasznált (kWh)' in headers.values():
                months = [r for r in data if 'összes' not in r['Hónap'].lower()]
                shares = []
                for r in months:
                    used = num(r['Helyben felhasznált (kWh)'])
                    ref = f"{name} · {sheet} · {r['_row']}. sor · {r['Hónap']}"
                    self.add('E02',used/1000,f'{ref} · {used} kWh / 1000')
                    produced = num(r.get('Megtermelt energia (kWh)',0))
                    if produced > 0:
                        shares.append((100*used/produced, ref, produced, used))
                if len(shares) >= 6:
                    typical = median(item[0] for item in shares)
                    mad = median(abs(item[0]-typical) for item in shares)
                    for share, ref, produced, used in shares:
                        if abs(share-typical) > max(20, 3*mad):
                            self.flag('KIUGRO_ERTEK',f'{ref} · {used}/{produced} kWh helyi felhasználás ({share:.1f}%), a havi arányok mediánja {typical:.1f}%.')
            elif headers.get('B','').startswith('Ledolgozott órák'):
                self.set('S03',sum(int(r[headers['B']]) for r in data if 'összes' not in r['Hónap'].lower()),src+' · havi órák összege: '+' + '.join(r[headers['B']] for r in data if 'összes' not in r['Hónap'].lower()))
            elif 'Hulladékkód (HAK)' in headers.values():
                sums=[D(0)]*6
                details=[[] for _ in sums]
                for r in data:
                    if not r['Átadás dátuma'].startswith('2025'):
                        continue
                    tons=num(r['Mennyiség'])
                    if r['Mértékegység']=='kg':
                        tons/=1000
                    elif r['Mértékegység'] in ('t','tonna'):
                        self.flag('MERTEKEGYSEG_TONNA',f"{name} · {sheet} · {r['_row']}. sor · {tons} t")
                    else:
                        raise ValueError('Ismeretlen hulladékegység.')
                    code=r['Kezelési kód']
                    groups = [0, 1 if '*' in r['Hulladékkód (HAK)'] else 2]
                    if code in {f'R{i}' for i in range(2,12)}:
                        groups.append(3)
                    elif code=='R1':
                        groups.append(4)
                    elif code.startswith('D'):
                        groups.append(5)
                    for group in groups:
                        sums[group] += tons
                        details[group].append(f"{name} · {sheet} · {r['_row']}. sor · {r['Hulladékkód (HAK)']} · {code} · {r['Mennyiség']} {r['Mértékegység']} → {tons} t")
                for i,v in enumerate(sums):
                    self.set(f'H{i+1:02}',v,'\n'.join(details[i]) or src+' · nincs megfelelő átadás')
            elif headers.get('A')=='Rendszám / azonosító':
                if any('2025.12.31' in str(value) for value in lines.get(1,{}).values()):
                    self.fleet_source = src
                    self.fleet.update(r['Rendszám / azonosító'] for r in data)
                if any(re.search('elad|értékesít|kivon',str(r),re.I) for r in data):
                    self.flag('FLOTTA_VALTOZAS',src+' · jármű kivonására vagy eladására utaló bejegyzés')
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
        opening = sum(active(r,'2025-01-01') for r in rows)
        counts = ['december 31-én aktív sorok száma','év végi férfiak','év végi nők','nők / létszám × 100',
                  'határozatlan szerződés','határozott szerződés','heti 40 óra','heti 40 óránál kevesebb',
                  '2025-ös kilépés',f'100 × {left} / (({opening} + {len(end)}) / 2)']
        for i,v in enumerate(values,1):
            self.set(f'M{i:02}',v,src+' · '+counts[i-1])
        pay=all(num(r['Havi bruttó alapbér (Ft)'])>=290800*num(r['Heti munkaóra'])/40 for r in end)
        if not pay:
            self.flag('MINIMALBER_ALATT',src+' · a heti órákra arányosított küszöb alatti alapbér')
        men_pay, women_pay = avg(men,wage), avg(women,wage)
        covered = sum(r['Kollektív szerződés hatálya alá tartozik']=='igen' for r in end)
        def training(records):
            return f"{sum(hours(r) for r in records)} képzési óra / {len(records)} fő" if records else 'Üres csoport → 0'
        pay_steps = ['2025.12.31-én aktívak: havi alapbér ≥ 290 800 Ft × heti munkaóra / 40, minden sorra',
                     f'Órabér = alapbér / (heti óra × 52 / 12). 100 × ({men_pay} − {women_pay}) / {men_pay}',
                     f'100 × {covered} lefedett fő / {len(end)} fő', training(men),training(women),training(end)]
        for i,v in enumerate([pay,ratio(avg(men,wage)-avg(women,wage),avg(men,wage)),
                              ratio(sum(r['Kollektív szerződés hatálya alá tartozik']=='igen' for r in end),len(end)),
                              avg(men,hours),avg(women,hours),avg(end,hours)],1):
            self.set(f'J{i:02}',v,src+' · '+pay_steps[i-1])

    def finish(self):
        if self.fleet_source:
            for plate in sorted(self.fuel_plates.keys() - self.fleet):
                names = sorted(self.fuel_plates[plate])
                self.flag('FLOTTA_VALTOZAS', f'{self.fleet_source} · {plate} az év végi flottalistából hiányzik, {len(names)} kivonaton szerepel. A változás oka ellenőrizendő.')
                for name in names:
                    self.flag('FLOTTA_VALTOZAS', f'{name} · {plate} tankolása')

        for number,(key,value,source) in self.invoices.items():
            if number not in self.replaced:
                self.add(key,value,source)
        for number in sorted(self.replaced):
            if number in self.invoices:
                key, _, source = self.invoices[number]
                self.sources[key].append(source+' · helyesbítés miatt kihagyva (0 hozzájárulás)')
        for readings in self.grid.values():
            readings.sort()
            for prev,nxt in zip(readings,readings[1:]):
                if (nxt[0]-prev[1]).days>1 and nxt[2]>=prev[3]:
                    self.flag('HIANYZO_SZAMLA',f'{prev[4]} · {prev[1]} záró állás {prev[3]} kWh')
                    self.flag('HIANYZO_SZAMLA',f'{nxt[4]} · {nxt[0]} nyitó állás {nxt[2]} kWh, különbség {nxt[2]-prev[3]} kWh')
                    self.add('E01',(nxt[2]-prev[3])/1000, f'{prev[4]} · záró {prev[3]} kWh\n{nxt[4]} · nyitó {nxt[2]} kWh · ({nxt[2]} − {prev[3]}) / 1000')
            monthly=[r[3]-r[2] for r in readings]
            if len(monthly)>3 and max(monthly)>2*median(monthly) and all((r[1]-r[0]).days<=31 for r in readings):
                for reading,amount in zip(readings,monthly):
                    if amount > 2*median(monthly):
                        self.flag('KIUGRO_ERTEK',f'{reading[4]} · {amount} kWh, a havi medián {median(monthly)} kWh')
        return {'ceg':self.cid,'ertekek':{k:typed(k,v) for k,v in self.values.items()},
                'forrasok':{k:'\n'.join(v) for k,v in self.sources.items()},
                'anomaliak':sorted(self.evidence),'evidence':dict(self.evidence),'warnings':self.warnings,'revenue':self.revenue,
                'revenue_source':self.revenue_source,'profile':self.profile,
                'fuel_checks':self.fuel_checks,'raw':{k:str(v) for k,v in self.values.items()}}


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


def finalize(draft,answers,revenue,green, *, trace=None, confirmed=()):
    raw=draft['raw']
    values={k:(draft['ertekek'][k] if FIELDS[k]['tipus']=='logikai' else num(v)) for k,v in raw.items()}
    sources=dict(draft['forrasok'])
    defaults = review_defaults(draft)
    for k, v in defaults['fields'].items():
        values[k] = v
        sources[k] = ('Megerősített alapérték' if k in confirmed else 'Előzetes alapérték') + ' · a feltöltött adatokból hiányzott'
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
        'G01':(scope1,'E03, E05, E06, E07 × a kiadott tüzelőanyag-tényezők (PB kg)'),
        'G02':(scope2,'E01 és E04 × hálózati és távhő tényező'),'G03':(scope1+scope2,'G01 + G02'),
        'G04':((scope1+scope2)/num(revenue),f'G03 / {revenue} millió Ft árbevétel'),
        'M04':(ratio(values['M03'],values['M01']),'100 × M03 / M01'),
        'S04':(ratio(values['S01'],values['S03'])*10000,'1 000 000 × S01 / S03'),
        'H07':(ratio(values['H04'],values['H01']),'100 × H04 / H01')}
    if draft.get('revenue') is None and num(revenue) == defaults['revenue']:
        v, source = formulas['G04']
        formulas['G04'] = (v, source + ' · POC példaárbevétel')
    for key, pairs in [('G01',[(2,'foldgaz'),(4,'gazolaj'),(5,'benzin'),(6,'lpg_kg')]),
                       ('G02',[(0,'villamos_halozat'),(3,'tavho')])]:
        steps = [f"E{i+1:02}: {e[i]} MWh × {FACT[fuel]['kgco2e']} / {FACT[fuel]['kwh']} = {ghg(e[i],fuel)} tCO2e ({fuel})" for i,fuel in pairs]
        formulas[key] = (formulas[key][0], 'Részértékek összege · MKIK versenytényezők\n' + '\n'.join(steps))
    for k,(v,s) in formulas.items():
        values[k]=v
        sources[k]=s
    if trace is not None:
        trace.update({k: str(v) for k,v in values.items()})
    return {'formatum':CAT['formatum'],'ceg':draft['ceg'],'ertekek':{k:typed(k,values[k]) for k in FIELDS},
            'anomaliak':draft['anomaliak'],'forrasok':sources}
