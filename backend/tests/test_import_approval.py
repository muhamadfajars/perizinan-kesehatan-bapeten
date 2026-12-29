from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))

from app.analysis.equipment import _import
from app.exposure_hybrid import evaluate_exposure_field
from src.extraction.import_approval import split_tube, split_unit


class ImportApprovalTests(unittest.TestCase):
    def test_split_focal_spot_slash_before_serial_token(self):
        model, serial, rule = split_tube("0.6/1.2P18DE / MF222FFD7001")
        self.assertEqual(model, "0.6/1.2P18DE")
        self.assertEqual(serial, "MF222FFD7001")
        self.assertEqual(rule, "SLASH_LAST")

        model2, serial2, rule2 = split_tube("0.7/1.3U163C-36 / RM74B6DDA009")
        self.assertEqual(model2, "0.7/1.3U163C-36")
        self.assertEqual(serial2, "RM74B6DDA009")
        self.assertEqual(rule2, "SLASH_LAST")

        u_model, u_serial, u_rule = split_unit("0.5/1.0X-RAY / UNIT-9988")
        self.assertEqual(u_model, "0.5/1.0X-RAY")
        self.assertEqual(u_serial, "UNIT-9988")
        self.assertEqual(u_rule, "SLASH_LAST")

        # Keep AMBIGUOUS when the trailing segment is not a serial token
        amb_model, amb_serial, amb_rule = split_tube("0.6/1.2P18DE / TANPA NOMOR")
        self.assertEqual(amb_model, "0.6/1.2P18DE / TANPA NOMOR")
        self.assertIsNone(amb_serial)
        self.assertEqual(amb_rule, "AMBIGUOUS")

    def test_model_label_normalization_does_not_relax_suffix_mismatch(self):
        status, score, _ = evaluate_exposure_field(
            "tipe_unit",
            "GEMSS Horizon XVISION-525",
            "GEMSS Horizon (Model : XVISION-525)",
        )
        self.assertEqual(status, "MATCH")
        self.assertEqual(score, 100.0)

        status_x, _, note_x = evaluate_exposure_field("tipe_tabung", "E7252", "E7252X")
        self.assertEqual(status_x, "REVIEW")
        self.assertIn("wadah tabung", note_x.lower())

        status_m, _, _ = evaluate_exposure_field("tipe_tabung", "E7252", "E7252B")
        self.assertEqual(status_m, "MISMATCH")

        status_u, _, _ = evaluate_exposure_field("tipe_unit", "E7252", "E7252X")
        self.assertEqual(status_u, "MISMATCH")

    def test_multi_equipment_form_scopes_to_matched_unit_and_skips_llm(self):
        parsed = {
            "equipment": [
                {
                    "page": 2,
                    "method": "PDF_TABLE",
                    "schema": "SEPARATE",
                    "merk_unit": "BrandA",
                    "tipe_unit": "ModelA",
                    "nomor_seri_unit": "SN-UNIT-1",
                    "merk_tabung": "TubeA",
                    "tipe_tabung": "T100",
                    "nomor_seri_tabung": "SN-TUBE-1",
                    "quote": "BrandA | ModelA/SN-UNIT-1 | TubeA | T100 / SN-TUBE-1",
                    "needs_review": False,
                }
            ]
        }
        app = {
            "equipment": [
                {
                    "merk_unit": "BrandA",
                    "tipe_unit": "ModelA",
                    "nomor_seri_unit": "SN-UNIT-1",
                    "merk_tabung": "TubeA",
                    "tipe_tabung": "T100",
                    "nomor_seri_tabung": "SN-TUBE-1",
                },
                {
                    "merk_unit": "BrandB",
                    "tipe_unit": "ModelB",
                    "nomor_seri_unit": "SN-UNIT-2",
                    "merk_tabung": "TubeB",
                    "tipe_tabung": "T200",
                    "nomor_seri_tabung": "SN-TUBE-2",
                },
            ]
        }
        doc = {"id": "imp-multi", "category": "impor", "filename": "impor.pdf"}
        with (
            patch("app.analysis.equipment.storage.file_path", return_value=Path("impor.pdf")),
            patch("src.extraction.import_approval.parse_import_approval", return_value=parsed),
            patch("app.protection.llm.extract") as mock_llm,
        ):
            rows = _import(doc, app, {})

        mock_llm.assert_not_called()
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(r["field"].startswith("Alat 1: ") for r in rows))
        self.assertTrue(all(r["status"] == "MATCH" for r in rows))

    def test_combined_schema_native_table_skips_llm_and_explains_missing_tube_cols(self):
        parsed = {
            "equipment": [
                {
                    "page": 2,
                    "method": "PDF_TABLE",
                    "schema": "COMBINED",
                    "merk_unit": "GE Mobile",
                    "tipe_unit": "Optima XR200amx",
                    "nomor_seri_unit": "SB2002000027WK",
                    "merk_tabung": None,
                    "tipe_tabung": None,
                    "nomor_seri_tabung": "20G225",
                    "quote": "GE Mobile | Optima XR200amx/System S/N:SB2002000027WK Tube S/N:20G225",
                    "needs_review": True,
                }
            ]
        }
        app = {
            "equipment": [
                {
                    "merk_unit": "GE",
                    "tipe_unit": "Optima XR200amx",
                    "nomor_seri_unit": "SB2002000027WK",
                    "merk_tabung": "Canon",
                    "tipe_tabung": "E7894",
                    "nomor_seri_tabung": "0F1376",
                }
            ]
        }
        doc = {"id": "imp-comb", "category": "impor", "filename": "impor_comb.pdf"}
        with (
            patch("app.analysis.equipment.storage.file_path", return_value=Path("impor_comb.pdf")),
            patch("src.extraction.import_approval.parse_import_approval", return_value=parsed),
            patch("app.protection.llm.extract") as mock_llm,
        ):
            rows = _import(doc, app, {})

        mock_llm.assert_not_called()
        by_field = {r["field"]: r for r in rows}
        self.assertEqual(by_field["Alat 1: Merek Unit"]["status"], "MATCH")
        self.assertEqual(by_field["Alat 1: Tipe Unit"]["status"], "MATCH")
        self.assertEqual(by_field["Alat 1: Nomor Seri Unit"]["status"], "MATCH")
        self.assertEqual(by_field["Alat 1: Merek Tabung"]["status"], "REVIEW")
        self.assertIn("Nama Sumber", by_field["Alat 1: Merek Tabung"]["note"])
        self.assertEqual(by_field["Alat 1: Tipe Tabung"]["status"], "REVIEW")
        self.assertIn("Nama Sumber", by_field["Alat 1: Tipe Tabung"]["note"])
        self.assertEqual(by_field["Alat 1: No. Seri Insersi Tabung"]["status"], "MISMATCH")


if __name__ == "__main__":
    unittest.main()
