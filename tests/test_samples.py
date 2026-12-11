"""Végponttól végpontig: a beépített mintacégek a szervezői referencia szerinti értékeket adják.

A várt értékek a versenycsomag fejlesztési referenciájából származnak (01 és 02 mintacég).
A tulajdonosi válaszokat a felhasználó adná meg a felületen; itt a referenciából töltjük ki őket.
"""
import json
import unittest
from io import BytesIO
from zipfile import ZipFile

from poc.app import app
from poc.company import FIELDS, OWNER

EXPECTED = json.loads(r'''{"01": {"ertekek": {"E01": 78.512, "E02": 0.0, "E03": 402.44, "E04": 0.0, "E05": 96.0685, "E06": 10.353069999999999, "E07": 0.0, "E08": 587.37357, "E09": 0.0, "E10": 587.37357, "E11": 0.0, "G01": 109.475188, "G02": 18.057760000000002, "G03": 127.532948, "G04": 0.4082360691421255, "T01": 1850, "T02": 1420, "T03": false, "V01": 733, "H01": 19.432, "H02": 0.0, "H03": 19.432, "H04": 13.254, "H05": 0.0, "H06": 6.178, "H07": 68.20708110333472, "M01": 18, "M02": 12, "M03": 6, "M04": 33.33333333333333, "M05": 14, "M06": 4, "M07": 17, "M08": 1, "M09": 3, "M10": 16.216216216216218, "S01": 1, "S02": 0, "S03": 34227, "S04": 29.21670026587197, "J01": true, "J02": 11.004482136547063, "J03": 0.0, "J04": 15.666666666666666, "J05": 13.333333333333334, "J06": 14.88888888888889, "C01": 0, "C02": 0, "P01": false, "P02": false, "P03": true, "P04": false, "P05": false, "P06": false}, "anomaliak": ["HELYESBITO_SZAMLA", "HIANYZO_SZAMLA"]}, "02": {"ertekek": {"E01": 432.149, "E02": 47.644, "E03": 222.71, "E04": 0.0, "E05": 29.293, "E06": 21.929634999999998, "E07": 12.217600000000001, "E08": 765.943235, "E09": 47.644, "E10": 718.299235, "E11": 6.220304302315563, "G01": 61.15234150000001, "G02": 99.39427, "G03": 160.5466115, "G04": 0.20454403299783414, "T01": 6200, "T02": 4300, "T03": false, "V01": 1401, "H01": 65.324, "H02": 5.357, "H03": 59.967, "H04": 54.689, "H05": 0.772, "H06": 9.863, "H07": 83.71961300593962, "M01": 42, "M02": 33, "M03": 9, "M04": 21.428571428571427, "M05": 35, "M06": 7, "M07": 42, "M08": 0, "M09": 4, "M10": 9.63855421686747, "S01": 2, "S02": 0, "S03": 77831, "S04": 25.696701828320336, "J01": true, "J02": 20.06050676583535, "J03": 92.85714285714286, "J04": 14.909090909090908, "J05": 17.77777777777778, "J06": 15.523809523809524, "C01": 0, "C02": 0, "P01": true, "P02": false, "P03": true, "P04": true, "P05": false, "P06": true}, "anomaliak": ["KIUGRO_ERTEK", "MERTEKEGYSEG_DARAB_KG", "MERTEKEGYSEG_TONNA", "NEM_UZEMANYAG_TETEL"]}}''')


def matches(key, got, expected):
    field = FIELDS[key]
    if field['tipus'] != 'szam':
        return got == expected
    return abs(got - expected) <= 0.5 * 10 ** -field['tizedes'] + 1e-12


class SampleCompanyTest(unittest.TestCase):
    def test_samples_match_reference(self):
        client = app.test_client()
        for cid, ref in EXPECTED.items():
            with self.subTest(cid=cid):
                draft = client.post('/company/import', data={'sample': 'yes', 'cid': cid},
                                    headers={'X-MKIK': '1'}).get_json()
                answers = {k: ref['ertekek'][k] for k in draft['defaults']['fields']}
                # Csak tulajdonosi kérdés vagy a cégnél nem létező energiafajta (0) maradhat nyitva.
                self.assertTrue(all(k in OWNER or ref['ertekek'][k] == 0 for k in answers), answers)
                review = {'token': draft['token'], 'format': 'zip', 'answers': answers,
                          'revenue': draft['revenue'], 'green': 0}
                preview = client.post('/company/preview', json=review)
                self.assertEqual(preview.status_code, 200, preview.data)
                review.update(confirmed=preview.get_json()['required'],
                              confirmed_anomalies=draft['flags'], approved=True)
                response = client.post('/company/export', json=review)
                self.assertEqual(response.status_code, 200, response.data)
                with ZipFile(BytesIO(response.data)) as archive:
                    result = json.loads(archive.read('kimenet.json'))
                    self.assertGreater(len(archive.read('jelentes.pdf')), 10000)
                wrong = {k: (result['ertekek'][k], v) for k, v in ref['ertekek'].items()
                         if not matches(k, result['ertekek'][k], v)}
                self.assertEqual(wrong, {})
                self.assertEqual(sorted(result['anomaliak']), sorted(ref['anomaliak']))
                for value in result['ertekek'].values():
                    self.assertNotIsInstance(value, str)


if __name__ == '__main__':
    unittest.main()
