"""Szintetikus számlaváltozatok: a rejtett cég eltérő formátumaira készít fel."""
import unittest

from poc.company import Company, finalize, invoice_kind

HEAD = "Számla sorszáma X-{n}\nVevő PapírPont Nyomda Kft.\nElszámolási időszak 2025.{m:02d}.01. – 2025.{m:02d}.28.\n"


def run(*texts):
    company = Company('04')
    for i, text in enumerate(texts, 1):
        assert company.invoice(f'doc{i}.pdf', text), text
    company.finish()
    return company


class InvoiceParsingTest(unittest.TestCase):
    def assertMWh(self, company, key, expected):
        self.assertAlmostEqual(float(company.values[key]), expected, places=6)

    def test_gas_in_mj(self):
        c = run("Földgázszámla\n" + HEAD.format(n=1, m=2) + "Elszámolt energia 151 012 MJ\n")
        self.assertMWh(c, 'E03', 151012 / 3600)
        self.assertIn('MERTEKEGYSEG_MJ', c.flags)

    def test_gas_kwh_preferred_over_mj(self):
        c = run("Földgázszámla\n" + HEAD.format(n=1, m=2) + "Elszámolt energia 41 948 kWh (= 151 012 MJ)\n")
        self.assertMWh(c, 'E03', 41.948)
        self.assertNotIn('MERTEKEGYSEG_MJ', c.flags)

    def test_gas_from_volume_and_calorific_value(self):
        c = run("Földgázszámla\n" + HEAD.format(n=1, m=2) +
                "Elfogyasztott gázmennyiség 4 395 m³\nElszámolási hőérték 34,36 MJ/m³\n")
        self.assertMWh(c, 'E03', 4395 * 34.36 / 3.6 / 1000)

    def test_district_heating_in_gj(self):
        c = run("Távhőszolgáltatási számla\n" + HEAD.format(n=1, m=2) + "Elszámolt hőmennyiség 85,4 GJ\n")
        self.assertMWh(c, 'E04', 85.4 * 0.27778)
        self.assertIn('MERTEKEGYSEG_GJ', c.flags)
        self.assertNotIn('E03', c.values)

    def test_district_heating_in_kwh_is_not_gas(self):
        c = run("Debreceni Hőszolgáltató Zrt.\nTávhőszámla\n" + HEAD.format(n=1, m=2) + "Elszámolt hőmennyiség 12 500 kWh\n")
        self.assertMWh(c, 'E04', 12.5)
        self.assertNotIn('E03', c.values)

    def test_district_heating_fee_line_only(self):
        c = run("Távhő számla\n" + HEAD.format(n=1, m=2) + "Hődíj 32,1 GJ 6 100 Ft/GJ 195 810\n")
        self.assertMWh(c, 'E04', 32.1 * 0.27778)

    def test_correction_replaces_original(self):
        original = "Villamosenergia-számla\n" + HEAD.format(n=1, m=3) + "Elszámolt fogyasztás 9 000 kWh\n"
        fix = ("Helyesbítő számla (villamos energia)\nSzámla sorszáma X-9\nHelyesbített számla X-1\n"
               "Elszámolási időszak 2025.03.01. – 2025.03.28.\nEredetileg elszámolt 9 000 kWh\nHelyes mennyiség 7 500 kWh\n")
        c = run(original, fix)
        self.assertMWh(c, 'E01', 7.5)
        self.assertIn('HELYESBITO_SZAMLA', c.flags)

    def test_period_overlapping_year_end(self):
        c = run("Villamosenergia-számla\nSzámla sorszáma X-1\nElszámolási időszak 2025.12.01. – 2026.01.31.\n"
                "Elszámolt fogyasztás 6 200 kWh\n")
        self.assertMWh(c, 'E01', 6.2 * 31 / 62)
        self.assertIn('IDOSZAK_ATNYULIK', c.flags)

    def test_fuel_synonyms_and_non_fuel(self):
        c = run("Üzemanyagkártya havi tranzakciós kivonat – 2025. március\n"
                "2025.03.01. Pécs NNN-101 Dízel 40,00 l 600 24 000\n"
                "2025.03.02. Pécs NNN-102 Gázolaj Prémium 10,00 l 650 6 500\n"
                "2025.03.03. Pécs NNN-103 Benzin 95 20,00 l 590 11 800\n"
                "2025.03.04. Pécs NNN-104 LPG autógáz 30,00 l 330 9 900\n"
                "2025.03.05. Pécs NNN-101 AdBlue 5,00 l 400 2 000\n")
        self.assertMWh(c, 'E05', 50 * 10 / 1000)
        self.assertMWh(c, 'E06', 20 * 9.1 / 1000)
        self.assertMWh(c, 'E07', 30 * 6.9 / 1000)
        self.assertIn('NEM_UZEMANYAG_TETEL', c.flags)

    def test_lpg_liters_use_the_liter_emission_factor(self):
        company = Company('04')
        self.assertTrue(company.invoice('fuel.pdf', "Üzemanyagkártya\nLPG autógáz 100 l"))
        self.assertTrue(company.invoice('pb.pdf', "PB-gáz palackcsere\nPalack 11,5 kg 10 db"))
        draft = company.finish()
        trace = {}
        result = finalize(draft, {}, 1, 0, trace=trace)
        self.assertAlmostEqual(float(trace['G01']), (100 * 1.61 + 115 * 2.94) / 1000, places=8)
        self.assertIn('lpg_l', result['forrasok']['G01'])

    def test_pb_bottles(self):
        c = run("PB-Minta Palackforgalmazó Bt.\nSzámla – PB-gáz palackcsere\n" + HEAD.format(n=1, m=2) +
                "Targoncagáz palack 11,5 kg (töltetcsere) 23 db 9 850,00 Ft/db 226 550\n")
        self.assertMWh(c, 'E07', 23 * 11.5 * 12.8 / 1000)
        self.assertIn('MERTEKEGYSEG_DARAB_KG', c.flags)

    def test_missing_gas_invoice_filled_from_meter(self):
        def gas(n, m, start, end):
            return ("Földgázszámla\n" + HEAD.format(n=n, m=m) + f"Nyitó mérőállás {start} m³\nZáró mérőállás {end} m³\n"
                    "Elszámolási hőérték 36 MJ/m³\nElszámolt energia 10 000 kWh\n")
        c = run(gas(1, 1, 1000, 2000), gas(3, 3, 2100, 3100))
        self.assertMWh(c, 'E03', 20 + 100 * 36 / 3.6 / 1000)
        self.assertIn('HIANYZO_SZAMLA', c.flags)

    def test_nav_online_invoice_xml(self):
        xml = '''<?xml version="1.0" encoding="UTF-8"?>
<InvoiceData xmlns="http://schemas.nav.gov.hu/OSA/3.0/data" xmlns:base="http://schemas.nav.gov.hu/OSA/3.0/base">
 <invoiceNumber>TAV-2025-0001</invoiceNumber>
 <invoiceMain><invoice><invoiceHead>
  <supplierInfo><supplierName>Városi Távhőszolgáltató Zrt.</supplierName></supplierInfo>
  <customerInfo><customerName>Precízfém Kft.</customerName></customerInfo>
  <invoiceDetail><invoiceDeliveryPeriodStart>2025-01-01</invoiceDeliveryPeriodStart>
   <invoiceDeliveryPeriodEnd>2025-01-31</invoiceDeliveryPeriodEnd></invoiceDetail>
 </invoiceHead><invoiceLines><line><lineDescription>Hődíj</lineDescription><quantity>85.4</quantity>
  <unitOfMeasure>OWN</unitOfMeasure><unitOfMeasureOwn>GJ</unitOfMeasureOwn></line></invoiceLines>
 </invoice></invoiceMain></InvoiceData>'''.encode()
        company = Company()
        company.ingest('tavho.xml', xml)
        company.finish()
        self.assertEqual(company.cid, '02')
        self.assertMWh(company, 'E04', 85.4 * 0.27778)
        self.assertIn('MERTEKEGYSEG_GJ', company.flags)

    def test_redaction_before_model(self):
        from poc.documents import redact
        text = redact("Vevő PapírPont Nyomda Kft.\nAdószám: 99100071-2-03\nE-mail: info@pelda.hu\nElszámolt energia 1 000 kWh")
        self.assertNotIn('99100071', text)
        self.assertNotIn('PapírPont', text)
        self.assertNotIn('info@pelda.hu', text)
        self.assertIn('1 000 kWh', text)

    def test_day_and_night_tariffs_are_summed(self):
        c = run("Villamosenergia-számla\n" + HEAD.format(n=1, m=2) +
                "Nappali (csúcs) fogyasztás 4 000 kWh\nÉjszakai (völgy) fogyasztás 2 000 kWh\nÁtlagos napi fogyasztás 214 kWh/nap\n")
        self.assertMWh(c, 'E01', 6)

    def test_heating_and_hot_water_are_summed(self):
        c = run("Távhőszámla\n" + HEAD.format(n=1, m=2) + "Fűtési hőfogyasztás 70 GJ\nHMV hőfogyasztás 15,432 GJ\n")
        self.assertMWh(c, 'E04', 85.432 * 0.27778)

    def test_gross_calorific_value_wording(self):
        c = run("Földgázszámla\n" + HEAD.format(n=1, m=2) + "Felhasznált gáz 843 m³\nElszámolási égéshő 34,12 MJ/m³\n")
        self.assertMWh(c, 'E03', 843 * 34.12 / 3.6 / 1000)

    def test_period_with_em_dash_and_spaces(self):
        c = run("Villamosenergia-számla\nSzámla sorszáma X-1\nElszámolási időszak 2025. 12. 01. — 2026. 01. 31.\n"
                "Elszámolt fogyasztás 6 200 kWh\n")
        self.assertMWh(c, 'E01', 6.2 * 31 / 62)

    def test_difference_only_correction_is_added(self):
        original = "Villamosenergia-számla\n" + HEAD.format(n=3, m=3) + "Elszámolt fogyasztás 6 191 kWh\n"
        fix = ("Villamosenergia-számla\nHelyesbítő számla\nSzámla sorszáma X-3H\nHelyesbített számla X-3\n"
               "Elszámolási időszak 2025.03.01. – 2025.03.28.\nElszámolt fogyasztás változása −1 000 kWh\n")
        self.assertMWh(run(original, fix), 'E01', 5.191)

    def test_invoice_kind(self):
        self.assertEqual(invoice_kind("PB-Minta Palackforgalmazó Bt.\nGáz"), 'pb')
        self.assertEqual(invoice_kind("Kárpát Minta Gázszolgáltató Zrt.\nFöldgázszámla"), 'gaz')
        self.assertEqual(invoice_kind("Alföldi Minta Vízközmű Kft."), 'viz')


if __name__ == '__main__':
    unittest.main()
