from io import BytesIO
import json
import unittest
from zipfile import ZipFile

from poc.app import app


class StreamingUploadTest(unittest.TestCase):
    def test_multipart_documents_are_available_during_progress_stream(self):
        meta = json.dumps({"cegnev": "Precízfém Kft."}).encode()
        zipped = BytesIO()
        with ZipFile(zipped, "w") as archive:
            archive.writestr("ceg/adatok.json", meta)
        for filename, data in [("ceg/adatok.json", meta), ("ceg.zip", zipped.getvalue())]:
            with self.subTest(filename=filename):
                response = app.test_client().post("/company/import", data={
                    "docs": (BytesIO(data), filename)
                }, headers={"X-MKIK": "1", "Accept": "application/x-ndjson"})
                events = [json.loads(line) for line in response.data.splitlines()]
                self.assertEqual([e["type"] for e in events], ["progress", "finalizing", "result"])
                self.assertEqual(events[0]["filename"], "adatok.json")
                self.assertEqual(events[-1]["draft"]["company_id"], "02")
                self.assertEqual(events[-1]["draft"]["warnings"], [])


class CompanyReviewTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        meta = {"cegnev": "Precízfém Kft.", "telephelyek": [
            {"osszterulet_m2": 100, "burkolt_beepitett_terulet_m2": 0}
        ]}
        self.draft = self.client.post("/company/import", data={
            "docs": (BytesIO(json.dumps(meta).encode()), "adatok.json")
        }, headers={"X-MKIK": "1"}).get_json()

    def test_sourced_zero_and_missing_answer(self):
        self.assertEqual(self.draft["company_id"], "02")
        self.assertEqual(self.draft["values"]["T02"], 0)
        self.assertNotIn("T02", self.draft["defaults"]["fields"])
        self.assertIs(self.draft["defaults"]["fields"]["P01"], False)
        self.assertIsNone(self.draft["revenue"])

    def test_corrected_answer_flows_into_export(self):
        payload = {"token":self.draft["token"], "format":"zip", "answers":{"P01":True}}
        preview = self.client.post("/company/preview", json=payload).get_json()
        self.assertIn("P02",preview["required"])
        self.assertNotIn("P01",preview["required"])
        self.assertIn("C02",preview["required"])
        self.assertIn("revenue",preview["required"])
        self.assertEqual(self.client.post("/company/export", json=payload).status_code,400)
        payload.update(approved=True,confirmed=[k for k in preview["required"] if k!="C02"])
        self.assertEqual(self.client.post("/company/export", json=payload).status_code,400)
        payload["confirmed"] = preview["required"]
        response = self.client.post("/company/export", json=payload)
        self.assertEqual(response.status_code, 200)
        with ZipFile(BytesIO(response.data)) as archive:
            self.assertEqual(set(archive.namelist()), {"kimenet.json", "kerdoiv.pdf", "jelentes.pdf", "vsme_alapmodul.xlsx"})
            result = json.loads(archive.read("kimenet.json"))
        self.assertEqual(len(result["ertekek"]), 54)
        self.assertIs(result["ertekek"]["P01"], True)
        self.assertIn("Felhasználói", result["forrasok"]["P01"])
        self.assertIn("alapérték", result["forrasok"]["P02"])

    def test_amended_value_trace_and_original_document(self):
        payload = {"token":self.draft["token"],"answers":{"E03":"12.34567","T02":15,"C02":200},
                   "revenue":100,"green":0}
        preview = self.client.post("/company/preview",json=payload).get_json()
        self.assertEqual(preview["values"]["G04"],0.0249)
        self.assertEqual(preview["dependencies"]["G04"],["G03","revenue"])
        self.assertIn("0.202",preview["sources"]["G01"])
        self.assertIn("adatok.json",preview["sources"]["T02"])
        self.assertIn("C02",preview["required"])
        self.assertIn("revenue",preview["required"])
        self.assertNotIn("E03",preview["required"])
        source = self.client.get("/company/source/"+self.draft["token"]+"/1")
        self.assertEqual(json.loads(source.data)["cegnev"],"Precízfém Kft.")
        source.close()
        self.assertEqual(self.client.get("/company/source/"+self.draft["token"]+"/0").status_code,404)
        self.assertEqual(self.client.get("/company/source/"+self.draft["token"]+"/2").status_code,404)

    def test_anomalies_have_document_evidence_on_the_three_samples(self):
        expected = {"01":{"HELYESBITO_SZAMLA","HIANYZO_SZAMLA"},
                    "02":{"KIUGRO_ERTEK","MERTEKEGYSEG_DARAB_KG","MERTEKEGYSEG_TONNA","NEM_UZEMANYAG_TETEL"},
                    "03":{"FLOTTA_VALTOZAS","IDOSZAK_ATNYULIK","NEM_UZEMANYAG_TETEL","SZKENNELT_DOKUMENTUM"}}
        for cid, flags in expected.items():
            with self.subTest(cid=cid):
                draft = self.client.post("/company/import",data={"sample":"yes","cid":cid},
                                         headers={"X-MKIK":"1"}).get_json()
                self.assertEqual(set(draft["flags"]),flags)
                if cid=="02":
                    self.assertTrue(any("3256/7236" in w for w in draft["evidence"]["KIUGRO_ERTEK"]))
                if cid=="03":
                    self.assertTrue(any("MNT-399" in w and "flottalista" in w for w in draft["evidence"]["FLOTTA_VALTOZAS"]))

                payload = {"token":draft["token"],"answers":{},"approved":True,"format":"json"}
                payload["confirmed"] = self.client.post("/company/preview",json=payload).get_json()["required"]
                payload["confirmed_anomalies"] = draft["flags"][:-1]
                self.assertEqual(self.client.post("/company/export",json=payload).status_code,400)
                payload["confirmed_anomalies"] = draft["flags"]
                result = self.client.post("/company/export",json=payload)
                self.assertEqual(result.status_code,200)
                self.assertEqual(set(result.get_json()["anomaliak"]),flags)
