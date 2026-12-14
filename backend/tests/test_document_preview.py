import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import storage
from app.api import applications, documents
from app.api.dependencies import authorize
from app.services import document_preview


class DocumentPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bapeten-preview-test-")
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        root_patch = patch.object(storage, "ROOT", root)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        storage.init_db()
        app = FastAPI()
        app.include_router(applications.router)
        app.include_router(documents.router)
        app.dependency_overrides[authorize] = lambda: None
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.aid = self.client.post("/api/v1/applications").json()["application_id"]
        self.base = f"/api/v1/applications/{self.aid}/documents"
        self.generated = []
        make_temp = tempfile.NamedTemporaryFile

        def temporary_preview(*args, **kwargs):
            handle = make_temp(*args, dir=root, **kwargs)
            self.generated.append(Path(handle.name))
            return handle

        temp_patch = patch.object(document_preview.tempfile, "NamedTemporaryFile", temporary_preview)
        temp_patch.start()
        self.addCleanup(temp_patch.stop)

    def upload(self, payload, extension):
        response = self.client.post(
            self.base, data={"category": "label"},
            files={"file": ("source" + extension, payload, "application/octet-stream")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["document"]

    def assert_original_and_cleanup(self, document, payload):
        stored = storage.document(document["id"], self.aid)
        self.assertEqual(storage.file_path(stored).read_bytes(), payload)
        self.assertEqual(stored["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertTrue(self.generated)
        self.assertTrue(all(not path.exists() for path in self.generated))

    def test_single_frame_formats_render_as_png_without_changing_original(self):
        for ext, fmt in [(".bmp", "BMP"), (".tif", "TIFF"), (".tiff", "TIFF")]:
            for mode in ["RGB", "L"]:
                with self.subTest(extension=ext, mode=mode):
                    buffer = io.BytesIO()
                    Image.new(mode, (17, 23), 73).save(buffer, format=fmt)
                    payload = buffer.getvalue()
                    document = self.upload(payload, ext)
                    response = self.client.get(f"{self.base}/{document['id']}/preview")
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.headers["content-type"], "image/png")
                    self.assertEqual(response.headers["cache-control"], "private, no-store")
                    self.assertEqual(response.headers["x-content-type-options"], "nosniff")
                    with Image.open(io.BytesIO(response.content)) as preview:
                        self.assertEqual(preview.size, (17, 23))
                        self.assertEqual(preview.convert(mode).getpixel((8, 10)), 73 if mode == "L" else (73, 0, 0))
                    self.assert_original_and_cleanup(document, payload)

    def test_multipage_tiff_preserves_every_page_in_order(self):
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (128, 128, 128)]
        for count in [2, 4]:
            with self.subTest(pages=count):
                frames = [Image.new("RGB", (19 + n, 27 + n), color) for n, color in enumerate(colors[:count])]
                buffer = io.BytesIO()
                frames[0].save(buffer, format="TIFF", save_all=True, append_images=frames[1:])
                payload = buffer.getvalue()
                document = self.upload(payload, ".tiff")
                response = self.client.get(f"{self.base}/{document['id']}/preview")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["content-type"], "application/pdf")
                with fitz.open(stream=response.content, filetype="pdf") as pdf:
                    self.assertEqual(len(pdf), count)
                    for index, page in enumerate(pdf):
                        pix = page.get_pixmap()
                        self.assertEqual(pix.pixel(pix.width // 2, pix.height // 2), colors[index])
                self.assert_original_and_cleanup(document, payload)

    def test_corrupt_images_and_conversion_failures_have_clear_errors_and_no_temp_leak(self):
        document = self.upload(b"not-an-image", ".bmp")
        response = self.client.get(f"{self.base}/{document['id']}/preview")
        self.assertEqual(response.status_code, 422)
        buffer = io.BytesIO()
        Image.new("RGB", (2, 3)).save(buffer, format="BMP")
        payload = buffer.getvalue()
        document = self.upload(payload, ".bmp")
        with patch.object(Image.Image, "save", side_effect=OSError("conversion failed")):
            response = self.client.get(f"{self.base}/{document['id']}/preview")
        self.assertEqual(response.status_code, 422)
        self.assert_original_and_cleanup(document, payload)

    def test_converted_preview_still_checks_document_ownership(self):
        buffer = io.BytesIO()
        Image.new("RGB", (2, 3)).save(buffer, format="BMP")
        document = self.upload(buffer.getvalue(), ".bmp")
        other = self.client.post("/api/v1/applications").json()["application_id"]
        response = self.client.get(f"/api/v1/applications/{other}/documents/{document['id']}/preview")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(self.generated)


if __name__ == "__main__":
    unittest.main()
