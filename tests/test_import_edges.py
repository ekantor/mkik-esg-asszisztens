from io import BytesIO
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from PIL import Image
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from poc.app import app
from poc.company import Company, PROFILE_FIELDS, source_contribution


def invoice(*lines, second_page=False):
    buffer = BytesIO()
    canvas = Canvas(buffer)
    # Add the Hungarian double acute characters missing from the default PDF encoding.
    encoding = pdfmetrics.Encoding("cp1250", "WinAnsiEncoding")
    for char, glyph in [("ő", "ohungarumlaut"), ("ű", "uhungarumlaut")]:
        encoding[char.encode("cp1250")[0]] = glyph
    pdfmetrics.registerEncoding(encoding)
    pdfmetrics.registerFont(pdfmetrics.Font("TestHelvetica", "Helvetica", "cp1250"))
    canvas.setFont("TestHelvetica", 12)
    header = ["Vevő: Precízfém Kft.", "Számla sorszáma TESZT-2025-0001",
              "Szolgáltatási hely: Minta utca 24. · Versenyhez előállított tesztadat"]
    for index, line in enumerate(header + list(lines)):
        canvas.drawString(32, 800 - 22 * index, line)
    if second_page:
        canvas.showPage()
        canvas.drawString(32, 800, "Second page")
    canvas.save()
    return buffer.getvalue()


def payroll(part_time_salary):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Bérek"
    sheet.append(["Precízfém Kft."])
    sheet.append(["Törzsszám", "Belépés dátuma", "Nem", "Munkaszerződés", "Heti munkaóra",
                  "Havi bruttó alapbér (Ft)", "Képzési órák 2025", "Kollektív szerződés hatálya alá tartozik"])
    sheet.append([1, "2024-01-01", "férfi", "határozatlan", 40, 290800, 0, "nem"])
    sheet.append([2, "2024-01-01", "nő", "határozatlan", 20, part_time_salary, 0, "nem"])
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


class ImportEdgeTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def review(self, filename, content):
        draft = self.client.post("/company/import", data={"docs": (BytesIO(content), filename)},
                                 headers={"X-MKIK": "1"}).get_json()
        self.assertEqual(draft["warnings"], [])
        payload = {"token": draft["token"], "format": "json"}
        preview = self.client.post("/company/preview", json=payload).get_json()
        payload.update(approved=True, confirmed=preview["required"], confirmed_anomalies=draft["flags"])
        export = self.client.post("/company/export", json=payload)
        self.assertEqual(export.status_code, 200, export.data)
        result = export.get_json()
        self.assertEqual(preview["values"], result["ertekek"])
        source = self.client.get("/company/source/" + draft["token"] + "/1")
        self.addCleanup(source.close)
        self.assertEqual(source.data, content)
        return preview, result

    def test_gas_mj(self):
        name = "gaz.pdf"
        preview, result = self.review(name, invoice("Elszámolt energia", "36 000 MJ"))
        self.assertEqual(result["anomaliak"], ["MERTEKEGYSEG_MJ"])
        self.assertEqual(result["ertekek"]["E03"], 10)
        self.assertEqual(result["ertekek"]["G01"], 2.02)
        self.assertIn(name + " · oldal:1", preview["sources"]["E03"])
        self.assertIn("/ 3600", preview["sources"]["E03"])
        self.assertIn("E03", preview["dependencies"]["G01"])

    def test_cross_year_heat_gj(self):
        preview, result = self.review("tavho.pdf", invoice("Elszámolási időszak 2024.12.15 – 2025.01.14",
                                                          "Elszámolt hőmennyiség", "31,000 GJ"))
        self.assertEqual(set(result["anomaliak"]), {"IDOSZAK_ATNYULIK", "MERTEKEGYSEG_GJ"})
        self.assertEqual(result["ertekek"]["E04"], 3.889)
        self.assertEqual(preview["exact"]["E04"], "3.88892000")
        self.assertIn("tavho.pdf · oldal:1", preview["sources"]["E04"])
        self.assertIn("14/31", preview["sources"]["E04"])
        self.assertIn("E04", preview["dependencies"]["G02"])
        self.assertIn("3.88892", preview["sources"]["G02"])

    def test_wage_threshold_adjusts_to_weekly_hours(self):
        for salary, passes in [(145400, True), (145399, False)]:
            with self.subTest(salary=salary):
                preview, result = self.review("berek.xlsx", payroll(salary))
                self.assertIs(result["ertekek"]["J01"], passes)
                self.assertEqual("MINIMALBER_ALATT" in result["anomaliak"], not passes)
                self.assertIn("berek.xlsx · Bérek · 3–4. sor", preview["sources"]["J01"])

    def test_llm_mode_reads_all_formats_and_uses_model_results(self):
        uploaded_json = b'{"cegnev":"Tiszaut Trans Kft.","telephelyek":[],"arbevetel":125000000}'
        scan = BytesIO()
        Image.new("RGB", (20, 20), "white").save(scan, "PNG")
        inputs = [
            ("adatok.json", uploaded_json, "JSON", "T01", "321"),
            ("berek.xlsx", payroll(145400), "Bérek!A3", "M01", "3"),
            ("gaz.pdf", invoice("Elszámolt energia", "36 000 MJ", second_page=True), "oldal:1", "E03", "4000"),
            ("scan.png", scan.getvalue(), "oldal:1", "E05", "20"),
        ]
        sent = iter(inputs)

        def respond(request, timeout):
            name, content, place, key, value = next(sent)
            payload = json.loads(request.data)
            parts = payload["messages"][-1]["content"]
            if name.endswith((".pdf", ".png")):
                pages = ["oldal:1", "oldal:2"] if name.endswith(".pdf") else ["oldal:1"]
                self.assertEqual([part["type"] for part in parts], ["text", "image_url"] * len(pages))
                self.assertEqual([part["text"].split()[-1] for part in parts[::2]], pages)
            else:
                self.assertEqual([part["type"] for part in parts], ["text"])
                self.assertIn(place, parts[0]["text"])
            if name.endswith(".json"):
                self.assertIn(content.decode(), parts[0]["text"])

            result = dict(ceg="02", ceg_forrashely=place, bizonylatszam=None, helyesbiti=None,
                          profil=dict.fromkeys(PROFILE_FIELDS),
                          arbevetel=dict(ertek=None, egyseg=None, forrashely=None, idezet=None),
                          dolgozok=[],
                          mezok=[dict(kod=key, forrasertekek=[value],
                                      egyseg={"T01":"m²","M01":"fő","E03":"kWh","E05":"l"}[key],
                                      idoszak_kezdete=None, idoszak_vege=None, hoertek_mj_m3=None,
                                      forrashely=place + ", első adat", idezet="Tesztadat")],
                          anomaliak=[], ellenorizendo=[], tankolo_rendszamok=[], ev_vegi_flotta=None,
                          villanymero=dict.fromkeys(("azonosito", "idoszak_kezdete", "idoszak_vege",
                                                    "nyito_kwh", "zaro_kwh")),
                          szkennelt_tankolasok=[])
            if name == "adatok.json":
                result["arbevetel"] = dict(ertek="125000000", egyseg="Ft", forrashely="$.arbevetel", idezet="125000000")
            if name == "scan.png":
                result["szkennelt_tankolasok"] = [dict(forrashely=place + ", tankolás", idezet="Tesztadat",
                                                       mennyiseg="20", egysegar_brutto_ft="610",
                                                       sorosszeg_brutto_ft="12200")]
            return BytesIO(json.dumps({"choices": [{"finish_reason": "stop",
                                                   "message": {"content": json.dumps(result)}}]}).encode())

        with patch.dict("os.environ", {"MODEL_BASE_URL": "http://localhost:8500",
                                       "MODEL_OUTPUT": "json_schema"}), patch("poc.model.build_opener") as opener:
            opener.return_value.open.side_effect = respond
            home = self.client.get("/").get_data(as_text=True)
            self.assertIn('name="processing_mode"', home)
            self.assertIn('value="llm">Csak LLM', home)
            response = self.client.post("/company/import", data={
                "docs": [(BytesIO(data), name) for name, data, *_ in inputs], "processing_mode": "llm",
            }, headers={"X-MKIK": "1", "Accept": "application/x-ndjson"})
            events = [json.loads(line) for line in response.data.splitlines()]
            self.assertEqual(opener.return_value.open.call_count, len(inputs))
        draft = events[-1]["draft"]
        self.assertEqual(draft["processing_mode"], "llm")
        self.assertEqual(float(draft["revenue"]), 125)
        self.assertEqual(draft["company_id"], "02")
        self.assertEqual(draft["values"], {"T01": 321, "M01": 3, "E03": 4, "E05": 0.2})
        self.assertEqual(draft["warnings"], [])
        self.assertEqual(draft["fuel_checks"][0]["status"], "match")
        source = self.client.get("/company/source/" + draft["token"] + "/4/page/1")
        self.addCleanup(source.close)
        self.assertEqual(source.status_code, 200)

        payload = {"token": draft["token"], "format": "json", "approved": True,
                   "confirmed_anomalies": draft["flags"]}
        preview = self.client.post("/company/preview", json=payload).get_json()
        payload["confirmed"] = preview["required"]
        result = self.client.post("/company/export", json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.get_json()["ertekek"]["E03"], 4)

    def test_printed_energy_is_converted_once_and_prorated_locally(self):
        item = dict(kod="E01", forrasertekek=["37 637"], egyseg="kWh",
                    idoszak_kezdete=None, idoszak_vege=None)
        self.assertEqual(source_contribution(item)[0], Decimal("37.637"))
        item.update(idoszak_kezdete="2024-12-01", idoszak_vege="2025-01-31")
        self.assertEqual(source_contribution(item)[0], Decimal("18.8185"))
        item.update(kod="E06", forrasertekek=["12,4", "10"], egyseg="l",
                    idoszak_kezdete=None, idoszak_vege=None)
        self.assertEqual(source_contribution(item)[0], Decimal("0.20384"))

    def test_missing_salary_keeps_independent_workforce_metrics(self):
        company = Company()
        company.workforce([{
            "Belépés dátuma": "2024-01-01", "Kilépés dátuma": None,
            "Nem": "nő", "Munkaszerződés": "határozott", "Heti munkaóra": "20",
            "Havi bruttó alapbér (Ft)": None, "Képzési órák 2025": "10",
            "Kollektív szerződés hatálya alá tartozik": "igen",
        }], "munkavállalók.xlsx")
        self.assertEqual(company.values["M01"], 1)
        self.assertEqual(company.values["J06"], 10)
        self.assertNotIn("J01", company.values)
        self.assertNotIn("J02", company.values)
        self.assertTrue(any("alapbér" in warning for warning in company.warnings))

    def test_llm_error_does_not_fall_back_to_local_rules(self):
        with patch.dict("os.environ", {"MODEL_BASE_URL": "http://localhost:8500"}), \
                patch("poc.model.ChatModel.complete", side_effect=ValueError("Teszt modellhiba")):
            response = self.client.post("/company/import", data={
                "docs": (BytesIO(invoice("Elszámolt energia", "36 000 MJ")), "gaz.pdf"),
                "processing_mode": "llm",
            }, headers={"X-MKIK": "1"})
        draft = response.get_json()
        self.assertEqual(draft["values"], {})
        self.assertEqual(draft["warnings"], ["gaz.pdf · Teszt modellhiba"])

    def test_scanned_fuel_arithmetic_and_page(self):
        buffer = BytesIO()
        Image.new("RGB", (20, 20), "white").save(buffer, "PNG")
        base = dict(szerep="uzemanyag_tetel", megnevezes="Gázolaj", mennyiseg="20,00",
                    egyseg="l", forrashely="oldal:1", egysegar_brutto_ft="610,00")
        rows = [dict(base, idezet="Teszt " + str(i), sorosszeg_brutto_ft=total)
                for i, total in enumerate(["12 203", "12 204", None])]
        rows.append(dict(rows[0], szerep="nem_uzemanyag_tetel", megnevezes="AdBlue"))
        with patch("poc.model.ChatModel.interpret", return_value=(
                dict(tipus="uzemanyag", tetelek=rows, ellenorizendo=[]), {})):
            draft = self.client.post("/company/import", data={"docs": (BytesIO(buffer.getvalue()), "scan.png"),
                                                              "ai": "on"}, headers={"X-MKIK": "1"}).get_json()
        checks = draft["fuel_checks"]
        self.assertEqual([c["status"] for c in checks], ["match", "mismatch", "missing"])
        self.assertIn("Eltérés 4", checks[1]["message"])
        self.assertEqual(draft["values"]["E05"], 0.6)
        self.assertEqual(set(draft["flags"]), {"NEM_UZEMANYAG_TETEL", "SZKENNELT_DOKUMENTUM"})
        path = "/company/source/" + draft["token"] + "/1/page/"
        image = self.client.get(path + "1")
        self.addCleanup(image.close)
        self.assertEqual(image.mimetype, "image/jpeg")
        self.assertEqual(Image.open(BytesIO(image.data)).size, (20, 20))
        self.assertEqual(self.client.get(path + "2").status_code, 404)
