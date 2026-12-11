from io import BytesIO
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from PIL import Image
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from poc.app import app


def invoice(*lines):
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
