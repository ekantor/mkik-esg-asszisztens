# MKIK hackathon · KKV ESG-jelentésasszisztens

Az eredeti versenyterv. Az alkalmazás aktuális használatát a [README](README.md) írja le.

## Mi van a repóban?

A 2026. december 11-i versenyszakaszban kiadott anyagok helyi másolatai. Az eredeti ZIP 158 fájlt tartalmaz, ebből 145 a három mintacég mappájában található. A kibontott fájlok bájtra megegyeznek az archívum tartalmával. A 04-es PapírPont Nyomda Kft. csomagja a mentéskor még zárolt volt. A menetrend szerint 21:50-kor adják ki.

| Anyag | Mire használjuk? |
|---|---|
| [Résztvevői kiírás](versenyanyag/kiiras/resztvevok.html) és [ESG-gyorstalpaló](versenyanyag/kiiras/esg.pdf) | Követelmények, pontozás, menetrend, beadás |
| [Eredeti ZIP](versenyanyag/versenyzoi.zip) és [kibontott csomag](versenyanyag/MKIK_ESG_versenyzoi_csomag/README.md) | Három fiktív vállalkozás teljes 2025-ös mintája, fejlesztési referenciák és segédanyagok |
| [Módszertan](versenyanyag/MKIK_ESG_versenyzoi_csomag/tamogato_anyagok/modszertan.md) és [tényezők](versenyanyag/MKIK_ESG_versenyzoi_csomag/tamogato_anyagok/emisszios_tenyezok_verseny_konvencio.json) | A számítások és átváltások alapja |
| [Mezőkatalógus](versenyanyag/kiiras/mezok.json), [JSON-sablon](versenyanyag/kiiras/sablon.json), [CSV-sablon](versenyanyag/kiiras/sablon.csv) | A külön közzétett fájlok tartalma egyezik a ZIP megfelelő fájljaiéval |
| [Kimeneti formátum](versenyanyag/MKIK_ESG_versenyzoi_csomag/kimeneti_formatum/FORMATUM.md) és [ellenőrző](versenyanyag/MKIK_ESG_versenyzoi_csomag/kimeneti_formatum/ellenorzo.py) | Formai ellenőrzés és mintacégenkénti pontszám |

## Mit lát a cégvezető?

A cégvezető feltölti a cégmappát vagy a dokumentumokat. Az alkalmazás megmutatja, mit dolgozott fel, mely érték bizonytalan, és mire van még szüksége. A májusi villanyszámla hiányánál például megmutatja az áprilisi záró és a júniusi nyitó mérőállást, valamint a kettőből számolt fogyasztást. A felhasználó egy kattintással megnyithatja mindkét forrást. Csak azokra a kérdésekre kell válaszolnia, amelyeket a dokumentumok nyitva hagytak.

Jóváhagyás után ugyanabból az adatkészletből készül a magyar VSME B1–B11 PDF-jelentés, a K01–K22 kérdéseket tartalmazó kitöltött beszállítói kérdőív és az 54 mezős verseny-JSON. A PDF-ben a feltételes fejezeteknél is látszik, mi alkalmazható a cégre, és milyen adat vagy tulajdonosi válasz alapján.

## Megvalósítási sorrend

| Sorrend | Feladat | Akkor kész, ha… |
|---|---|---|
| 1 | Közös adatmodell és import. Python, Streamlit és egy helyi SQLite-adatbázis. A rekord tárolja az eredeti értéket, mértékegységet, időszakot, dokumentumot, PDF-oldalt vagy Excel-cellát és a feldolgozás állapotát. A fájlazonosító kiszűri az ismételt feltöltést. | Egy számla és egy Excel-sor a webfelülettől a forrásig visszakövethető. A referenciafájlok csak a tesztben érhetők el. A tulajdonosi válaszlapot az import kihagyja. |
| 2 | MI-alapú dokumentumértelmezés eltérő elrendezésekre. A modell az oldal szövegéből és táblázataiból a bizonylat típusát, a tétel szerepét, az eredeti mennyiséget, egységet, időszakot és a helyesbítés hivatkozását adja vissza. Excelnél az openpyxl olvassa a cellákat, a modell a fejléc és mintasorok alapján javasol oszlopmegfeleltetést. Az import ellenőrzi a forrássort és az egységet, a bizonytalan megfeleltetés jóváhagyást igényel. | Az eredeti bizonylatszám, időszak és egység megmarad. A háromoldalas JPG-kivonat sorai egyszer számítanak. A bizonytalan OCR-tétel a forrásképpel együtt felülvizsgálható. |
| 3 | Determinisztikus számítás a kiadott tényezőkkel. Először a 11 energia- és 4 kibocsátási mező, majd a további 39. Tizedes aritmetika, kerekítés csak az exportnál. Minden eredményhez képlet, bemenet és az alkalmazott tényező tartozik. | A helyesbítés felváltja az eredetit. A motor kezeli az évhatárt, az MJ/GJ átváltást, a helyben felhasznált napenergiát és a nem üzemanyag tételeket. Az anomália a bizonyíték mellett kapja meg a katalógus megfelelő kódját. |
| 4 | Magyar hiánypótlás és jóváhagyás. Egy kérdést egyszer teszünk fel, a válasz minden érintett kimenetbe bekerül. A javítás a forrásadaton történik, majd újraszámoljuk a függő értékeket. A konfigurálható, helyi nyílt nyelvi modell a kérdések megfogalmazásában és a szöveges válaszok értelmezésében segít. | Az ismeretlen, a tényleges nulla és a „nem alkalmazható” elkülönül. A válasz és a javítás eredete látható. A modell kiesésekor a sablonkérdések és a számítás működnek. A felület jelzi az MI szerepét, az adatkezelés helyét és a szakértői tanácsadásra vonatkozó tájékoztatást. |
| 5 | PDF, konfigurálható kérdőív, típushelyes verseny-JSON és egyparancsos Docker Compose-indítás. A beadási csomaghoz tesztek, magyar README és nyílt licenc készülnek. | A három saját generálású mintakimenetet az eredeti ellenőrzővel egyenként összevetjük. Cél a 3 × 54 mező egyezése és az elvárt anomáliák felismerése. Az első eltéréstől a hibás forrássorig lehet lépni. |

A minták három külön próbát adnak. A pékségen a hiányzó és helyesbítő számlát, a Precízfémen a saját napenergiát, a PB-palackokat és a hulladékegységeket, a Tiszaúton a szkennelt kivonatot, az évhatárt és a flottaváltozást próbáljuk ki. A mintákon kívül kis egységtesztet kap a tényezőtáblában előírt MJ- és GJ-átváltás is. A pontosság 30 pontjából 45/84 súlyegység az energia- és kibocsátási mezőké. A zsűri további 20 pontot ad a használhatóságra, 15-öt a forráskövethetőségre, 10-et a helyi futásra és adatvédelemre, 15-öt a kódra és telepítésre, 10-et a bónuszokra. Első bónusznak a már szükséges kérdőív konfigurálhatóságát érdemes bemutatni.

## Mistral-próba a dokumentumértelmezéshez

Első jelölt a Mistral Document AI strukturált mezőkinyerése. Az előírt JSON-séma a nyomtatott érték mellett annak üzleti jelentését is kéri (például mérőállás, időszaki fogyasztás vagy számlaösszeg), valamint a szó szerinti alátámasztó sort. Az alkalmazás visszakeresi a sort az oldal szövegblokkjaiban. Külön nyelvi modellhívás értelmezheti a több dokumentumot érintő kapcsolatokat, például a helyesbítő és az eredeti számla viszonyát. Hiányzó mezőnél üres értéket, több lehetséges olvasatnál felülvizsgálatot kérünk. A kiválasztott inputból az éves mutatót a módszertani szabály számolja. [Mistral strukturált kinyerés](https://docs.mistral.ai/studio/document-processing/annotations)

A felületen látszik, melyik szolgáltatóhoz és régióba kerül adat. A külső szolgáltató használatához beállított API-kulcs kell. Elsőként egy szintetikus oldallal ellenőrizzük a regionális végpont OCR- és annotációtámogatását. A régiót igénylő beállításban egy elutasított kérés felülvizsgálatra kerül, a feldolgozás helye végig a kiválasztott marad. Helyben futó, cserélhető nyílt modellhez a helyi szövegkinyerés és OCR eredményét ugyanebbe a sémába kérjük. [Régiók és funkciókorlátok](https://docs.mistral.ai/inference/regional-inference)

A döntéshez külön mérjük a számlasorok értelmezését (mennyiség, egység, szerep és időszak), a forráshely pontosságát és a végső 54 mező egyezését. Az első három próba a helyesbítő gázszámla, a háromoldalas üzemanyag-kivonat és egy eltérő oszlopsorrendű Excel. Az utolsó teljes mintafutás idejét üres dokumentum-gyorsítótárral mérjük.

## Javasolt ütemezés december 11-re

| Helyi idő | Mérföldkő |
|---|---|
| 19:15-ig | Első végigjárható példa a pékség villanyszámláiból, forrással, számítással és JSON-exporttal. Ezzel párhuzamosan a csapat tisztázza a videó követelményeit és kiválasztja a bemutatógépet. |
| 20:15-ig | Energia és kibocsátás mindhárom mintán, helyesbítések és OCR. A többi mezőhöz az Excel-import és a tulajdonosi kérdések bekötése. |
| 21:00-ig | Mindhárom kimenet végigjárható a felületen. Referencia-összevetés mindhárom cégre. A hibákat az érintett számítási szabálynál javítjuk. |
| 21:35-ig | Tiszta Compose-indítás, majd időmérés a legösszetettebb mintán a feltöltéstől mindhárom exportig. Cél legfeljebb 5 perc a már futó alkalmazásban, a tulajdonosi válaszokkal együtt. |
| 21:50 előtt | Kész forráskódcsomag, README, licenc, működő megosztás, előkészített levél, kipróbált csapatbelépés. A demóban egy kérdés, egy anomália és egy szám teljes visszakövetése szerepel. |
| 21:50–22:00 | A 04-es csomag kiadása után import, hiánypótlás, jóváhagyás, export és helyi formátumellenőrzés. A csapat egyik tagja feltölti az érvényes JSON-t, a másik mellékeli a ténylegesen generált jelentéseket az előkészített küldeményhez. Mindkét beadásra maradjon idő. |

Az utolsó érvényes feltöltés számít. A programot, teljes forráskódot és a rejtett cég generált jelentéseit tartalmazó levélnek 22:00-ig meg kell érkeznie a katona.david@mkik.hu címre. A megosztott fájlok legalább öt napig legyenek hozzáférhetők. A beérkezési feltételt külön is kiemeli a [szervezői kiírás](https://hackx.hu/resztvevok.php#feltoltes).

## Nyitott kérdések és munkafeltevések

1. **Kell-e videó, és mit kell bemutatnia?** A beadási szakasz címe videót említ, a tételes szöveg a programot, a teljes forrást és a rejtett cég jelentéseit sorolja fel. A szervezőktől a kötelező jelleget, hosszt, formátumot és azt érdemes megkérdezni, szerepelnie kell-e benne a 04-es cégnek. Addig egy mintacégen felvehető rövid bemutatóval tervezünk.
2. **Hogyan zajlik a tulajdonosi hiánypótlás a 04-es cégnél?** A mintán a válaszlap emberi segédlet. A végső tíz percre tisztázandó, hogy kapunk-e ilyen lapot vagy helyszíni válaszadót. A felületen rögzített válaszból újraszámolunk és exportálunk. A rejtett cég exportált fájljainak kézi utólagos javítását a szabály tiltja.
3. **Melyik gépen fut az élő bemutató, és milyen helyi modell fér rá?** Ezen a Macen elérhető a Compose parancs, az ellenőrzéskor a Docker motor socketje nem volt elérhető. A konkrét gépen előre be kell tölteni a választott modellt és időre ki kell próbálni az OCR-t. A helyi és a regionális modell ugyanazt a mezősémát használja. A kiválasztás feltétele a mintákon mért pontosság és feldolgozási idő.
4. **Ki felel a két beadásért és hová kerülnek a fájlok?** Szükség van egy csapatfelületi feltöltőre, egy e-mail-küldőre és egy legalább öt napig elérhető megosztási helyre. A helyi Git-repóhoz az ellenőrzéskor nem volt távoli tár beállítva. Javasolt alapértelmezés a MIT licenc a kiírásban szereplő MKIK-jogosulttal.
