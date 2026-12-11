# MKIK ESG vállalati feldolgozás

A főoldalon tölts fel egy teljes cégmappát, több dokumentumot vagy egyetlen cég ZIP-jét. A céget a cégadatok, a bizonylat vevője vagy az Excel-tábla címe alapján azonosítja a rendszer. Ha hiányzik a név, az ellenőrzéskor adható meg a versenycég. A három beépített minta külön is kipróbálható. A tulajdonosi válaszlapot az alkalmazás kihagyja. A felület megmutatja a forrást, az értelmezési hibákat és a hiányzó mezőket. A jóváhagyott adatokból elkészül az 54 mezős verseny-JSON, a mutatószámokat tartalmazó magyar PDF és a 22 kérdéses beszállítói kérdőív PDF-ben. A ZIP mindhármat tartalmazza.

Az ismert mintaszerkezeteket helyi szabályok és az Excel olvasó dolgozzák fel. Az opcionális MI-értelmezés a beállított szolgáltatóhoz küldi az ismeretlen szerkezetű dokumentumokat. A modellből érkező vagy részlegesen beolvasott adatok forrását és a jelzett hiányokat export előtt ellenőrizni kell. Az összegekben csak a feldolgozható tételek szerepelnek. A PDF a szervezői B1–B11 versenysablont követi, a szöveges kiegészítéseket a cégvezető adhatja meg. A számítási előnézetben mind az 54 mező megnyitható. A részértékekből elérhetők a felhasznált fájlok és a versenytényezők. Az eredeti dokumentumok a helyi alkalmazás ideiglenes munkamappájában élnek. Az alapértéken hagyott hiányok, az árbevétel és a korrupciós bírság külön megerősítést igényelnek. Az anomáliák kiemelt blokkban, kódonként jelennek meg az érintett bizonylatokkal. A „Mindent elfogadok” jelölőnégyzettel az összes szükséges megerősítés és a végső jóváhagyás egy lépésben megadható. A felület minden anomáliánál elmagyarázza a számításra gyakorolt hatást és az ellenőrzendő adatot. A szkennelt tankolásoknál összeveti a liter és a bruttó egységár szorzatát a kiolvasott bruttó sorösszeggel. A kerekítési határt meghaladó és a hiányos sorok külön megnyithatók. Az egyedi dokumentumnézet a /dokumentum címen maradt elérhető.

A saját alkalmazáskód MIT licencű. A szerzői jog jogosultja a Magyar Kereskedelmi és Iparkamara. A szervezői adatcsomagra annak saját felhasználási feltételei vonatkoznak. [Licenc](LICENSE) · [Versenyszabályok és letöltés](https://hackx.hu/resztvevok.php)

## Indítás

Futó Docker és Docker Compose 2.24 vagy újabb verzió mellett, a projekt gyökeréből:

```sh
docker compose up --build
```

Az első build internetkapcsolattal a szervezőtől letölti és SHA-256 lenyomattal ellenőrzi a versenycsomagot. Az alkalmazás csak a futáshoz szükséges fájlokat telepíti.

A felület címe [localhost:8501](http://localhost:8501). Az OpenAI-feldolgozáshoz a helyi, Gitből kizárt `.env.local` fájlban kell lennie az `OPENAI_API_KEY` változónak.

Docker nélkül a Python-függőségek a `requirements.txt` fájlban vannak. Az OpenAI-kulcs beállításához futtasd a projekt gyökeréből a `./openai-kulcs.command` parancsot. A beillesztés rejtett. A közvetlenül futó POC az oldal frissítésekor olvassa be a mentett kulcsot. Docker esetén mentés után futtasd a `docker compose up -d` parancsot az új környezettel.

```sh
python3 scripts/versenycsomag.py
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/flask --app poc.app run --port 8501
```

## Modellcsere

Alapértelmezésben a POC a képet és a sémás választ támogató `gpt-6-luna` modellt használja. Az alkalmazás megmutatja a beállított szolgáltató címét. A POC az MKIK projekt globális OpenAI-beállításával és a verseny fiktív adataival készült.

| Változó | Beállítás |
|---|---|
| `MODEL_ID` | Modellazonosító. Az alapérték `gpt-6-luna`. |
| `MODEL_BASE_URL` | A Chat Completions alap URL-je. Az alapérték `https://api.openai.com/v1`. |
| `MODEL_API_KEY` | Másik szolgáltató kulcsa, ha szükséges. |
| `MODEL_OUTPUT` | `json_schema` az alapérték. `json_object` vagy `prompt` azon végpontokhoz használható, amelyek más JSON-formátumot támogatnak. |
| `MODEL_REASONING_EFFORT` | GPT-6 modelleknél alapból `low`. Az üres érték elhagyja a paramétert. |
| `MODEL_TOKEN_PARAMETER` | OpenAI esetén `max_completion_tokens`, más végpontnál alapból `max_tokens`. |

A másik szolgáltatónak a Chat Completions kéréseket, a képfeldolgozáshoz pedig a beágyazott képüzeneteket is támogatnia kell. Natív, eltérő API esetén a `poc/model.py` adapterét kell kiegészíteni.

## Ellenőrzés

A hiányzó és igazolt adatok, valamint a ZIP-export regressziós próbája a Python-függőségek és a versenycsomag telepítése után futtatható.

```sh
.venv/bin/python -m unittest discover -s tests -v
```

A versenykiírás szerinti készültség és az éles felhasználás jogi korlátai a [megfelelési áttekintésben](MEGFELELES.md) olvashatók.
