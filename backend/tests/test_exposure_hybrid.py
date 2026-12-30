import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "engine"))

from app.analysis import equipment, evidence, programs  # noqa: E402
from app.exposure_hybrid import (  # noqa: E402
    _in_detector_only_context,
    _is_invalid_brand_candidate,
    enrich_exposure_rows,
    enrich_functional_rows,
    evaluate_exposure_field,
    extract_exposure_llm,
    is_token_subset_model,
)


def _make_pdf(path: Path, lines: list[str]) -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    y = 60
    for ln in lines:
        page.insert_text((50, y), ln, fontsize=11)
        y += 18
    doc.save(str(path))
    doc.close()


class ExposureHybridTests(unittest.TestCase):
    def test_token_subset_vs_suffix_mismatch(self):
        self.assertTrue(is_token_subset_model("DXL 800 Niton", "DXL 800"))
        self.assertTrue(is_token_subset_model("TrueX G5", "TrueX"))
        self.assertFalse(is_token_subset_model("E7894X", "E7894"))
        self.assertFalse(is_token_subset_model("DXL 800", "DXL 900 Niton"))

        st_brand, sc_brand, _ = evaluate_exposure_field(
            "merk_unit", "Thermo Fisher Scientific", "Thermo Scientific"
        )
        self.assertEqual(st_brand, "REVIEW")
        self.assertIsNotNone(sc_brand)
        self.assertTrue(70 <= sc_brand < 100)

        st_type, sc_type, _ = evaluate_exposure_field("tipe_unit", "DXL 800 Niton", "DXL 800")
        self.assertEqual(st_type, "REVIEW")
        self.assertIsNotNone(sc_type)
        self.assertTrue(60 <= sc_type < 100)

        st_suffix, _, _ = evaluate_exposure_field("tipe_unit", "E7894X", "E7894")
        self.assertEqual(st_suffix, "MISMATCH")

    def test_detector_context_guard_blocks_surveymeter(self):
        text = (
            "Thermo Scientific Portable XRF Analyzers\n"
            "Instrument Model: DXL 800    Detector Model: RadEye\n"
            "Instrument S/N: CD0719      Detector S/N: 30456\n"
            "Calibration Date: 5/5/2022\n"
        )
        self.assertTrue(_in_detector_only_context("RadEye", text))
        self.assertTrue(_in_detector_only_context("30456", text))
        self.assertFalse(_in_detector_only_context("DXL 800", text))
        self.assertFalse(_in_detector_only_context("CD0719", text))

    def test_model_only_label_promoted_and_generic_noun_rejected(self):
        pages = [
            {
                "page": 1,
                "text": (
                    "Equipment Name: X-ray fluorescence spectrometer\n"
                    "Equipment Model: TrueX\n"
                    "Approved by: QC Stamp"
                ),
            }
        ]
        # Adversarial LLM returns generic noun in tipe_unit and real model in nomor_seri_unit.
        mock_records = [
            {
                "page": 1,
                "quote": "Equipment Model: TrueX",
                "facility_name": "",
                "facility_address": "",
                "merk_unit": "",
                "tipe_unit": "X-ray fluorescence spectrometer",
                "nomor_seri_unit": "TrueX",
                "merk_tabung": "",
                "tipe_tabung": "",
                "nomor_seri_tabung": "",
                "approval_quote": "Approved by: QC Stamp",
            }
        ]
        with patch("app.exposure_hybrid.llm.request_records", return_value=mock_records):
            records, warn = extract_exposure_llm(pages, {"tipe_unit", "nomor_seri_unit"})
        self.assertFalse(warn)
        self.assertEqual(records[0].get("tipe_unit"), "TrueX")
        self.assertNotIn("nomor_seri_unit", records[0])

    def test_oem_survey_certificate_hybrid_and_anti_contamination(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "rad_cert_unit.pdf"
            _make_pdf(
                pdf_path,
                [
                    "Thermo Scientific Portable XRF Analyzers",
                    "DXL Radiation Survey Certificate",
                    "Instrument Model: DXL 800      Detector Model: RadEye",
                    "Instrument S/N: CD0719        Detector S/N: 30456",
                    "Calibration Date: 5/5/2022",
                    "Conducted by: Yao Yanhong      Survey Date: 4/12/2023",
                    "Thermo Scientific  2 Radcliff Road Tewksbury MA 01876 USA",
                ],
            )
            app = {
                "general": {
                    "instansi": "Mulia Perbaikan Bergaransi",
                    "alamat_proyek": "Jl. Letnan Munandar Sekayu Musi Banyuasin",
                },
                "equipment": [
                    {
                        "merk_unit": "Thermo Fisher Scientific",
                        "tipe_unit": "DXL 800 Niton",
                        "nomor_seri_unit": "CD0719",
                        "merk_tabung": "Thermo Fisher Scientific",
                        "tipe_tabung": "XTube DXL 800 Niton",
                        "nomor_seri_tabung": "174943-04204",
                    }
                ],
            }
            doc = {"id": "doc-rad-1", "category": "paparan", "filename": pdf_path.name}
            ref = {"general": app["general"], "equipment": app["equipment"]}

            mock_llm_records = [
                {
                    "page": 1,
                    "quote": "Thermo Scientific Portable XRF Analyzers",
                    "facility_name": "Thermo Scientific",
                    "facility_address": "2 Radcliff Road Tewksbury MA 01876 USA",
                    "merk_unit": "Thermo Scientific",
                    "tipe_unit": "DXL 800",
                    "nomor_seri_unit": "CD0719",
                    "merk_tabung": "",
                    "tipe_tabung": "RadEye",
                    "nomor_seri_tabung": "30456",
                    "approval_quote": "Conducted by: Yao Yanhong",
                }
            ]

            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("app.exposure_hybrid.llm.request_records", return_value=mock_llm_records),
            ):
                rows = evidence._postprocess_evidence(programs._supp(doc, app, ref), doc)

        by_field = {r["field"]: r for r in rows}
        self.assertEqual(by_field["Alat 1: Merek unit"]["observed"], "Thermo Scientific")
        self.assertEqual(by_field["Alat 1: Merek unit"]["status"], "REVIEW")
        self.assertIsNotNone(by_field["Alat 1: Merek unit"]["score"])

        self.assertEqual(by_field["Alat 1: Tipe unit"]["observed"], "DXL 800")
        self.assertEqual(by_field["Alat 1: Tipe unit"]["status"], "REVIEW")
        self.assertIsNotNone(by_field["Alat 1: Tipe unit"]["score"])

        self.assertEqual(by_field["Alat 1: No. seri unit"]["observed"], "CD0719")
        self.assertEqual(by_field["Alat 1: No. seri unit"]["status"], "MATCH")
        self.assertEqual(by_field["Alat 1: No. seri unit"]["score"], 100.0)

        self.assertNotIn("Alat 1: Tipe tabung", by_field)
        self.assertNotIn("Alat 1: No. seri insersi tabung", by_field)
        # Paparan always displays Nama Fasilitas & Alamat Fasilitas (non-conditional),
        # flagging REVIEW when OEM docs lack valid licensee facility/address.
        self.assertEqual(by_field["Nama Fasilitas"]["status"], "REVIEW")
        self.assertEqual(by_field["Alamat Fasilitas"]["status"], "REVIEW")
        self.assertNotIn("Pengesahan", by_field)
        self.assertNotIn("Lembar Pengesahan", by_field)
        self.assertFalse(doc.get("_uncacheable"))

    def test_hallucinated_llm_values_are_rejected(self):
        pages = [{"page": 1, "text": "Commission Test\nEquipment Model: TrueX\nApproved by: QC"}]
        mock_records = [
            {
                "page": 1,
                "quote": "Equipment Model: TrueX",
                "facility_name": "PT Fiktif Sejahtera",
                "facility_address": "Jl. Palsu No 99",
                "merk_unit": "LANScientific",
                "tipe_unit": "TrueX",
                "nomor_seri_unit": "INVENTED-9999",
                "merk_tabung": "",
                "tipe_tabung": "",
                "nomor_seri_tabung": "",
                "approval_quote": "Approved by: QC",
            }
        ]
        with patch("app.exposure_hybrid.llm.request_records", return_value=mock_records):
            records, warn = extract_exposure_llm(
                pages, {"merk_unit", "tipe_unit", "nomor_seri_unit", "approval_quote"}
            )
        self.assertFalse(warn)
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["tipe_unit"], "TrueX")
        self.assertNotIn("nomor_seri_unit", rec)
        self.assertNotIn("merk_unit", rec)
        self.assertNotIn("facility_name", rec)
        self.assertEqual(rec["approval_quote"], "Approved by: QC")

    def test_llm_skipped_when_deterministic_already_matched(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "complete_local.pdf"
            _make_pdf(pdf_path, ["Laporan Uji Paparan"])
            app = {
                "general": {"instansi": "RS Harapan", "alamat_proyek": "Jl. Merdeka 1"},
                "equipment": [{"merk_unit": "Philips", "tipe_unit": "Optima", "nomor_seri_unit": "SN1"}],
            }
            doc = {"id": "doc-ok", "category": "paparan", "filename": pdf_path.name}
            raw = {
                "rows": [
                    {"field": "Nama Fasilitas", "expected": "RS Harapan", "observed": "RS Harapan", "status": "MATCH"},
                    {"field": "Alamat Fasilitas", "expected": "Jl. Merdeka 1", "observed": "Jl. Merdeka 1", "status": "MATCH"},
                    {"field": "Alat 1: Merek unit", "expected": "Philips", "observed": "Philips", "status": "MATCH"},
                    {"field": "Alat 1: Tipe unit", "expected": "Optima", "observed": "Optima", "status": "MATCH"},
                    {"field": "Alat 1: No. seri unit", "expected": "SN1", "observed": "SN1", "status": "MATCH"},
                    {"field": "Pengesahan", "expected": "ttd", "observed": "Halaman 1", "status": "MATCH"},
                ]
            }
            with patch("app.exposure_hybrid.llm.request_records") as mock_llm:
                _, warn = enrich_exposure_rows(doc, app, str(pdf_path), raw)
            self.assertFalse(warn)
            mock_llm.assert_not_called()

    def test_llm_failure_marks_document_uncacheable(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "offline_test.pdf"
            _make_pdf(pdf_path, ["Laporan Uji Paparan", "Model: AlphaX"])
            app = {
                "general": {"instansi": "PT Contoh"},
                "equipment": [{"merk_unit": "Beta", "tipe_unit": "AlphaX", "nomor_seri_unit": "SN01"}],
            }
            doc = {"id": "doc-off", "category": "paparan", "filename": pdf_path.name}
            raw = {"rows": [{"field": "Nama Fasilitas", "expected": "PT Contoh", "observed": "", "status": "REVIEW"}]}
            with patch("app.exposure_hybrid.llm.request_records", side_effect=TimeoutError("timeout")):
                _, warn = enrich_exposure_rows(doc, app, str(pdf_path), raw)
        self.assertTrue(warn)

    def test_multi_equipment_selection_via_llm_serial(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "multi_eq.pdf"
            _make_pdf(
                pdf_path,
                [
                    "Radiation Protection Detection Report",
                    "Testing equipment: AT1123 Device ID: NJRS-562",
                    "Tested device model: TrueX Pro  Serial: SN-22222",
                    "Checked by: Supervisor",
                ],
            )
            app = {
                "general": {"instansi": "PT Industri Maju"},
                "equipment": [
                    {"merk_unit": "BrandA", "tipe_unit": "TrueX G5", "nomor_seri_unit": "SN-11111"},
                    {"merk_unit": "BrandB", "tipe_unit": "TrueX Pro", "nomor_seri_unit": "SN-22222"},
                ],
            }
            doc = {"id": "doc-multi", "category": "paparan", "filename": pdf_path.name}
            ref = {"general": app["general"], "equipment": app["equipment"]}
            mock_records = [
                {
                    "page": 1,
                    "quote": "Tested device model: TrueX Pro Serial: SN-22222",
                    "facility_name": "",
                    "facility_address": "",
                    "merk_unit": "",
                    "tipe_unit": "TrueX Pro",
                    "nomor_seri_unit": "SN-22222",
                    "merk_tabung": "",
                    "tipe_tabung": "",
                    "nomor_seri_tabung": "",
                    "approval_quote": "Checked by: Supervisor",
                }
            ]
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("app.exposure_hybrid.llm.request_records", return_value=mock_records),
            ):
                rows = programs._supp(doc, app, ref)
        fields = {r["field"]: r for r in rows}
        self.assertIn("Alat 2: Tipe unit", fields)
        self.assertEqual(fields["Alat 2: Tipe unit"]["status"], "MATCH")
        self.assertEqual(fields["Alat 2: No. seri unit"]["status"], "MATCH")
        self.assertNotIn("Alat 1: Tipe unit", fields)

    def test_functional_hybrid_recovers_commissioning_and_calibration_and_blocks_importer(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "commissioning.pdf"
            _make_pdf(
                pdf_path,
                [
                    "LAPORAN HASIL UJI PAPARAN RADIASI DAN UJI FUNGSI",
                    "Identitas Penguji",
                    "Nama Perusahaan/Importir: PT Mitra Teknik",
                    "Alat Ukur: Survey Meter Rex Smart / RSM-100S",
                    "Nomor Seri: SM-9911",
                    "Identitas Peralatan",
                    "Merek: LANScientific",
                    "Tipe/Model: TrueX G5",
                    "Nomor Seri: 1536367",
                ],
            )
            app = {
                "general": {"instansi": "PT Tuku Emas Indonesia", "alamat_proyek": "Jl. Sudirman 10"},
                "equipment": [
                    {
                        "merk_unit": "LANScientific",
                        "tipe_unit": "TrueX G5",
                        "nomor_seri_unit": "1536367",
                    }
                ],
            }
            doc = {"id": "doc-fn-1", "category": "fungsi", "filename": pdf_path.name}
            ref = {"general": app["general"], "equipment": app["equipment"]}
            mock_records = [
                {
                    "page": 1,
                    "quote": "Merek: LANScientific Tipe/Model: TrueX G5 Nomor Seri: 1536367",
                    "facility_name": "PT Mitra Teknik",
                    "facility_address": "",
                    "merk_unit": "LANScientific",
                    "tipe_unit": "TrueX G5",
                    "nomor_seri_unit": "1536367",
                    "merk_tabung": "",
                    "tipe_tabung": "",
                    "nomor_seri_tabung": "",
                    "approval_quote": "",
                }
            ]
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("app.exposure_hybrid.llm.request_records", return_value=mock_records),
            ):
                rows = equipment._functional(doc, app, ref)

        by_field = {r["field"]: r for r in rows}
        self.assertEqual(by_field["Alat 1: Merek Unit"]["observed"], "LANScientific")
        self.assertEqual(by_field["Alat 1: Merek Unit"]["status"], "MATCH")
        self.assertEqual(by_field["Alat 1: Tipe Unit"]["observed"], "TrueX G5")
        self.assertEqual(by_field["Alat 1: Tipe Unit"]["status"], "MATCH")
        self.assertEqual(by_field["Alat 1: Nomor Seri Unit"]["observed"], "1536367")
        self.assertEqual(by_field["Alat 1: Nomor Seri Unit"]["status"], "MATCH")
        # Importer/contractor must NOT leak into Nama Fasilitas
        if "Nama Fasilitas" in by_field:
            self.assertNotEqual(by_field["Nama Fasilitas"]["observed"], "PT Mitra Teknik")

    def test_functional_llm_failure_marks_uncacheable(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "cal_cert.pdf"
            _make_pdf(pdf_path, ["Calibration Certificate", "Model: TrueX G5"])
            app = {
                "general": {"instansi": "PT Tuku Emas Indonesia"},
                "equipment": [{"merk_unit": "LANScientific", "tipe_unit": "TrueX G5", "nomor_seri_unit": "1536367"}],
            }
            doc = {"id": "doc-fn-err", "category": "fungsi", "filename": pdf_path.name}
            with patch("app.exposure_hybrid.llm.request_records", side_effect=TimeoutError("timeout")):
                _, warn = enrich_functional_rows(doc, app, str(pdf_path), [])
        self.assertTrue(warn)

    def test_facility_address_mismatch_vs_review_in_hybrid_and_supp(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "exposure_addr.pdf"
            _make_pdf(
                pdf_path,
                [
                    "LAPORAN UJI PAPARAN RADIASI",
                    "Alamat Lokasi: Jl. Mesjid Darul Falah No. 17, Petukangan Utara, Jakarta Selatan 12260",
                    "Alamat Sama: Jl. Tekno Raya Blok H1 No. 8, Kel. Setu, Kota Tangerang Selatan, Banten",
                    "Alamat Parsial: Jl. Tekno Raya No. 18, Setu, Kota Tangerang Selatan",
                    "Equipment Model: TrueX G5",
                ],
            )
            eq = [{"merk_unit": "LANScientific", "tipe_unit": "TrueX G5", "nomor_seri_unit": "1536367"}]
            app = {
                "general": {
                    "instansi": "PT Tuku Emas Indonesia",
                    "alamat_proyek": "Jl. Tekno Raya Blok H1 No. 8, Setu, Kota Tangerang Selatan, Banten 15314",
                },
                "equipment": eq,
            }

            # Case 1: enrich_exposure_rows marks distinct address as MISMATCH.
            raw_mismatch = {
                "rows": [
                    {
                        "field": "Alamat Fasilitas",
                        "expected": app["general"]["alamat_proyek"],
                        "observed": "",
                        "status": "REVIEW",
                    }
                ]
            }
            mock_diff = [
                {
                    "page": 1,
                    "quote": "Equipment Model: TrueX G5",
                    "facility_name": "",
                    "facility_address": "Jl. Mesjid Darul Falah No. 17, Petukangan Utara, Jakarta Selatan 12260",
                    "merk_unit": "",
                    "tipe_unit": "",
                    "nomor_seri_unit": "",
                    "merk_tabung": "",
                    "tipe_tabung": "",
                    "nomor_seri_tabung": "",
                    "approval_quote": "",
                }
            ]
            with patch("app.exposure_hybrid.llm.request_records", return_value=mock_diff):
                out_diff, _ = enrich_exposure_rows(
                    {"id": "doc-addr-1", "category": "paparan"}, app, str(pdf_path), raw_mismatch
                )
            self.assertEqual(out_diff["rows"][0]["status"], "MISMATCH")

            # Case 2: enrich_functional_rows marks matching address as MATCH and same-street different number as REVIEW.
            base_rows = [
                {
                    "field": "Alamat Fasilitas",
                    "expected": app["general"]["alamat_proyek"],
                    "observed": "",
                    "status": "REVIEW",
                }
            ]
            mock_match = [
                {
                    **mock_diff[0],
                    "facility_address": "Jl. Tekno Raya Blok H1 No. 8, Kel. Setu, Kota Tangerang Selatan, Banten",
                }
            ]
            mock_review = [
                {
                    **mock_diff[0],
                    "facility_address": "Jl. Tekno Raya No. 18, Setu, Kota Tangerang Selatan",
                }
            ]
            with patch("app.exposure_hybrid.llm.request_records", return_value=mock_match):
                out_match, _ = enrich_functional_rows(
                    {"id": "doc-addr-2", "category": "fungsi"}, app, str(pdf_path), base_rows
                )
            self.assertEqual(out_match[0]["status"], "MATCH")

            with patch("app.exposure_hybrid.llm.request_records", return_value=mock_review):
                out_review, _ = enrich_functional_rows(
                    {"id": "doc-addr-3", "category": "fungsi"}, app, str(pdf_path), base_rows
                )
            self.assertEqual(out_review[0]["status"], "REVIEW")

            # Case 3: programs._supp upgrades clearly distinct REVIEW Alamat Fasilitas to MISMATCH.
            supp_raw = {
                "rows": [
                    {
                        "field": "Alamat Fasilitas",
                        "expected": app["general"]["alamat_proyek"],
                        "observed": "Jl. Mesjid Darul Falah No. 8, Petukangan Utara, Jakarta Selatan 12260",
                        "status": "REVIEW",
                        "score": 25.0,
                        "evidence": [{"page": 1, "quote": "Jl. Mesjid Darul Falah"}],
                    }
                ]
            }
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("src.extraction.supplementary_matching.analyze", return_value=supp_raw),
                patch("app.exposure_hybrid.enrich_exposure_rows", return_value=(supp_raw, False)),
            ):
                supp_rows = programs._supp(
                    {"id": "doc-addr-4", "category": "kebocoran", "filename": pdf_path.name},
                    app,
                    {},
                )
            self.assertEqual(supp_rows[0]["status"], "MISMATCH")

    def test_conditional_fields_and_optional_approval_info(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "leakage_conditional.pdf"
            _make_pdf(pdf_path, ["Laporan Uji Kebocoran Tabung", "RS Harapan Bangsa"])
            app = {
                "general": {
                    "instansi": "RS Harapan Bangsa",
                    "alamat_proyek": "Jl. Merdeka No. 10, Bandung",
                },
                "equipment": [{"merk_unit": "Philips", "tipe_unit": "Optima", "nomor_seri_unit": "SN-777"}],
            }

            # Case A: Facility & equipment evidenced, no Pengesahan -> facility/equipment kept, Pengesahan omitted.
            raw_with_facility = {
                "rows": [
                    {
                        "field": "Nama Fasilitas",
                        "expected": "RS Harapan Bangsa",
                        "observed": "RS Harapan Bangsa",
                        "status": "MATCH",
                        "score": 100.0,
                        "evidence": [{"page": 1, "quote": "RS Harapan Bangsa"}],
                    },
                    {
                        "field": "Alamat Fasilitas",
                        "expected": "Jl. Merdeka No. 10, Bandung",
                        "observed": "Jl. Merdeka No. 10, Bandung",
                        "status": "MATCH",
                        "score": 100.0,
                        "evidence": [{"page": 1, "quote": "Jl. Merdeka No. 10"}],
                    },
                    {
                        "field": "Alat 1: Merek unit",
                        "expected": "Philips",
                        "observed": "Philips",
                        "status": "MATCH",
                        "score": 100.0,
                        "evidence": [{"page": 1, "quote": "Philips"}],
                    },
                    {
                        "field": "Pengesahan",
                        "expected": "Blok persetujuan/tanda tangan pada dokumen",
                        "observed": "",
                        "status": "REVIEW",
                    },
                ]
            }
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("src.extraction.supplementary_matching.analyze", return_value=raw_with_facility),
                patch("app.exposure_hybrid.enrich_exposure_rows", return_value=(raw_with_facility, False)),
            ):
                rows_a = programs._supp(
                    {"id": "doc-cond-a", "category": "kebocoran", "filename": pdf_path.name},
                    app,
                    {},
                )
            by_a = {r["field"]: r for r in rows_a}
            self.assertIn("Nama Fasilitas", by_a)
            self.assertIn("Alamat Fasilitas", by_a)
            self.assertIn("Alat 1: Merek unit", by_a)
            self.assertNotIn("Pengesahan", by_a)
            self.assertNotIn("Lembar Pengesahan", by_a)

            # Case B: Zero evidenced fields -> both kebocoran and paparan keep Nama Fasilitas & Alamat Fasilitas
            # visible as REVIEW (Belum terbaca / —) rather than hiding empty facility identity.
            raw_empty = {
                "rows": [
                    {"field": "Nama Fasilitas", "expected": "RS Harapan Bangsa", "observed": "", "status": "REVIEW"},
                    {"field": "Alamat Fasilitas", "expected": "Jl. Merdeka No. 10", "observed": "—", "status": "REVIEW"},
                    {"field": "Pengesahan", "expected": "Blok ttd", "observed": "", "status": "REVIEW"},
                ]
            }
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("src.extraction.supplementary_matching.analyze", return_value=raw_empty),
                patch("app.exposure_hybrid.enrich_exposure_rows", return_value=(raw_empty, False)),
            ):
                rows_b = programs._supp(
                    {"id": "doc-cond-b", "category": "kebocoran", "filename": pdf_path.name},
                    app,
                    {},
                )
                rows_p_empty = programs._supp(
                    {"id": "doc-cond-p", "category": "paparan", "filename": pdf_path.name},
                    app,
                    {},
                )
            self.assertEqual([r["field"] for r in rows_b], ["Nama Fasilitas", "Alamat Fasilitas"])
            self.assertTrue(all(r["status"] == "REVIEW" and r["observed"] in ("—", "Belum terbaca") for r in rows_b))
            self.assertEqual([r["field"] for r in rows_p_empty], ["Nama Fasilitas", "Alamat Fasilitas"])
            self.assertTrue(all(r["status"] == "REVIEW" and r["observed"] in ("—", "Belum terbaca") for r in rows_p_empty))

            # Case C: Explicit approval/signature block present -> both paparan and kebocoran omit Lembar Pengesahan.
            pdf_approved = Path(tmp) / "exposure_approved.pdf"
            _make_pdf(
                pdf_approved,
                [
                    "Laporan Uji Paparan Radiasi",
                    "Nama Fasilitas: RS Harapan Bangsa",
                    "Merek: Philips",
                    "Tipe/Model: Optima",
                    "Nomor Seri: SN-777",
                    "Mengetahui / Approved by: Kepala Instalasi Radiologi",
                ],
            )
            mock_approved = [
                {
                    "page": 1,
                    "quote": "Mengetahui / Approved by: Kepala Instalasi Radiologi",
                    "facility_name": "RS Harapan Bangsa",
                    "facility_address": "",
                    "merk_unit": "Philips",
                    "tipe_unit": "Optima",
                    "nomor_seri_unit": "SN-777",
                    "merk_tabung": "",
                    "tipe_tabung": "",
                    "nomor_seri_tabung": "",
                    "approval_quote": "Mengetahui / Approved by: Kepala Instalasi Radiologi",
                }
            ]
            doc_c = {"id": "doc-cond-c", "category": "kebocoran", "filename": pdf_approved.name}
            with (
                patch("app.storage.file_path", return_value=pdf_approved),
                patch("app.exposure_hybrid.llm.request_records", return_value=mock_approved),
            ):
                rows_c = evidence._postprocess_evidence(programs._supp(doc_c, app, {}), doc_c)
                rows_c_pap = evidence._postprocess_evidence(
                    programs._supp({**doc_c, "id": "doc-cond-c-pap", "category": "paparan"}, app, {}),
                    {**doc_c, "id": "doc-cond-c-pap", "category": "paparan"},
                )
            by_c = {r["field"]: r for r in rows_c}
            self.assertNotIn("Pengesahan", by_c)
            self.assertNotIn("Lembar Pengesahan", by_c)
            self.assertIn(by_c["Alamat Fasilitas"]["observed"], ("—", "Belum terbaca"))
            self.assertEqual(by_c["Alamat Fasilitas"]["status"], "REVIEW")
            self.assertNotIn("Lembar Pengesahan", {r["field"] for r in rows_c_pap})

    def test_paparan_and_fungsi_show_facility_and_address_only_when_match(self):
        from app.analysis import equipment, programs

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "match_only.pdf"
            _make_pdf(pdf_path, ["Laporan Pengujian", "PT ALP Petro Industry"])
            app = {
                "general": {"instansi": "PT ALP Petro Industry", "alamat_proyek": "Jl. Raya Kebonsari"},
                "equipment": [{"merk_unit": "Rigaku", "tipe_unit": "NEX QC", "nomor_seri_unit": "123"}],
            }

            paparan_raw = {
                "rows": [
                    {
                        "field": "Nama Fasilitas",
                        "expected": "PT ALP Petro Industry",
                        "observed": "PT ALP Petro Industry",
                        "status": "MATCH",
                        "score": 100.0,
                        "evidence": [{"page": 1, "quote": "PT ALP Petro Industry"}],
                    },
                    {
                        "field": "Alamat Fasilitas",
                        "expected": "Jl. Raya Kebonsari",
                        "observed": "Jl. Lain",
                        "status": "REVIEW",
                        "score": 40.0,
                        "evidence": [{"page": 1, "quote": "Jl. Lain"}],
                    },
                    {
                        "field": "Alat 1: Merek unit",
                        "expected": "Rigaku",
                        "observed": "Rigaku",
                        "status": "MATCH",
                        "score": 100.0,
                        "evidence": [{"page": 1, "quote": "Rigaku"}],
                    },
                ]
            }
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("src.extraction.supplementary_matching.analyze", return_value=paparan_raw),
                patch("app.exposure_hybrid.enrich_exposure_rows", return_value=(paparan_raw, False)),
            ):
                p_rows = programs._supp({"id": "doc-p", "category": "paparan", "filename": pdf_path.name}, app, {})
            p_fields = {r["field"] for r in p_rows}
            self.assertIn("Nama Fasilitas", p_fields)
            self.assertIn("Alamat Fasilitas", p_fields)
            self.assertIn("Alat 1: Merek unit", p_fields)
            by_p = {r["field"]: r for r in p_rows}
            self.assertEqual(by_p["Alamat Fasilitas"]["status"], "REVIEW")
            self.assertEqual(by_p["Alamat Fasilitas"]["detail"]["threshold"], "≥ 85%")

            fungsi_matched = {
                "selected_equipment_index": 0,
                "fields": {
                    "nama_rs": {
                        "expected": "PT ALP Petro Industry",
                        "actual": "PT Lain",
                        "status": "MISMATCH",
                        "score": 20.0,
                        "page": 1,
                        "evidence": "PT Lain",
                    },
                    "alamat": {
                        "expected": "Jl. Raya Kebonsari",
                        "actual": "Jl. Raya Kebonsari",
                        "status": "MATCH",
                        "score": 100.0,
                        "page": 1,
                        "evidence": "Jl. Raya Kebonsari",
                    },
                    "merk_unit": {
                        "expected": "Rigaku",
                        "actual": "Rigaku",
                        "status": "MATCH",
                        "score": 100.0,
                        "page": 1,
                        "evidence": "Rigaku",
                    },
                },
            }
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("src.extraction.functional_test.parse_functional_test", return_value={}),
                patch("src.matching.functional_test_matcher.match_functional_test", return_value=fungsi_matched),
                patch("app.exposure_hybrid.enrich_functional_rows", side_effect=lambda d, a, p, rows: (rows, False)),
            ):
                f_rows = equipment._functional({"id": "doc-f", "category": "fungsi", "filename": pdf_path.name}, app, {})
            f_fields = {r["field"] for r in f_rows}
            by_f = {r["field"]: r for r in f_rows}
            self.assertIn("Nama Fasilitas", f_fields)
            self.assertEqual(by_f["Nama Fasilitas"]["status"], "MISMATCH")
            self.assertEqual(by_f["Nama Fasilitas"]["detail"]["threshold"], "≥ 85%")
            self.assertIn("Alamat Fasilitas", f_fields)
            self.assertEqual(by_f["Alamat Fasilitas"]["detail"]["threshold"], "≥ 85%")
            self.assertIn("Alat 1: Merek Unit", f_fields)
            self.assertEqual(by_f["Alat 1: Merek Unit"]["detail"]["threshold"], "≥ 90%")

    def test_functional_row_grouped_ocr_tables_noise_guards_and_3tier_thresholds(self):
        from app.analysis import equipment
        from src.extraction.functional_test import _boxes_to_lines, extract_candidates
        from src.matching.functional_test_matcher import _facility_status, match_functional_test

        ocr_boxes = [
            {"text": "Hospital name", "box": [[40, 100], [160, 100], [160, 118], [40, 118]]},
            {"text": "RS Contoh Medika", "box": [[200, 102], [350, 102], [350, 119], [200, 119]]},
            {"text": "Report No. REP-01", "box": [[420, 101], [560, 101], [560, 118], [420, 118]]},
            {"text": "Device model", "box": [[40, 140], [150, 140], [150, 158], [40, 158]]},
            {"text": "XYZ-100", "box": [[200, 141], [270, 141], [270, 158], [200, 158]]},
            {"text": "Device serial No.", "box": [[320, 140], [450, 140], [450, 158], [320, 158]]},
            {"text": "294248", "box": [[470, 141], [530, 141], [530, 158], [470, 158]]},
            {"text": "HospitalInformation", "box": [[40, 180], [200, 180], [200, 198], [40, 198]]},
            {"text": "Address: [Port | Remar", "box": [[40, 210], [220, 210], [220, 228], [40, 228]]},
            {"text": "Main Unit", "box": [[40, 250], [120, 250], [120, 266], [40, 266]]},
            {"text": "5555000-4", "box": [[200, 250], [280, 250], [280, 266], [200, 266]]},
            {"text": "SB2002000027WK", "box": [[320, 250], [460, 250], [460, 266], [320, 266]]},
            {"text": "Tube", "box": [[40, 280], [90, 280], [90, 296], [40, 296]]},
            {"text": "E7894", "box": [[200, 280], [260, 280], [260, 296], [200, 296]]},
            {"text": "20G225", "box": [[320, 280], [390, 280], [390, 296], [320, 296]]},
        ]
        lines = _boxes_to_lines(ocr_boxes)
        self.assertIn("Hospital name RS Contoh Medika Report No. REP-01", lines)
        self.assertIn("Device model XYZ-100 Device serial No. 294248", lines)

        cands = extract_candidates([{"page": 1, "lines": lines}])
        self.assertEqual([x["value"] for x in cands["nama_rs"]], ["RS Contoh Medika"])
        self.assertEqual(cands["alamat"], [])
        self.assertIn("XYZ-100", [x["value"] for x in cands["tipe_unit"]])
        self.assertEqual(
            set(x["value"] for x in cands["nomor_seri_unit"]),
            {"294248", "SB2002000027WK"},
        )
        self.assertEqual([x["value"] for x in cands["tipe_tabung"]], ["E7894"])
        self.assertEqual([x["value"] for x in cands["nomor_seri_tabung"]], ["20G225"])

        # Item table SERIAL NUMBER extraction (Berita Acara format).
        ba_lines = [
            "Customer :RSUContohSejahtera",
            "NO. KATALOG NAMA BARANG JUMLAH SATUAN SERIALNUMBER",
            "8626566 Horizon Advanced 3P380V EA XV5252PJ1616",
        ]
        ba_cands = extract_candidates([{"page": 1, "lines": ba_lines}])
        self.assertEqual([x["value"] for x in ba_cands["nomor_seri_unit"]], ["XV5252PJ1616"])
        self.assertIn("Horizon Advanced", [x["value"] for x in ba_cands["tipe_unit"]])

        # 85% tier for facility names + concatenated OCR words.
        score_short, st_short = _facility_status("Klinik Utama Central Rontgen", "Klinik Central Rontgen")
        self.assertEqual(st_short, "MATCH")
        self.assertGreaterEqual(score_short, 85.0)
        _, st_concat = _facility_status("RSU Contoh Sejahtera", "RSUContohSejahtera")
        self.assertEqual(st_concat, "MATCH")

        # Matcher links single form device and _functional attaches missing facility & thresholds.
        matched = match_functional_test(
            {
                "general": {"instansi": "RS Contoh Medika", "alamat_proyek": "Jl. Anggrek No. 5"},
                "equipment": [{"tipe_unit": "XYZ-100", "nomor_seri_unit": "294248"}],
            },
            {"candidates": cands, "test_status": {"status": "REVIEW"}},
        )
        self.assertEqual(matched["selected_equipment_index"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "fn_rows.pdf"
            _make_pdf(pdf_path, ["Laporan Uji Fungsi"])
            app = {
                "general": {"instansi": "RS Contoh Medika", "alamat_proyek": "Jl. Anggrek No. 5"},
                "equipment": [{"tipe_unit": "XYZ-100", "nomor_seri_unit": "294248"}],
            }
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("src.extraction.functional_test.parse_functional_test", return_value={"candidates": cands, "test_status": {"status": "REVIEW"}}),
                patch("src.matching.functional_test_matcher.match_functional_test", return_value=matched),
                patch("app.exposure_hybrid.enrich_functional_rows", side_effect=lambda d, a, p, rows: (rows, False)),
            ):
                fn_rows = equipment._functional({"id": "doc-fn-t", "category": "fungsi", "filename": pdf_path.name}, app, {})
            by_fn = {r["field"]: r for r in fn_rows}
            self.assertEqual(by_fn["Nama Fasilitas"]["status"], "MATCH")
            self.assertEqual(by_fn["Nama Fasilitas"]["detail"]["threshold"], "≥ 85%")
            self.assertEqual(by_fn["Alamat Fasilitas"]["status"], "REVIEW")
            self.assertEqual(by_fn["Alamat Fasilitas"]["detail"]["threshold"], "≥ 85%")
            self.assertEqual(by_fn["Alat 1: Nomor Seri Unit"]["detail"]["threshold"], "100%")

    def test_model_ocr_homoglyph_is_review_while_different_suffix_is_mismatch(self):
        from app.analysis import programs
        from src.matching.import_approval_matcher import compare_field

        homoglyph = compare_field("tipe_unit", "TrueX G5", "TrueX GS")
        self.assertEqual(homoglyph["status"], "REVIEW")

        suffix_diff = compare_field("tipe_unit", "E7894", "E7894X")
        self.assertEqual(suffix_diff["status"], "MISMATCH")

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "paparan_homoglyph.pdf"
            _make_pdf(pdf_path, ["Laporan Pengukuran Paparan", "TrueX GS"])
            supp_raw = {
                "rows": [
                    {
                        "field": "Alat 1: Tipe unit",
                        "expected": "TrueX G5",
                        "observed": "TrueX GS",
                        "status": "REVIEW",
                        "score": None,
                        "evidence": [{"page": 1, "quote": "TrueX GS"}],
                    }
                ]
            }
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("src.extraction.supplementary_matching.analyze", return_value=supp_raw),
                patch("app.exposure_hybrid.enrich_exposure_rows", return_value=(supp_raw, False)),
            ):
                rows = programs._supp({"id": "doc-homoglyph", "category": "paparan", "filename": pdf_path.name}, {}, {})
            self.assertEqual(rows[0]["status"], "REVIEW")
            self.assertIsNotNone(rows[0]["score"])
            self.assertGreater(rows[0]["score"], 80.0)

    def test_handwritten_equipment_vlm_retry_skips_penguji_and_recovers_unit_serial_and_model(self):
        import numpy as np
        from app.equipment_ocr_retry import retry_handwritten_equipment_rows

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "handwritten_xrf.pdf"
            _make_pdf(pdf_path, ["Laporan Uji"])
            img = np.full((1000, 800, 3), 255, dtype=np.uint8)
            img[250:275, 420:650] = 20
            img[550:575, 420:650] = 20
            img[620:645, 420:650] = 20

            ocr_records = [
                {"text": "Identitas Penguji", "box": [120, 180, 380, 210], "confidence": 0.98},
                {"text": "Nomor Seri", "box": [120, 250, 280, 275], "confidence": 0.98},
                {"text": "Identitas Peralatan", "box": [120, 480, 380, 510], "confidence": 0.98},
                {"text": "Tipe/Model", "box": [120, 550, 280, 575], "confidence": 0.98},
                {"text": "Nomor Seri", "box": [120, 620, 280, 645], "confidence": 0.98},
            ]
            equipments = [
                {"merk_unit": "LANScientific", "tipe_unit": "TrueX G5", "nomor_seri_unit": "1536367"}
            ]
            rows = [
                {
                    "id": "r1",
                    "field": "Alat 1: Tipe unit",
                    "expected": "TrueX G5",
                    "observed": "TrueX GS",
                    "status": "REVIEW",
                    "score": 85.7,
                },
                {
                    "id": "r2",
                    "field": "Alat 1: No. seri unit",
                    "expected": "1536367",
                    "observed": "iS143 by",
                    "status": "MISMATCH",
                    "score": 28.6,
                },
            ]
            with (
                patch("app.equipment_ocr_retry._load_scanned_page_images", return_value=[(1, img)]),
                patch("src.extraction.label_ocr.extract_ocr", return_value=ocr_records),
                patch(
                    "app.equipment_ocr_retry._vlm_transcribe_line_crop",
                    side_effect=["TrueX G5", "1536367"],
                ) as vlm_mock,
            ):
                updated = retry_handwritten_equipment_rows(
                    {"id": "doc-hw"}, str(pdf_path), equipments, rows
                )
            self.assertEqual(vlm_mock.call_count, 2)
            by_field = {r["field"]: r for r in updated}
            self.assertEqual(by_field["Alat 1: Tipe unit"]["observed"], "TrueX G5")
            self.assertEqual(by_field["Alat 1: Tipe unit"]["status"], "MATCH")
            self.assertEqual(by_field["Alat 1: No. seri unit"]["observed"], "1536367")
            self.assertEqual(by_field["Alat 1: No. seri unit"]["status"], "MATCH")

            # When all target fields already MATCH, no VLM/page rendering happens.
            with patch("app.equipment_ocr_retry._load_scanned_page_images") as load_mock:
                retry_handwritten_equipment_rows({"id": "doc-hw"}, str(pdf_path), equipments, updated)
            load_mock.assert_not_called()

    def test_paparan_always_displays_facility_and_address_even_with_to_form_ref(self):
        from app.analysis import programs
        from app.analysis.reference import _to_form

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "paparan_rs.pdf"
            _make_pdf(
                pdf_path,
                [
                    "HASIL PENGUKURAN PAPARAN RADIASI",
                    "Data Instansi",
                    "Nama Instansi : Klinik Contoh Utama",
                    "Alamat : Jl. Kenanga No. 12, Jakarta",
                    "Data Alat",
                    "Merek : MerkA",
                    "Tipe : TipeA",
                    "Nomor Seri : SN-001",
                ],
            )
            app = {
                "general": {
                    "nama_fasilitas": "Klinik Contoh",
                    "alamat_proyek": "Jl. Mawar No. 99, Bandung",
                },
                "equipment": [
                    {
                        "merk_unit": "MerkA",
                        "tipe_unit": "TipeA",
                        "nomor_seri_unit": "SN-001",
                    }
                ],
            }
            ref = _to_form(app)
            with (
                patch("app.storage.file_path", return_value=pdf_path),
                patch("app.exposure_hybrid.enrich_exposure_rows", side_effect=lambda d, a, p, raw: (raw, False)),
            ):
                rows = programs._supp(
                    {"id": "doc-pap-fac", "category": "paparan", "filename": pdf_path.name},
                    app,
                    ref,
                )
            by_field = {r["field"]: r for r in rows}
            self.assertIn("Nama Fasilitas", by_field)
            self.assertEqual(by_field["Nama Fasilitas"]["expected"], "Klinik Contoh")
            self.assertEqual(by_field["Nama Fasilitas"]["observed"], "Klinik Contoh Utama")
            self.assertIn("Alamat Fasilitas", by_field)
            self.assertEqual(by_field["Alamat Fasilitas"]["expected"], "Jl. Mawar No. 99, Bandung")
            self.assertIn(by_field["Alamat Fasilitas"]["status"], ("REVIEW", "MISMATCH"))
            self.assertEqual(by_field["Alamat Fasilitas"]["detail"]["threshold"], "≥ 85%")

    def test_detector_section_guard_blocks_surveymeter_brand_without_blocking_unit(self):
        text = (
            "Data Alat Ukur\n"
            "Nama Alat Ukur : Surveymeter Digital\n"
            "Spesifikasi : Kalibrasi tahunan berlaku hingga Desember 2027\n"
            "Merek : VendorX\n"
            "Data Pesawat\n"
            "Merek : MerkAsli\n"
            "Tipe : ModelAsli\n"
        )
        self.assertTrue(_in_detector_only_context("VendorX", text))
        self.assertFalse(_in_detector_only_context("MerkAsli", text))

    def test_supplementary_prioritizes_insert_over_housing_and_matches_hyphenated_tube_model(self):
        from src.extraction.supplementary_matching import analyze

        with tempfile.TemporaryDirectory() as tmp:
            pdf_insert = Path(tmp) / "paparan_insert.pdf"
            _make_pdf(
                pdf_insert,
                [
                    "LEMBAR HASIL UJI PAPARAN RADIASI",
                    "Data Instansi",
                    "Nama Instansi : Rumah Sakit 1 Rumkit Tk. IV Contoh",
                    "Data Pesawat",
                    "Model : Optima XR200amx",
                    "No. Seri Alat : SN-UNIT-1",
                    "Model Wadah Tabung : E7252X",
                    "S/N Wadah Tabung : 25J1147",
                    "Model Tabung : E7252",
                    "No Seri Insert OF1376",
                ],
            )
            ref1 = {
                "general": {"nama_fasilitas": "RS Tk. IV Contoh"},
                "equipment": [
                    {
                        "tipe_unit": "Optima XR200amx",
                        "nomor_seri_unit": "SN-UNIT-1",
                        "tipe_tabung": "E7252",
                        "nomor_seri_tabung": "0F1376",
                    }
                ],
            }
            res1 = analyze(str(pdf_insert), "radiation_exposure_upload", ref1)
            by1 = {r["field"]: r for r in res1["rows"]}
            self.assertEqual(by1["Nama Fasilitas"]["observed"], "Rumkit Tk. IV Contoh")
            self.assertEqual(by1["Alat 1: Tipe tabung"]["observed"], "E7252")
            self.assertEqual(by1["Alat 1: Tipe tabung"]["status"], "MATCH")
            self.assertEqual(by1["Alat 1: No. seri insersi tabung"]["observed"], "OF1376")
            self.assertEqual(by1["Alat 1: No. seri insersi tabung"]["status"], "REVIEW")
            self.assertEqual(by1["Alat 1: No. seri insersi tabung"]["score"], 83.3)
            self.assertIn("OCR", by1["Alat 1: No. seri insersi tabung"]["reason"])

            # Strict suffix check: E7252 must NOT match when document ONLY mentions E7252X
            pdf_housing_only = Path(tmp) / "paparan_housing_only.pdf"
            _make_pdf(
                pdf_housing_only,
                [
                    "LEMBAR HASIL UJI PAPARAN RADIASI",
                    "Data Tabung",
                    "Model : D-125SB",
                    "Model Wadah Tabung : E7252X",
                    "Nomor Seri : SN-UNIT-2",
                ],
            )
            ref2 = {
                "general": {},
                "equipment": [
                    {"nomor_seri_unit": "SN-UNIT-2", "tipe_tabung": "D125-SB"}
                ],
            }
            res2 = analyze(str(pdf_housing_only), "radiation_exposure_upload", ref2)
            by2 = {r["field"]: r for r in res2["rows"]}
            self.assertEqual(by2["Alat 1: Tipe tabung"]["observed"], "D-125SB")
            self.assertEqual(by2["Alat 1: Tipe tabung"]["status"], "MATCH")

            ref3 = {
                "general": {},
                "equipment": [
                    {"nomor_seri_unit": "SN-UNIT-2", "tipe_tabung": "E7252"}
                ],
            }
            res3 = analyze(str(pdf_housing_only), "radiation_exposure_upload", ref3)
            by3 = {r["field"]: r for r in res3["rows"]}
            self.assertEqual(by3["Alat 1: Tipe tabung"]["status"], "MISMATCH")

    def test_brand_candidate_guard_rejects_model_codes_and_distributors(self):
        text = (
            "Data Pengalih\n"
            "Nama Pengalih : PT. Distributor Contoh\n"
            "Alamat Pengalih : Jl. Raya No. 1\n"
            "Data Pesawat\n"
            "Nama Pabrik : MerkPabrik\n"
            "Merek Alternatif : 3M\n"
            "Model Wadah Tabung : E7252X\n"
        )
        self.assertTrue(_is_invalid_brand_candidate("E7252X", text))
        self.assertTrue(_is_invalid_brand_candidate("D125-SB", text))
        self.assertTrue(_is_invalid_brand_candidate("PT. Distributor Contoh", text))
        self.assertFalse(_is_invalid_brand_candidate("Canon", text))
        self.assertFalse(_is_invalid_brand_candidate("GE", text))
        self.assertFalse(_is_invalid_brand_candidate("Fujifilm", text))
        self.assertFalse(_is_invalid_brand_candidate("3M", text))
        self.assertFalse(_is_invalid_brand_candidate("MerkPabrik", text))

    def test_exposure_strips_vendor_footer_address_in_deterministic_and_llm_paths(self):
        from app.exposure_hybrid import enrich_exposure_rows
        from src.extraction.supplementary_matching import analyze

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "vendor_footer_exposure.pdf"
            _make_pdf(
                pdf_path,
                [
                    "PT. CONTOH VENDOR",
                    "Jl. Vendor Raya No. 20-A, Jakarta 10130 • T. +62-21-555 12 34 • F. +62-21-555 5678 • E. sales@vendor.co.id",
                    "BERITA ACARA PENGUKURAN PAPARAN RADIASI",
                    "Tempat : RS Harapan Contoh",
                    "Nama Pabrik : BrandUnit",
                    "Merk Tabung : BrandTube",
                ],
            )
            ref = {
                "general": {
                    "nama_fasilitas": "Rumah Sakit Harapan Contoh",
                    "alamat_proyek": "Jl. Rumah Sakit No. 1, Kota Contoh",
                },
                "equipment": [{"merk_unit": "BrandUnit", "merk_tabung": "BrandUnit"}],
            }
            res = analyze(str(pdf_path), "radiation_exposure_upload", ref)
            by_field = {r["field"]: r for r in res["rows"]}
            # Vendor footer must never leak through supplementary_matching._address().
            self.assertNotIn("vendor.co.id", str(by_field["Alamat Fasilitas"].get("observed") or ""))

            # Even if a caller/prior stage passed a vendor footer address row, enrich_exposure_rows strips it.
            raw = {
                "rows": [
                    {
                        "field": "Alamat Fasilitas",
                        "expected": "Jl. Rumah Sakit No. 1, Kota Contoh",
                        "observed": "Jl. Vendor Raya No. 20-A, Jakarta 10130 • T. +62-21-555 12 34 • E. sales@vendor.co.id",
                        "status": "MISMATCH",
                        "score": 5.9,
                        "page": 1,
                        "quote": "Jl. Vendor Raya No. 20-A",
                        "reason": "Berbeda",
                        "evidence": [{"page": 1, "quote": "Jl. Vendor Raya No. 20-A"}],
                    }
                ]
            }
            llm_vendor = [
                {
                    "page": 1,
                    "quote": "Jl. Vendor Raya No. 20-A, Jakarta 10130 • T. +62-21-555 12 34 • E. sales@vendor.co.id",
                    "facility_name": "RS Harapan Contoh",
                    "facility_address": "Jl. Vendor Raya No. 20-A, Jakarta 10130 • T. +62-21-555 12 34 • E. sales@vendor.co.id",
                }
            ]
            with patch("app.exposure_hybrid.llm.request_records", return_value=llm_vendor):
                enriched, _ = enrich_exposure_rows(
                    {"id": "doc-vf", "category": "paparan"}, ref, str(pdf_path), raw
                )
            addr_row = next(r for r in enriched["rows"] if r["field"] == "Alamat Fasilitas")
            self.assertEqual(addr_row["observed"], "—")
            self.assertEqual(addr_row["status"], "REVIEW")
            self.assertIsNone(addr_row["score"])
            self.assertEqual(addr_row["evidence"], [])

    def test_supplementary_prefers_explicit_tube_brand_over_unit_nama_pabrik(self):
        from src.extraction.supplementary_matching import analyze

        with tempfile.TemporaryDirectory() as tmp:
            pdf_both = Path(tmp) / "both_labels.pdf"
            _make_pdf(
                pdf_both,
                [
                    "BERITA ACARA PENGUKURAN PAPARAN RADIASI",
                    "A. Spesifikasi Pesawat Sinar-X",
                    "Nama Pabrik : AlphaCorp",
                    "Tipe : MODEL-A",
                    "Tabung Sinar X",
                    "Merk Tabung : ZetaLabs",
                    "Model Tabung : T-100",
                ],
            )
            ref = {
                "general": {},
                "equipment": [{"merk_unit": "AlphaCorp", "merk_tabung": "AlphaCorp"}],
            }
            res_both = analyze(str(pdf_both), "radiation_exposure_upload", ref)
            by_both = {r["field"]: r for r in res_both["rows"]}
            self.assertEqual(by_both["Alat 1: Merek tabung"]["observed"], "ZetaLabs")
            self.assertEqual(by_both["Alat 1: Merek tabung"]["status"], "MISMATCH")

            # Fallback Nama Pabrik still works when it sits inside an explicit tube section
            # and there is no explicit Merk Tabung label.
            pdf_tube_factory = Path(tmp) / "tube_factory_only.pdf"
            _make_pdf(
                pdf_tube_factory,
                [
                    "BERITA ACARA PENGUKURAN PAPARAN RADIASI",
                    "A. Spesifikasi Pesawat Sinar-X",
                    "Nama Pabrik : AlphaCorp",
                    "Tabung Sinar X",
                    "Nama Pabrik : TubeOnlyOEM",
                    "Model Tabung : T-200",
                ],
            )
            ref2 = {"general": {}, "equipment": [{"merk_tabung": "TubeOnlyOEM"}]}
            res_tf = analyze(str(pdf_tube_factory), "radiation_exposure_upload", ref2)
            by_tf = {r["field"]: r for r in res_tf["rows"]}
            self.assertEqual(by_tf["Alat 1: Merek tabung"]["observed"], "TubeOnlyOEM")
            self.assertEqual(by_tf["Alat 1: Merek tabung"]["status"], "MATCH")

    def test_alphabetic_variant_suffix_is_bidirectional_for_multi_word_models(self):
        from app.exposure_hybrid import evaluate_exposure_field, has_alphabetic_variant_suffix

        self.assertEqual(has_alphabetic_variant_suffix("Radspeed Pro", "RADspeedProMC"), "MC")
        st_add, sc_add, note_add = evaluate_exposure_field("tipe_unit", "Radspeed Pro", "RADspeedProMC")
        self.assertEqual(st_add, "REVIEW")
        self.assertGreater(sc_add, 85.0)
        self.assertIn("tambahan varian 'MC'", note_add)

        self.assertEqual(has_alphabetic_variant_suffix("PHOT-X II S 505 WK", "PHOT X IIS 505"), "WK")
        st_miss, sc_miss, note_miss = evaluate_exposure_field("tipe_unit", "PHOT-X II S 505 WK", "PHOT X IIS 505")
        self.assertEqual(st_miss, "REVIEW")
        self.assertAlmostEqual(sc_miss, 91.7, places=1)
        self.assertIn("tidak mencantumkan akhiran varian 'WK'", note_miss)

        # Short single-token codes must stay strict (MISMATCH for tipe_unit).
        self.assertIsNone(has_alphabetic_variant_suffix("E7894", "E7894X"))
        st_short, _, _ = evaluate_exposure_field("tipe_unit", "E7894", "E7894X")
        self.assertEqual(st_short, "MISMATCH")
        # Numeric/non-suffix model differences stay MISMATCH.
        self.assertIsNone(has_alphabetic_variant_suffix("DR-XD 1000", "DR-XD 2000"))
        self.assertEqual(evaluate_exposure_field("tipe_unit", "DR-XD 1000", "DR-XD 2000")[0], "MISMATCH")
        # Exact normalized match stays MATCH.
        self.assertIsNone(has_alphabetic_variant_suffix("BrandA Model X", "BrandA Model X"))
        self.assertEqual(evaluate_exposure_field("tipe_unit", "BrandA Model X", "BrandA Model X")[0], "MATCH")


if __name__ == "__main__":
    unittest.main()
