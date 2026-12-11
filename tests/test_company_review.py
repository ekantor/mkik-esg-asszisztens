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
        response = self.client.post("/company/export", json={
            "token": self.draft["token"], "format": "zip", "answers": {"P01": True}
        })
        self.assertEqual(response.status_code, 200)
        with ZipFile(BytesIO(response.data)) as archive:
            self.assertEqual(set(archive.namelist()), {"kimenet.json", "kerdoiv.pdf", "jelentes.pdf", "vsme_alapmodul.xlsx"})
            result = json.loads(archive.read("kimenet.json"))
        self.assertEqual(len(result["ertekek"]), 54)
        self.assertIs(result["ertekek"]["P01"], True)
        self.assertIn("Felhasználói", result["forrasok"]["P01"])
        self.assertIn("alapérték", result["forrasok"]["P02"])
