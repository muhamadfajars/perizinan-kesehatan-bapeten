"""Integration tests for BAPETEN AI Evaluator FastAPI backend.

Uses synthetic in-memory PDFs for regression testing without
requiring proprietary hospital documents.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient


def _make_synthetic_form_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    text = (
        "FORMULIR EVALUASI PERMOHONAN FASILITAS RADIASI\n"
        "Nomor Registrasi: 9876/REG/2023\n"
        "Tanggal Registrasi: 12/05/2023\n"
        "Lingkup Kegiatan: Radiologi Diagnostik dan Intervensional\n"
        "Instansi: RS Harapan Sehat Sentosa\n"
        "Alamat Instansi: Jl. Kesehatan No. 10 Jakarta\n"
        "Nama Proyek: Pengadaan Pesawat Gigi\n"
        "Alamat Proyek: Jl. Kesehatan No. 10 Jakarta\n"
        "A. Kelengkapan Administrasi\n"
    )
    page.insert_text((50, 50), text)
    return doc.tobytes()


def _make_synthetic_support_pdf(
    title: str = "LAPORAN PERAWATAN DAN UJI KESESUAIAN",
) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    text = (
        f"{title}\n"
        "Instansi: RS Harapan Sehat Sentosa\n"
        "Alamat: Jl. Kesehatan No. 10 Jakarta\n"
        "Hasil Uji: Memenuhi Syarat dan Laik Operasi\n"
        "Catatan: Semua parameter keselamatan radiasi terpantau normal.\n"
    )
    page.insert_text((50, 50), text)
    return doc.tobytes()


class TestBapetenApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.mkdtemp(prefix="bapeten_api_test_")
        cls.old_data_dir = os.environ.get("BAPETEN_DATA_DIR")
        os.environ["BAPETEN_DATA_DIR"] = cls.temp_dir

        import sys

        backend_dir = Path(__file__).resolve().parents[1]
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))

        import app.storage as storage
        from app.main import app, TOKEN

        cls.storage = storage
        cls.storage.ROOT = Path(cls.temp_dir)
        cls.storage.init_db()

        cls.app = app
        cls.token = TOKEN
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}

    @classmethod
    def tearDownClass(cls):
        if cls.old_data_dir is not None:
            os.environ["BAPETEN_DATA_DIR"] = cls.old_data_dir
        else:
            os.environ.pop("BAPETEN_DATA_DIR", None)
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_category_correction_persists_and_invalidates_results(self):
        aid = self.client.post("/api/v1/applications", headers=self.headers).json()[
            "application_id"
        ]
        base = f"/api/v1/applications/{aid}"
        uploaded = self.client.post(
            base + "/documents",
            headers=self.headers,
            data={"category": "spesifikasi"},
            files={"file": ("scan.pdf", _make_synthetic_support_pdf(), "application/pdf")},
        )
        self.assertEqual(uploaded.status_code, 200)
        document = uploaded.json()["document"]
        url = base + "/documents/" + document["id"]
        jid = self.storage.create_job(aid)
        self.storage.update_job(jid, status="completed", result={"old_category": "spesifikasi"})
        response = self.client.patch(
            url,
            headers=self.headers,
            json={"category": "personel", "subtype": "Surat Penugasan / Keterangan Kerja"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        corrected = response.json()["document"]
        self.assertEqual(corrected["category"], "personel")
        self.assertEqual(corrected["subtype"], "Surat Penugasan / Keterangan Kerja")
        self.assertEqual(corrected["sha256"], document["sha256"])
        persisted = self.client.get(base + "/documents", headers=self.headers).json()["documents"][
            0
        ]
        self.assertEqual(persisted, corrected)
        self.assertEqual(self.client.get(base + "/results", headers=self.headers).status_code, 404)
        response = self.client.patch(url, headers=self.headers, json={"category": "perawatan"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["document"]["subtype"])

    def test_category_correction_validation_and_active_analysis(self):
        aid = self.client.post("/api/v1/applications", headers=self.headers).json()[
            "application_id"
        ]
        base = f"/api/v1/applications/{aid}"
        uploaded = self.client.post(
            base + "/documents",
            headers=self.headers,
            data={"category": "label"},
            files={"file": ("label.png", b"image", "image/png")},
        )
        self.assertEqual(uploaded.status_code, 200)
        did = uploaded.json()["document"]["id"]
        url = base + "/documents/" + did
        for payload, status in [
            ({"category": "unknown"}, 422),
            ({"category": "teknis"}, 422),
            ({"category": "tld"}, 422),
            ({"category": "kesesuaian"}, 422),
            ({"category": "perawatan"}, 200),
            ({"category": "label"}, 200),
            ({"category": "personel", "subtype": " "}, 422),
            ({"category": "formulir"}, 415),
        ]:
            self.assertEqual(
                self.client.patch(url, headers=self.headers, json=payload).status_code,
                status,
            )
        other = self.client.post("/api/v1/applications", headers=self.headers).json()[
            "application_id"
        ]
        self.assertEqual(
            self.client.patch(
                f"/api/v1/applications/{other}/documents/{did}",
                headers=self.headers,
                json={"category": "perawatan"},
            ).status_code,
            404,
        )
        jid = self.storage.create_job(aid)
        try:
            for status in ("queued", "running"):
                self.storage.update_job(jid, status=status)
                self.assertEqual(
                    self.client.patch(
                        url, headers=self.headers, json={"category": "perawatan"}
                    ).status_code,
                    409,
                )
                self.assertEqual(self.storage.document(did, aid)["category"], "label")
        finally:
            self.storage.update_job(jid, status="failed")

    def test_analysis_recovery_endpoints(self):
        aid = self.client.post("/api/v1/applications", headers=self.headers).json()[
            "application_id"
        ]
        other = self.client.post("/api/v1/applications", headers=self.headers).json()[
            "application_id"
        ]
        base = f"/api/v1/applications/{aid}"
        self.assertIsNone(
            self.client.get(base + "/jobs/latest", headers=self.headers).json()["job"]
        )
        old_id = self.storage.create_job(aid)
        self.storage.update_job(old_id, status="completed", result={"job_id": old_id})
        jid = self.storage.create_job(aid)
        for status, progress in [("queued", 0), ("running", 47), ("completed", 100)]:
            self.storage.update_job(
                jid,
                status=status,
                progress=progress,
                result={"job_id": jid, "application_id": aid, "document_fingerprint": []},
            )
            latest = self.client.get(base + "/jobs/latest", headers=self.headers)
            self.assertEqual(latest.status_code, 200)
            self.assertEqual(latest.json()["job"]["id"], jid)
            self.assertEqual(latest.json()["job"]["status"], status)
            self.assertEqual(latest.json()["job"]["progress"], progress)
            result = self.client.get(base + f"/jobs/{jid}/results", headers=self.headers)
            self.assertEqual(result.status_code, 200 if status == "completed" else 404)
            if status == "completed":
                self.assertEqual(result.json()["job_id"], jid)
        self.assertEqual(
            self.client.get(
                f"/api/v1/applications/{other}/jobs/{jid}/results", headers=self.headers
            ).status_code,
            404,
        )
        self.assertIsNone(
            self.client.get(
                f"/api/v1/applications/{other}/jobs/latest", headers=self.headers
            ).json()["job"]
        )
        self.storage.update_job(jid, result=None)
        self.assertEqual(
            self.client.get(base + f"/jobs/{jid}/results", headers=self.headers).status_code,
            404,
        )
        self.storage.update_job(
            jid, status="failed", error="Server terhenti sebelum analisis selesai"
        )
        latest = self.client.get(base + "/jobs/latest", headers=self.headers).json()["job"]
        self.assertEqual(latest["status"], "failed")
        self.assertIn("Server terhenti", latest["error"])

    def test_01_health(self):
        from app.config import APP_VERSION

        res = self.client.get("/api/v1/health")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data.get("status"), "ok")
        self.assertIn("engine", data)
        self.assertEqual(data.get("engine"), f"bapeten-kesehatan/{APP_VERSION}")

    def test_02_authentication_enforcement(self):
        old_dev = os.environ.get("BAPETEN_ALLOW_UNAUTHENTICATED_LOCAL_DEV")
        try:
            os.environ["BAPETEN_ALLOW_UNAUTHENTICATED_LOCAL_DEV"] = "0"
            if self.token:
                # Unauthorized request without token
                res = self.client.post("/api/v1/applications")
                self.assertEqual(res.status_code, 401)

                # Unauthorized request with invalid token
                res = self.client.post(
                    "/api/v1/applications",
                    headers={"Authorization": "Bearer invalid_secret_token_123"},
                )
                self.assertEqual(res.status_code, 401)
        finally:
            if old_dev is not None:
                os.environ["BAPETEN_ALLOW_UNAUTHENTICATED_LOCAL_DEV"] = old_dev
            else:
                os.environ.pop("BAPETEN_ALLOW_UNAUTHENTICATED_LOCAL_DEV", None)

    def test_03_cors_preflight_options(self):
        # OPTIONS preflight request should succeed even without auth
        res = self.client.options(
            "/api/v1/applications",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization,Content-Type",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("access-control-allow-origin", res.headers)

    def _create_app(self) -> str:
        res = self.client.post("/api/v1/applications", headers=self.headers)
        self.assertEqual(res.status_code, 200)
        aid = res.json().get("application_id")
        self.assertTrue(aid and len(aid) == 32)
        return aid

    def test_04_create_application(self):
        aid = self._create_app()
        self.assertTrue(aid)

    def test_05_documents_crud_and_preview(self):
        aid = self._create_app()

        # Upload synthetic form PDF
        form_bytes = _make_synthetic_form_pdf()
        res_form = self.client.post(
            f"/api/v1/applications/{aid}/documents",
            data={"category": "formulir"},
            files={"file": ("formulir.pdf", form_bytes, "application/pdf")},
            headers=self.headers,
        )
        self.assertEqual(res_form.status_code, 200)
        form_doc = res_form.json().get("document")
        self.assertIsNotNone(form_doc)
        self.assertEqual(form_doc["category"], "formulir")
        self.assertEqual(form_doc["filename"], "formulir.pdf")

        # Upload synthetic support PDF
        maint_bytes = _make_synthetic_support_pdf()
        res_maint = self.client.post(
            f"/api/v1/applications/{aid}/documents",
            data={"category": "perawatan"},
            files={"file": ("perawatan.pdf", maint_bytes, "application/pdf")},
            headers=self.headers,
        )
        self.assertEqual(res_maint.status_code, 200)
        maint_doc = res_maint.json().get("document")

        # List documents
        res_list = self.client.get(f"/api/v1/applications/{aid}/documents", headers=self.headers)
        self.assertEqual(res_list.status_code, 200)
        docs = res_list.json().get("documents", [])
        self.assertEqual(len(docs), 2)

        # Download raw file
        res_file = self.client.get(
            f"/api/v1/applications/{aid}/documents/{form_doc['id']}/file",
            headers=self.headers,
        )
        self.assertEqual(res_file.status_code, 200)
        self.assertTrue(res_file.content.startswith(b"%PDF-"))

        # Evidence single page preview
        res_ev = self.client.get(
            f"/api/v1/applications/{aid}/documents/{form_doc['id']}/evidence-page/1",
            headers=self.headers,
        )
        self.assertEqual(res_ev.status_code, 200)
        self.assertEqual(res_ev.headers.get("content-type"), "image/jpeg")

        # Inline preview endpoint
        res_prev = self.client.get(
            f"/api/v1/applications/{aid}/documents/{form_doc['id']}/preview",
            headers=self.headers,
        )
        self.assertEqual(res_prev.status_code, 200)

        # Delete maintenance document
        res_del = self.client.delete(
            f"/api/v1/applications/{aid}/documents/{maint_doc['id']}",
            headers=self.headers,
        )
        self.assertEqual(res_del.status_code, 200)
        self.assertTrue(res_del.json().get("deleted"))

        # Verify only 1 document remains
        res_list2 = self.client.get(f"/api/v1/applications/{aid}/documents", headers=self.headers)
        self.assertEqual(len(res_list2.json().get("documents", [])), 1)

    def test_06_analysis_validation_requires_single_form(self):
        aid = self._create_app()

        # No documents at all -> should reject with 422
        res = self.client.post(f"/api/v1/applications/{aid}/analyses", headers=self.headers)
        self.assertEqual(res.status_code, 422)
        self.assertIn("Formulir", res.json().get("detail", ""))

    def test_07_full_analysis_workflow(self):
        aid = self._create_app()

        # Upload 1 form
        form_bytes = _make_synthetic_form_pdf()
        self.client.post(
            f"/api/v1/applications/{aid}/documents",
            data={"category": "formulir"},
            files={"file": ("formulir.pdf", form_bytes, "application/pdf")},
            headers=self.headers,
        )

        # Upload 1 support doc
        maint_bytes = _make_synthetic_support_pdf()
        self.client.post(
            f"/api/v1/applications/{aid}/documents",
            data={"category": "perawatan"},
            files={"file": ("perawatan.pdf", maint_bytes, "application/pdf")},
            headers=self.headers,
        )

        # Start analysis
        res_an = self.client.post(f"/api/v1/applications/{aid}/analyses", headers=self.headers)
        self.assertEqual(res_an.status_code, 200)
        jid = res_an.json().get("job_id")
        self.assertTrue(jid)

        # Poll until complete (timeout after 20s)
        completed = False
        for _ in range(40):
            time.sleep(0.5)
            j = self.client.get(
                f"/api/v1/applications/{aid}/jobs/{jid}", headers=self.headers
            ).json()
            if j.get("status") == "completed":
                completed = True
                break
            if j.get("status") == "failed":
                self.fail(f"Job failed unexpectedly: {j.get('error')}")

        self.assertTrue(completed, "Analysis did not complete within timeout")

        # Fetch results
        res_res = self.client.get(f"/api/v1/applications/{aid}/results", headers=self.headers)
        self.assertEqual(res_res.status_code, 200)
        result_data = res_res.json()
        self.assertEqual(
            result_data["document_snapshot"],
            self.storage.document_snapshot(self.storage.documents(aid)),
        )
        self.assertIn("matching_sections", result_data)
        self.assertIn("form_reference", result_data)
        self.assertEqual(
            result_data["form_reference"].get("activityScope"),
            "Radiologi Diagnostik dan Intervensional",
        )
        self.assertEqual(result_data.get("analyzed_documents"), 1)
        self.assertEqual(result_data.get("errors"), [])
        self.assertTrue(result_data["matching_sections"])
        self.assertTrue(result_data["matching_sections"][0]["rows"])

    def test_08_recover_stale_jobs(self):
        aid = self._create_app()
        jid = self.storage.create_job(aid)
        self.storage.update_job(jid, status="running", progress=50, message="Memproses")

        # Verify job is running
        job_before = self.storage.get_job(jid, aid)
        self.assertEqual(job_before["status"], "running")

        # Trigger recovery
        self.storage.recover_stale_jobs()

        # Verify job is now marked as failed
        job_after = self.storage.get_job(jid, aid)
        self.assertEqual(job_after["status"], "failed")
        self.assertIn("server restart", job_after["error"].lower())

    def test_09_multi_category_upload_patch_validation_and_analysis(self):
        import json

        aid = self._create_app()
        form_bytes = _make_synthetic_form_pdf()
        self.client.post(
            f"/api/v1/applications/{aid}/documents",
            data={"category": "formulir"},
            files={"file": ("formulir.pdf", form_bytes, "application/pdf")},
            headers=self.headers,
        )

        # Upload 1 combined support doc with primary 'fungsi' + extra 'paparan' (plus duplicate 'fungsi')
        combined_doc = pymupdf.open()
        page = combined_doc.new_page()
        page.insert_text(
            (50, 70),
            "LAPORAN HASIL UJI PAPARAN RADIASI DAN UJI FUNGSI\n"
            "Nama Instansi: RS Harapan Sehat Sentosa\n"
            "Nama Fasilitas: RS Harapan Sehat Sentosa\n"
            "Alamat: Jl. Kesehatan No. 10 Jakarta\n"
            "Approved by: Kepala Instalasi\n",
        )
        support_bytes = combined_doc.tobytes()
        combined_doc.close()

        res_up = self.client.post(
            f"/api/v1/applications/{aid}/documents",
            data={
                "category": "fungsi",
                "extra_categories": json.dumps(
                    [{"category": "paparan"}, {"category": "fungsi"}, {"category": "perawatan"}]
                ),
            },
            files={"file": ("uji_gabungan.pdf", support_bytes, "application/pdf")},
            headers=self.headers,
        )
        self.assertEqual(res_up.status_code, 200)
        doc = res_up.json()["document"]
        self.assertEqual(doc["category"], "fungsi")
        self.assertEqual(
            doc["extra_categories"],
            [{"category": "paparan", "subtype": None}, {"category": "perawatan", "subtype": None}],
        )

        # Validation: formulir cannot be paired with extra_categories
        res_bad_patch = self.client.patch(
            f"/api/v1/applications/{aid}/documents/{doc['id']}",
            json={"category": "fungsi", "extra_categories": [{"category": "formulir"}]},
            headers=self.headers,
        )
        self.assertEqual(res_bad_patch.status_code, 422)

        res_bad_form = self.client.patch(
            f"/api/v1/applications/{aid}/documents/{doc['id']}",
            json={"category": "formulir", "extra_categories": [{"category": "paparan"}]},
            headers=self.headers,
        )
        self.assertEqual(res_bad_form.status_code, 422)

        # Valid PATCH updates primary & extra_categories to deterministic categories for fast analysis
        res_patch = self.client.patch(
            f"/api/v1/applications/{aid}/documents/{doc['id']}",
            json={"category": "spesifikasi", "extra_categories": [{"category": "perawatan"}]},
            headers=self.headers,
        )
        self.assertEqual(res_patch.status_code, 200)
        self.assertEqual(res_patch.json()["document"]["category"], "spesifikasi")
        self.assertEqual(
            res_patch.json()["document"]["extra_categories"],
            [{"category": "perawatan", "subtype": None}],
        )

        # Analyze and verify both categories produce sections sharing the uploaded document
        res_an = self.client.post(f"/api/v1/applications/{aid}/analyses", headers=self.headers)
        self.assertEqual(res_an.status_code, 200)
        jid = res_an.json()["job_id"]
        completed = False
        for _ in range(40):
            time.sleep(0.5)
            j = self.client.get(
                f"/api/v1/applications/{aid}/jobs/{jid}", headers=self.headers
            ).json()
            if j.get("status") == "completed":
                completed = True
                break
            if j.get("status") == "failed":
                self.fail(f"Job failed unexpectedly: {j.get('error')}")
        self.assertTrue(completed)

        res_data = self.client.get(
            f"/api/v1/applications/{aid}/results", headers=self.headers
        ).json()
        sections = res_data["matching_sections"]
        self.assertEqual([s["category"] for s in sections], ["spesifikasi", "perawatan"])
        self.assertNotEqual(sections[0]["id"], sections[1]["id"])
        self.assertEqual(sections[0]["document_id"], doc["id"])
        self.assertEqual(sections[1]["document_id"], doc["id"])
        self.assertEqual(res_data.get("analyzed_documents"), 2)
        self.assertEqual(res_data.get("total_documents"), 2)
        self.assertEqual(res_data.get("errors"), [])


if __name__ == "__main__":
    unittest.main()
