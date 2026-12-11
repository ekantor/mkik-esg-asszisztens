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
from poc.company import Company, source_contribution
from model_fixtures import contribution, extraction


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
            self.assertEqual(payload["model"], "gpt-6-luna")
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

            result = extraction(contribution(
                key, value, unit={"T01":"m²","M01":"fő","E03":"kWh","E05":"l"}[key],
                place=place + ", első adat", quote="Tesztadat"),
                ceg_forrashely=place)
            if name == "adatok.json":
                result["arbevetel"] = dict(ertek="125000000", egyseg="Ft", forrashely="$.arbevetel", idezet="125000000")
            if name == "scan.png":
                result["szkennelt_tankolasok"] = [dict(forrashely=place + ", tankolás", idezet="Tesztadat",
                                                       mennyiseg="20", egysegar_brutto_ft="610",
                                                       sorosszeg_brutto_ft="12200")]
            return BytesIO(json.dumps({"choices": [{"finish_reason": "stop",
                                                   "message": {"content": json.dumps(result)}}]}).encode())

        with patch.dict("os.environ", {"MODEL_BASE_URL": "https://api.openai.com/v1", "OPENAI_API_KEY": "test-key",
                                       "MODEL_OUTPUT": "json_schema"}), patch("poc.model.build_opener") as opener:
            opener.return_value.open.side_effect = respond
            home = self.client.get("/").get_data(as_text=True)
            self.assertIn('name="model"', home)
            for model in ('gpt-6-luna', 'gpt-6.1-terra', 'gpt-6.2-sol'):
                self.assertIn(f'value="{model}"', home)
            response = self.client.post("/company/import", data={
                "docs": [(BytesIO(data), name) for name, data, *_ in inputs], "model": "gpt-6-luna",
            }, headers={"X-MKIK": "1", "Accept": "application/x-ndjson"})
            events = [json.loads(line) for line in response.data.splitlines()]
            self.assertEqual(opener.return_value.open.call_count, len(inputs))
        draft = events[-1]["draft"]
        self.assertEqual(draft["model"], "gpt-6-luna")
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
            }, headers={"X-MKIK": "1"})
        draft = response.get_json()
        self.assertEqual(draft["values"], {})
        self.assertEqual(draft["warnings"], ["gaz.pdf · Teszt modellhiba"])

    @patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}, clear=True)
    def test_terra_is_selected_on_both_upload_forms_by_default(self):
        for path in ("/", "/dokumentum"):
            with self.subTest(path=path):
                home = self.client.get(path).get_data(as_text=True)
                self.assertIn('value="gpt-6.1-terra" selected', home)

    @patch.dict("os.environ", {"MODEL_BASE_URL": "http://localhost:8500", "MODEL_ID": "local-vision"})
    def test_unknown_model_is_rejected_before_provider_call(self):
        with patch("poc.model.ChatModel.complete") as complete:
            response = self.client.post("/company/import", data={"model": "gpt-6.2-sol"},
                                        headers={"X-MKIK": "1"})
        self.assertEqual(response.status_code, 400)
        complete.assert_not_called()
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn('value="local-vision" selected', home)
        self.assertNotIn('value="gpt-6.2-sol"', home)

    @patch.dict("os.environ", {"MODEL_BASE_URL": "https://api.openai.com/v1", "OPENAI_API_KEY": "test"})
    def test_single_document_uses_selected_model_and_page_images(self):
        def interpret(model, document):
            self.assertEqual(model.model, "gpt-6.2-sol")
            self.assertEqual(document.sources, {})
            self.assertEqual(list(document.images), ["oldal:1"])
            return {"tetelek": [], "ellenorizendo": []}, {}

        with patch("poc.model.ChatModel.interpret", autospec=True, side_effect=interpret):
            response = self.client.post("/interpret", data={
                "model": "gpt-6.2-sol",
                "document": (BytesIO(invoice("Elszámolt energia 36 000 MJ")), "gaz.pdf"),
            }, headers={"X-MKIK-Interpret": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["model"], "gpt-6.2-sol")

    @patch.dict("os.environ", {"MODEL_BASE_URL": "http://localhost:8500"})
    def test_scanned_fuel_arithmetic_and_page(self):
        buffer = BytesIO()
        Image.new("RGB", (20, 20), "white").save(buffer, "PNG")
        base = dict(mennyiseg="20,00", forrashely="oldal:1", egysegar_brutto_ft="610,00")
        rows = [dict(base, idezet="Teszt " + str(i), sorosszeg_brutto_ft=total)
                for i, total in enumerate(["12 203", "12 204", None])]
        result = extraction(contribution("E05", "20", "20", "20", unit="l"),
                            szkennelt_tankolasok=rows,
                            anomaliak=[dict(kod="NEM_UZEMANYAG_TETEL", forrashely="oldal:1", idezet="AdBlue")])
        with patch("poc.model.ChatModel.complete", return_value=(result, {})):
            draft = self.client.post("/company/import", data={
                "docs": (BytesIO(buffer.getvalue()), "scan.png")
            }, headers={"X-MKIK": "1"}).get_json()
        self.assertEqual([c["status"] for c in draft["fuel_checks"]], ["match", "mismatch", "missing"])
        self.assertIn("Eltérés 4", draft["fuel_checks"][1]["message"])
        self.assertEqual(draft["values"]["E05"], 0.6)
        self.assertEqual(set(draft["flags"]), {"NEM_UZEMANYAG_TETEL", "SZKENNELT_DOKUMENTUM"})
        path = "/company/source/" + draft["token"] + "/1/page/"
        image = self.client.get(path + "1")
        self.addCleanup(image.close)
        self.assertEqual(image.mimetype, "image/jpeg")
        self.assertEqual(Image.open(BytesIO(image.data)).size, (20, 20))
        self.assertEqual(self.client.get(path + "2").status_code, 404)
