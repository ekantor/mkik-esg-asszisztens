"""Model input preparation and report arithmetic with structured source data."""
from base64 import b64encode
from decimal import Decimal
import unittest

from poc.company import Company, finalize, source_contribution
from poc.documents import Document, load_document, redact
from model_fixtures import contribution, extraction


class ModelInputTest(unittest.TestCase):
    def test_nav_xml_and_encoded_response_become_model_text(self):
        xml = (
            b'<InvoiceData xmlns="urn:nav"><invoiceNumber>TESZT-1</invoiceNumber>'
            b'<quantity>85.4</quantity><unitOfMeasureOwn>GJ</unitOfMeasureOwn></InvoiceData>'
        )
        wrapped = b'<response><invoiceData>' + b64encode(xml) + b'</invoiceData></response>'
        for data in (xml, wrapped):
            parts = load_document("szamla.xml", data).parts()
            self.assertEqual(len(parts), 1)
            self.assertIn("<invoiceNumber>TESZT-1</invoiceNumber>", parts[0]["text"])
            self.assertIn("<quantity>85.4</quantity>", parts[0]["text"])

    def test_redaction_before_model(self):
        text = redact("Vevő PapírPont Nyomda Kft.\nAdószám: 99100071-2-03\nE-mail: info@pelda.hu\nElszámolt energia 1 000 kWh")
        for identifier in ("99100071", "PapírPont", "info@pelda.hu"):
            self.assertNotIn(identifier, text)
        self.assertIn("1 000 kWh", text)


class ReportArithmeticTest(unittest.TestCase):
    def test_model_classification_supplies_unit_conversion_inputs(self):
        examples = [
            (contribution("E03", "36 000", unit="MJ"), "10"),
            (contribution("E03", "100", unit="m³", heat="36"), "1"),
            (contribution("E04", "100", unit="GJ"), "27.778"),
            (contribution("E07", "2", unit="db"), "0.2944"),
            (contribution("E01", "600", "400", unit="kWh"), "1"),
            (contribution("H01", "500", unit="kg"), "0.5"),
        ]
        for item, expected in examples:
            with self.subTest(item=item):
                self.assertEqual(source_contribution(item)[0], Decimal(expected))

    def test_correction_replaces_original_even_when_received_first(self):
        c = Company()
        document = Document({}, {})
        c.ingest_model("corrected.pdf", document, extraction(
            contribution("E03", "4000", unit="kWh"), bizonylatszam="02", helyesbiti="01"))
        c.ingest_model("original.pdf", document, extraction(
            contribution("E03", "5000", unit="kWh"), bizonylatszam="01"))
        draft = c.finish()
        self.assertEqual(draft["ertekek"]["E03"], 4)
        self.assertIn("HELYESBITO_SZAMLA", draft["anomaliak"])
        self.assertIn("KIHAGYVA", draft["forrasok"]["E03"])

    def test_lpg_liter_factor_uses_only_the_replacement_quantity(self):
        c = Company()
        document = Document({}, {})
        c.ingest_model("corrected.pdf", document, extraction(
            contribution("E07", "100", unit="l"), bizonylatszam="02", helyesbiti="01"))
        c.ingest_model("original.pdf", document, extraction(
            contribution("E07", "200", unit="l"), bizonylatszam="01"))
        draft = c.finish()
        self.assertEqual(Decimal(draft["lpg_liters"]), 100)
        fields = finalize(draft, {}, None, None)["ertekek"]
        self.assertEqual(fields["E07"], 0.69)
        self.assertEqual(fields["G01"], 0.16)

    def test_missing_month_is_filled_using_extracted_meter_readings(self):
        c = Company()
        for start, end, opening, closing in [
            ("2025-01-01", "2025-01-31", "0", "1000"),
            ("2025-03-01", "2025-03-31", "1800", "2800"),
        ]:
            c.ingest_model(start + ".pdf", Document({}, {}), extraction(
                contribution("E01", "1000", unit="kWh"), bizonylatszam=start,
                villanymero=dict(azonosito="01", idoszak_kezdete=start, idoszak_vege=end,
                                nyito_kwh=opening, zaro_kwh=closing)))
        draft = c.finish()
        self.assertEqual(draft["ertekek"]["E01"], 2.8)
        self.assertIn("HIANYZO_SZAMLA", draft["anomaliak"])
        self.assertEqual(finalize(draft, {}, None, None)["ertekek"]["E08"], 2.8)
