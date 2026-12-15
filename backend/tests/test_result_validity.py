import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import storage
from app.main import app, TOKEN


class ResultValidityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="bapeten-result-validity-")
        self.root_patch = patch.object(storage, "ROOT", Path(self.temp.name))
        self.root_patch.start()
        storage.init_db()
        self.client = TestClient(app)
        self.headers = {"Authorization": f"Bearer {TOKEN}"}
        self.aid = self.client.post("/api/v1/applications", headers=self.headers).json()[
            "application_id"
        ]
        self.base = f"/api/v1/applications/{self.aid}"
        self.doc = self.upload().json()["document"]

    def tearDown(self):
        self.client.close()
        self.root_patch.stop()
        self.temp.cleanup()

    def upload(self):
        return self.client.post(
            self.base + "/documents",
            headers=self.headers,
            data={"category": "label"},
            files={"file": ("label.png", b"synthetic-image", "image/png")},
        )

    def complete(self, legacy=False):
        jid = storage.create_job(self.aid)
        docs = storage.documents(self.aid)
        result = {
            "job_id": jid,
            "document_fingerprint": [[d["id"], d["sha256"]] for d in docs],
            "matching_sections": [{"document_id": self.doc["id"], "observed": "synthetic-serial"}],
        }
        if not legacy:
            result["document_snapshot"] = storage.document_snapshot(docs)
        storage.update_job(jid, status="completed", result=result)
        return jid, result

    def assert_results(self, jid, status):
        for path in ("/results", f"/jobs/{jid}/results"):
            response = self.client.get(self.base + path, headers=self.headers)
            self.assertEqual(response.status_code, status, response.text)
            if status == 404:
                self.assertNotIn("synthetic-serial", response.text)
                self.assertIn("analisis ulang", response.json()["detail"])

    def test_unchanged_results_remain_available_and_scoped_to_application(self):
        for legacy in (False, True):
            jid, result = self.complete(legacy=legacy)
            self.assert_results(jid, 200)
            self.assertEqual(
                self.client.get(self.base + "/results", headers=self.headers).json(), result
            )
            other = storage.create_application()
            response = self.client.get(
                f"/api/v1/applications/{other}/jobs/{jid}/results", headers=self.headers
            )
            self.assertEqual(response.status_code, 404)

    def test_delete_invalidates_every_completed_result_and_reanalysis_restores_results(self):
        old, _ = self.complete()
        latest, _ = self.complete()
        response = self.client.delete(
            self.base + "/documents/" + self.doc["id"], headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(storage.documents(self.aid), [])
        for jid in (old, latest):
            self.assertIsNone(storage.get_job(jid, self.aid)["result"])
            self.assert_results(jid, 404)
        self.doc = self.upload().json()["document"]
        new, _ = self.complete()
        self.assert_results(new, 200)
        self.assertEqual(
            self.client.get(self.base + f"/jobs/{old}/results", headers=self.headers).status_code,
            404,
        )

    def test_upload_invalidates_completed_results(self):
        jid, _ = self.complete()
        self.assertEqual(self.upload().status_code, 200)
        self.assert_results(jid, 404)
        self.assertIsNone(storage.get_job(jid, self.aid)["result"])

    def test_category_subtype_and_extra_category_changes_invalidate_results(self):
        for payload in (
            {"category": "personel", "subtype": "SIB"},
            {"category": "personel", "subtype": "Sertifikat Kompetensi PPR"},
            {"category": "label", "extra_categories": [{"category": "spesifikasi"}]},
            {"category": "label", "extra_categories": []},
        ):
            with self.subTest(payload=payload):
                jid, _ = self.complete()
                response = self.client.patch(
                    self.base + "/documents/" + self.doc["id"], headers=self.headers, json=payload
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assert_results(jid, 404)

    def test_failed_mutations_preserve_results(self):
        jid, _ = self.complete()
        response = self.client.delete(self.base + "/documents/missing", headers=self.headers)
        self.assertEqual(response.status_code, 404)
        response = self.client.patch(
            self.base + "/documents/" + self.doc["id"],
            headers=self.headers,
            json={"category": "unknown"},
        )
        self.assertEqual(response.status_code, 422)
        response = self.client.post(
            self.base + "/documents",
            headers=self.headers,
            data={"category": "formulir"},
            files={"file": ("broken.pdf", b"not-pdf", "application/pdf")},
        )
        self.assertEqual(response.status_code, 415)
        self.assert_results(jid, 200)

    def test_active_analysis_blocks_mutations(self):
        jid = storage.create_job(self.aid)
        for status in ("queued", "running"):
            storage.update_job(jid, status=status)
            self.assertEqual(self.upload().status_code, 409)
            self.assertEqual(
                self.client.delete(
                    self.base + "/documents/" + self.doc["id"], headers=self.headers
                ).status_code,
                409,
            )
            self.assertEqual(
                self.client.patch(
                    self.base + "/documents/" + self.doc["id"],
                    headers=self.headers,
                    json={"category": "spesifikasi"},
                ).status_code,
                409,
            )
        self.assertEqual(len(storage.documents(self.aid)), 1)

    def test_upload_rechecks_analysis_after_receiving_file(self):
        jid, _ = self.complete()
        with patch.object(storage, "get_job_latest_running", side_effect=[None, {"id": "new-job"}]):
            self.assertEqual(self.upload().status_code, 409)
        self.assertEqual(len(storage.documents(self.aid)), 1)
        self.assertEqual(len(list((storage.ROOT / "uploads" / self.aid).iterdir())), 1)
        self.assert_results(jid, 200)

    def test_read_rejects_stale_results_even_without_write_invalidation(self):
        original = storage.document(self.doc["id"], self.aid)
        for field, value in (
            ("sha256", "changed-content"),
            ("category", "spesifikasi"),
            ("subtype", "SIB"),
            ("extra_categories", json.dumps([{"category": "perawatan"}])),
        ):
            for endpoint in ("latest", "job"):
                with self.subTest(field=field, endpoint=endpoint):
                    jid, _ = self.complete()
                    with storage.db() as con:
                        con.execute(
                            f"UPDATE documents SET {field}=? WHERE id=?", (value, self.doc["id"])
                        )
                    path = "/results" if endpoint == "latest" else f"/jobs/{jid}/results"
                    self.assertEqual(
                        self.client.get(self.base + path, headers=self.headers).status_code, 404
                    )
                    self.assertIsNone(storage.get_job(jid, self.aid)["result"])
                    with storage.db() as con:
                        previous = original[field]
                        if field == "extra_categories":
                            previous = json.dumps(previous)
                        con.execute(
                            f"UPDATE documents SET {field}=? WHERE id=?", (previous, self.doc["id"])
                        )

    def test_legacy_deleted_document_and_late_completion_are_rejected(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                self.doc = self.upload().json()["document"]
                jid, result = self.complete(legacy=legacy)
                storage.delete_document(self.doc["id"], self.aid)
                storage.update_job(jid, status="completed", result=result)
                self.assert_results(jid, 404)

    def test_unverifiable_results_are_rejected(self):
        for result in ({"document_fingerprint": None}, {}, None, [], "invalid"):
            with self.subTest(result=result):
                jid = storage.create_job(self.aid)
                storage.update_job(jid, status="completed", result=result)
                self.assert_results(jid, 404)


if __name__ == "__main__":
    unittest.main()
