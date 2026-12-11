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
    return 100*a/b if b else 0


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
            self.flags.add('SZKENNELT_DOKUMENTUM')
        if model is None:
            raise ValueError('A dokumentum értelmezéséhez modell vagy felhasználói ellenőrzés szükséges.')
        result, _ = model.interpret(doc)
        kind = result['tipus']
        matched = False
        for row in result['tetelek']:
            role,unit = row['szerep'],(row['egyseg'] or '').lower()
            label = row['megnevezes'].lower()
            key = {'aram':'E01','foldgaz':'E03','tavho':'E04','viz':'V01'}.get(kind)
            if role == 'nem_uzemanyag_tetel':
                self.flags.add('NEM_UZEMANYAG_TETEL')
                continue
            if role == 'uzemanyag_tetel' and unit in ('l','liter'):
                key = 'E05' if 'gázolaj' in label or 'dízel' in label else 'E06' if 'benzin' in label else None
                if key:
                    factor = FACT['gazolaj' if key=='E05' else 'benzin']['kwh']
                    amount = num(row['mennyiseg'])*num(factor)/1000
            elif role == 'elszamolt_fogyasztas' and key:
                amount = num(row['mennyiseg'])
                if key != 'V01':
                    scale = {'kwh':D('.001'),'mwh':1,'mj':D(1)/3600,'gj':D('.27778')}.get(unit)
                    if scale is None:
                        continue
                    amount *= scale
                elif unit not in ('m³','m3'):
                    continue
            else:
                continue
            if key:
                self.add(key, amount, f"{name} · MI · {row['forrashely']} · {row['idezet']}")
                matched = True
        self.warnings.extend(f'{name} · {s}' for s in result['ellenorizendo'])
        if not matched:
            raise ValueError('A modell nem adott összegezhető tételt.')
        self.warnings.append(f'{name} · Ellenőrizd a modell által értelmezett tételek időszakát és forrását.')

    def invoice(self,name,text):
        if not text:
            return False
        invoice = re.search(r'Számla sorszáma (\S+)',text)
        number = invoice[1] if invoice else name
        correction = re.search(r'Helyesbített számla (\S+)',text)
        period = re.search(r'időszak\s+(\d{4}\.\d\d\.\d\d)\.?\s*[–-]\s*(\d{4}\.\d\d\.\d\d)',text,re.I)
        share = D(1)
        if period:
            a,b = [date.fromisoformat(x.replace('.','-')) for x in period.groups()]
            days = (min(b,date(2025,12,31))-max(a,date(2025,1,1))).days+1
            if days <= 0:
                return True
            share = D(days)/((b-a).days+1)
            if share != 1:
                self.flags.add('IDOSZAK_ATNYULIK')
        rules = [
            ('E01',r'Elszámolt fogyasztás '+NUMBER+r' kWh',D('.001')),
            ('E03',r'Helyes mennyiség [^\n]*?/ '+NUMBER+r' kWh',D('.001')),
            ('E03',r'Elszámolt (?:energia|hőmennyiség) '+NUMBER+r' kWh',D('.001')),
            ('E03',r'Elszámolt energia '+NUMBER+r' MJ',D(1)/3600),
            ('E04',r'(?:Elszámolt (?:hőenergia|energia)|Hőfogyasztás) '+NUMBER+r' GJ',D('.27778')),
            ('V01',r'Vízfogyasztás '+NUMBER+r' m³',D(1)),
            ('E07',r'Targoncagáz palack[^\n]*?\) '+NUMBER+r' db',D('11.5')*num(FACT['lpg_kg']['kwh'])/1000),
        ]
        for key,pattern,scale in rules:
            m=re.search(pattern,text,re.I)
            if not m:
                continue
            self.invoices[number]=(key,num(m[1])*scale*share,f'{name} · {m[0]}')
            if correction:
                self.replaced.add(correction[1])
                self.flags.add('HELYESBITO_SZAMLA')
            if key=='E07':
                self.flags.add('MERTEKEGYSEG_DARAB_KG')
            if m[0].endswith(' MJ') or m[0].endswith(' GJ'):
                self.flags.add('MERTEKEGYSEG_'+m[0][-2:])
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
                self.add(key,num(m[2])*num(FACT['gazolaj' if diesel else 'benzin']['kwh'])/1000,f'{name} · {m[0]}')
            if re.search(r'AdBlue|autómosás|ablakmosó',text,re.I):
                self.flags.add('NEM_UZEMANYAG_TETEL')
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
            data=[{headers[k]:v for k,v in row.items() if k in headers} for i,row in lines.items() if i>header and len(row)>1]
            src=f'{name} · {sheet} · {header+1}–{max(lines)}. sor'
            if 'Törzsszám' in headers.values():
                self.workforce(data,src)
            elif 'Munkaképtelenség (nap)' in headers.values():
                accidents=[r for r in data if str(r['Dátum']).startswith('2025') and num(r['Munkaképtelenség (nap)'])>=1]
                self.set('S01',len(accidents),src)
                self.set('S02',sum(r['Halálos']=='igen' for r in accidents),src)
            elif 'Helyben felhasznált (kWh)' in headers.values():
                self.set('E02',sum(num(r['Helyben felhasznált (kWh)']) for r in data if r.get('Hónap','').lower() not in ('összesen','éves összesen'))/1000,src+' · helyben felhasznált kWh / 1000')
            elif headers.get('B','').startswith('Ledolgozott órák'):
                self.set('S03',sum(int(r[headers['B']]) for r in data if 'összes' not in r['Hónap'].lower()),src)
            elif 'Hulladékkód (HAK)' in headers.values():
                sums=[D(0)]*6
                for r in data:
                    if not r['Átadás dátuma'].startswith('2025'):
                        continue
                    tons=num(r['Mennyiség'])
                    if r['Mértékegység']=='kg':
                        tons/=1000
                    elif r['Mértékegység'] in ('t','tonna'):
                        self.flags.add('MERTEKEGYSEG_TONNA')
                    else:
                        raise ValueError('Ismeretlen hulladékegység.')
                    code=r['Kezelési kód']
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
            elif headers.get('A')=='Rendszám / azonosító':
                if any(re.search('elad|értékesít|kivon',str(r),re.I) for r in data):
                    self.flags.add('FLOTTA_VALTOZAS')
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
        pay=all(num(r['Havi bruttó alapbér (Ft)'])>=290800*num(r['Heti munkaóra'])/40 for r in end)
        if not pay:
            self.flags.add('MINIMALBER_ALATT')
        for i,v in enumerate([pay,ratio(avg(men,wage)-avg(women,wage),avg(men,wage)),
                              ratio(sum(r['Kollektív szerződés hatálya alá tartozik']=='igen' for r in end),len(end)),
                              avg(men,hours),avg(women,hours),avg(end,hours)],1):
            self.set(f'J{i:02}',v,src+' · év végi állomány')

    def finish(self):
        for number,(key,value,source) in self.invoices.items():
            if number not in self.replaced:
                self.add(key,value,source)
        for readings in self.grid.values():
            readings.sort()
            for prev,nxt in zip(readings,readings[1:]):
                if (nxt[0]-prev[1]).days>1 and nxt[2]>=prev[3]:
                    self.flags.add('HIANYZO_SZAMLA')
                    self.add('E01',(nxt[2]-prev[3])/1000, f'{prev[4]} + {nxt[4]} · mérőállások különbsége')
            monthly=[r[3]-r[2] for r in readings]
            if len(monthly)>3 and max(monthly)>2*median(monthly) and all((r[1]-r[0]).days<=31 for r in readings):
                self.flags.add('KIUGRO_ERTEK')
        return {'ceg':self.cid,'ertekek':{k:typed(k,v) for k,v in self.values.items()},
                'forrasok':{k:'\n'.join(v) for k,v in self.sources.items()},
                'anomaliak':sorted(self.flags),'warnings':self.warnings,'revenue':self.revenue,
                'raw':{k:str(v) for k,v in self.values.items()}}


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
        sources[k] = 'Jóváhagyott POC-alapérték · a feltöltött adatokból hiányzott'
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
    for k,(v,s) in formulas.items():
        values[k]=v
        sources[k]=s
    return {'formatum':CAT['formatum'],'ceg':draft['ceg'],'ertekek':{k:typed(k,values[k]) for k in FIELDS},
            'anomaliak':draft['anomaliak'],'forrasok':sources}
