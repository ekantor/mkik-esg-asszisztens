# MKIK ESG vállalati feldolgozás

A főoldalon tölts fel egy teljes cégmappát, több dokumentumot vagy egyetlen cég ZIP-jét. A céget a cégadatok, a bizonylat vevője vagy az Excel-tábla címe alapján azonosítja a rendszer. Ha hiányzik a név, az ellenőrzéskor adható meg a versenycég. A három beépített minta külön is kipróbálható. A tulajdonosi válaszlapot az alkalmazás kihagyja. A felület megmutatja a forrást, az értelmezési hibákat és a hiányzó mezőket. A dokumentumokból nem kiderülő adatokat (például szabályzatok, árbevétel) magyar kérdésként mutatja meg. Export előtt válaszolj a kérdésekre vagy erősítsd meg a javasolt alapértékeket. A jóváhagyott adatokból elkészül az 54 mezős verseny-JSON, a magyar fenntarthatósági jelentés PDF-ben (összefoglaló, VSME-fejezetek táblázatban, rendellenességek a kiváltó dokumentummal, fejlesztési javaslatok, fogalomtár, emissziós tényezők, forrásmelléklet, opcionális előző évi összevetés) a 22 kérdéses beszállítói kérdőív PDF-ben, valamint a VSME alapmodul B1–B11 közzétételei Excelben (`vsme_alapmodul.xlsx`). A ZIP mindegyiket tartalmazza. A számlák PDF, kép és NAV Online Számla XML (3.0, akár a lekérdezés base64-es `invoiceData` mezőjével) formában is feltölthetők.

A **Feldolgozó modell** menü az OpenAI-végponton a Luna, Terra és Sol modelleket kínálja. Más szolgáltatónál a szerveren beállított modell jelenik meg. A választás a feltöltött dokumentumokra és a beépített mintákra is érvényes.

A PDF minden oldala, a JPG és a PNG képként, az XLSX cellatartalomként, a JSON és a NAV XML szövegként kerül a modellhez. A modell azonosítja a forrásban olvasott számokat, mértékegységeket, időszakokat és hivatkozásokat. Az alkalmazás végzi az egységátváltást, időarányosítást, a dolgozói mutatók számítását és az éves összesítést. Az idézet és az oldal, cellatartomány vagy JSON-mező az eredeti fájl mellett jelenik meg. A bizonylatszámok, mérőállások és rendszámok összevetése a modell által kiolvasott adatokon fut.

Az azonosítók alapértelmezés szerint a kiolvasott szövegben vannak kitakarva. Az „Adatok és források” fülön mind az 54 mutató levezetése megnyitható, és az eredeti fájlok is elérhetők. Az alapértékek, a kritikus mezők, az anomáliák és a végső jóváhagyás a „Mindent elfogadok” jelölőnégyzettel egyszerre megerősíthetők. A szkennelt tankolásoknál a rendszer a kiolvasott liter és bruttó egységár szorzatát összeveti a bruttó sorösszeggel, és a hiányos vagy eltérő sorokhoz megnyitható a forráskép. Az egyedi dokumentumnézet a /dokumentum címen érhető el.

A saját alkalmazáskód MIT licencű. A szerzői jog jogosultja a Magyar Kereskedelmi és Iparkamara. A szervezői adatcsomagra annak saját felhasználási feltételei vonatkoznak. [Licenc](LICENSE) · [Versenyszabályok és letöltés](https://hackx.hu/resztvevok.php)

## Indítás

Futó Docker és Docker Compose 2.24 vagy újabb verzió mellett, a projekt gyökeréből:

```sh
docker compose up --build
```

Az első build internetkapcsolattal a szervezőtől letölti és SHA-256 lenyomattal ellenőrzi a versenycsomagot. Az alkalmazás csak a futáshoz szükséges fájlokat telepíti.

A felület címe [localhost:8501](http://localhost:8501). Az OpenAI-feldolgozáshoz a helyi, Gitből kizárt `.env.local` fájlban kell lennie az `OPENAI_API_KEY` változónak.

Docker nélkül Python 3.11 vagy újabb kell, a függőségek a `requirements.txt` fájlban vannak, rendszercsomag nem szükséges. Internetkapcsolat kell a versenycsomag letöltéséhez és a külső modell használatához. Helyben futó modell esetén a dokumentumfeldolgozás a gépen vagy a helyi hálózaton történik. Az OpenAI-kulcs beállításához futtasd a projekt gyökeréből a `./openai-kulcs.command` parancsot. A beillesztés rejtett. A közvetlenül futó POC az oldal frissítésekor olvassa be a mentett kulcsot. Docker esetén mentés után futtasd a `docker compose up -d` parancsot az új környezettel.

```sh
python3 scripts/versenycsomag.py
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/flask --app poc.app run --port 8501
```

Windows PowerShellben:

```powershell
py scripts\versenycsomag.py
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\flask --app poc.app run --port 8501
```

## Modellcsere

Alapértelmezésben az alkalmazás a `gpt-6.1-terra` modellt használja. Az alkalmazás megmutatja a beállított szolgáltató címét. A POC az MKIK projekt globális OpenAI-beállításával és a verseny fiktív adataival készült.

| Változó | Beállítás |
|---|---|
| `MODEL_ID` | A modellválasztó alapértéke, más szolgáltatónál a beállított modell. Az alapérték `gpt-6.1-terra`. |
| `MODEL_BASE_URL` | A Chat Completions alap URL-je. Az alapérték `https://api.openai.com/v1`. |
| `MODEL_API_KEY` | Másik szolgáltató kulcsa, ha szükséges. |
| `MODEL_OUTPUT` | `json_schema` az alapérték. `json_object` vagy `prompt` azon végpontokhoz használható, amelyek más JSON-formátumot támogatnak. |
| `MODEL_REASONING_EFFORT` | GPT-6 modelleknél alapból `low`. Az üres érték elhagyja a paramétert. |
| `MODEL_TOKEN_PARAMETER` | OpenAI esetén `max_completion_tokens`, más végpontnál alapból `max_tokens`. |

### Helyi, nyílt modell (adat nem hagyja el a gépet)

Bármely OpenAI-kompatibilis helyi szerver használható, például Ollama, vLLM vagy LM Studio. A PDF-ekhez és képfájlokhoz képet értő modell kell (például `qwen2.5vl`, `llama3.2-vision`). A felület a helyi címet felismeri, és kiírja, hogy az adat a gépen marad. Példa `.env.local` Ollamához, ha az alkalmazás Dockerben, az Ollama a gazdagépen fut:

```sh
MODEL_BASE_URL=http://host.docker.internal:11434/v1
MODEL_ID=qwen2.5vl:7b
MODEL_OUTPUT=json_object
MODEL_REASONING_EFFORT=
```

Docker nélkül a cím `http://localhost:11434/v1`. LM Studio alapcíme `http://localhost:1234/v1`, a vLLM-é `http://localhost:8000/v1`. EU-s adatkezeléshez az `https://eu.api.openai.com/v1` végpont vagy egy EU-ban üzemeltetett szolgáltató (például Mistral: `https://api.mistral.ai/v1`, `MODEL_API_KEY` kulccsal) állítható be.

A következő kéréskor törlődnek a két óránál régebbi feldolgozott vázlatok és eredeti forrásfájljaik.

### Kérdőívsablon

A beszállítói kérdőív kérdései és a mezőkhöz rendelésük a `poc/kerdoiv_megfeleltetes.json` fájlban vannak. Másik kérdőívhez másold le, írd át, és a `KERDOIV_SABLON` környezeti változóban add meg az útvonalát.

A másik szolgáltatónak a Chat Completions kéréseket, a képfeldolgozáshoz pedig a beágyazott képüzeneteket is támogatnia kell. Natív, eltérő API esetén a `poc/model.py` adapterét kell kiegészíteni.

## Ellenőrzés

A Python-függőségek és a versenycsomag telepítése után a tesztek ellenőrzik a modellválasztást, a dokumentumok átadását, a képleteket, a jóváhagyást és az exportot. A tesztcsomag példaválaszokkal fut API-kulcs nélkül. A GitHub Actions minden pushnál lefuttatja.

```sh
.venv/bin/python -m unittest discover -s tests -v
```

A versenykiírás szerinti készültség és az éles felhasználás jogi korlátai a [megfelelési áttekintésben](MEGFELELES.md) olvashatók.
