import unittest
from unittest.mock import patch

import numpy as np

from src.extraction import label_document_ocr as pipeline
from src.extraction.label_document_ocr import _original_exact_hit, _original_match_count
from src.matching.guided_label_matcher import (
    equipment_to_expected,
    guided_match_label_document,
)


class TestV11(unittest.TestCase):
    def setUp(self):
        self.fujifilm = {
            "merk_unit": "Fujifilm",
            "tipe_unit": "DR-XD 1000 (FDR Nano)",
            "nomor_seri_unit": "56153901",
            "merk_tabung": "Canon",
            "tipe_tabung": "D125-SB",
            "nomor_seri_tabung": "B124125",
        }
        self.alerio = {
            "merk_unit": "Alerio",
            "tipe_unit": "Smart 4000",
            "nomor_seri_unit": "S04KC0425475",
            "merk_tabung": "Kailong",
            "tipe_tabung": "KL10-0.6 / 1.8-125",
            "nomor_seri_tabung": "NI04912",
        }

    def test_reject_foreign_original(self):
        p = [
            {
                "ocr": [
                    {"text": "ALERIO"},
                    {"text": "MODEL: SMART 4000"},
                    {"text": "NI04912"},
                ]
            }
        ]
        self.assertEqual(_original_match_count(p, [self.fujifilm]), 0)

    def test_no_px_truncation(self):
        self.assertFalse(_original_exact_hit([{"text": "DR-XD 1000PX"}], "type", "DR-XD 1000"))
        self.assertTrue(
            _original_exact_hit(
                [{"text": "DR-XD 1000"}, {"text": "DR-XD 1000PX"}], "type", "DR-XD 1000"
            )
        )

    def test_partial_correct_triggers_secondary(self):
        p = [{"ocr": [{"text": "FUJIFILM Corporation"}, {"text": "DR-XD1000"}]}]
        self.assertGreater(_original_match_count(p, [self.fujifilm]), 0)

    def test_zero_output_blank(self):
        r = guided_match_label_document(
            [{"original_zero_match": True, "ocr": [{"text": "ALERIO"}]}],
            equipment_to_expected(self.fujifilm),
        )
        self.assertEqual(r["summary"]["status"], "MISMATCH")
        for s in ("unit", "tabung"):
            for f in ("manufacturer", "type", "serial_number"):
                self.assertIsNone(r[s][f]["evidence"])
                self.assertIsNone(r[s][f]["score"])

    def test_alerio_original_brand_detected(self):
        p = [{"ocr": [{"text": "ALERIO"}, {"text": "MODEL: K110-0.6/1.8-125"}]}]
        self.assertGreater(_original_match_count(p, [self.alerio]), 0)


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.equipment = {
            "merk_unit": "ExampleUnit",
            "tipe_unit": "UNIT-2468",
            "nomor_seri_unit": "SN728496",
            "merk_tabung": "ExampleTube",
            "tipe_tabung": "TUBE-8642",
            "nomor_seri_tabung": "TSN638294",
        }

    def run_pipeline(self, original, secondary=None):
        image = np.full((32, 40, 3), 255, dtype=np.uint8)
        with (
            patch.object(
                pipeline,
                "prepare_label_document",
                return_value=[
                    {
                        "image": image,
                        "source_type": "pdf",
                        "page": 1,
                        "width": 40,
                        "height": 32,
                    }
                ],
            ),
            patch.object(pipeline, "_extract_pdf_page_embedded_photos", return_value={}),
            patch.object(pipeline, "_hpc_settings", return_value=(False, 1)),
            patch("src.extraction.label_ocr.create_ocr", return_value=(None, "tesseract")),
            patch.dict("os.environ", {"BAPETEN_LABEL_FULL_RETRIES": "0"}),
            patch(
                "src.extraction.label_ocr.extract_ocr",
                side_effect=[original] + ([] if secondary is None else [secondary]),
            ) as ocr,
        ):
            pages = pipeline.ocr_label_documents(
                [{"path": "synthetic.pdf", "name": "synthetic.pdf"}],
                equipment_list=[self.equipment],
            )
        self.assertNotIn("_image", pages[0])
        return pages, ocr.call_count

    def test_zero_original_hits_retry_without_declaring_mismatch(self):
        original = [{"text": "UNREADABLE LABEL", "confidence": 0.4}]
        pages, calls = self.run_pipeline(original, [{"text": "SN728496", "confidence": 0.98}])
        self.assertEqual(calls, 2)
        self.assertNotIn("original_zero_match", pages[0])
        self.assertEqual(pages[0]["ocr"][0]["text"], original[0]["text"])
        self.assertEqual(pages[0]["ocr"][0]["variant"], "original")
        self.assertEqual(pages[0]["ocr"][1]["text"], "SN728496")
        self.assertTrue(pages[0]["ocr"][1]["rescanned"])

    def test_partial_original_hits_preserve_original_evidence_on_retry(self):
        original = [
            {"text": "ExampleUnit", "confidence": 0.98},
            {"text": "MODEL: UNIT-2468", "confidence": 0.98},
        ]
        pages, calls = self.run_pipeline(
            original, [{"text": "SER NO: SN728496", "confidence": 0.9}]
        )
        self.assertEqual(calls, 2)
        self.assertEqual([r["text"] for r in pages[0]["ocr"][:2]], [r["text"] for r in original])
        self.assertTrue(all(r["variant"] == "original" for r in pages[0]["ocr"][:2]))

    def test_six_exact_fields_skip_secondary_ocr(self):
        original = [{"text": value, "confidence": 0.99} for value in self.equipment.values()]
        pages, calls = self.run_pipeline(original)
        self.assertEqual(calls, 1)
        self.assertEqual(len(pages[0]["ocr"]), 6)
        self.assertTrue(all(r["variant"] == "original" for r in pages[0]["ocr"]))


if __name__ == "__main__":
    unittest.main()
