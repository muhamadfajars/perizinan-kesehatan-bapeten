"""Upload classification must distinguish title evidence from misleading hints."""

import io
import unittest
from unittest.mock import patch

import pymupdf
from PIL import Image
from docx import Document
from app.classifier import classify_document, classify_by_content
from app.classification_reader import extract_document_text


class ClassificationRobustnessTests(unittest.TestCase):
    def test_personnel_subtype_follows_explicit_title_not_filename(self):
        with patch("app.classifier.extract_document_text", return_value="SURAT KETERANGAN KERJA"):
            result = classify_document("Sertifikat Pelatihan PPR.pdf", b"pdf")
        self.assertEqual(result["category"], "personel")
        self.assertEqual(result["subtype"], "Surat Penugasan / Keterangan Kerja")
        with patch("app.classifier.extract_document_text", return_value="SURAT KETERANGAN KERJA"):
            result2 = classify_document("Pengangkatan karyawan PPR.pdf", b"pdf")
        self.assertEqual(result2["category"], "personel")
        self.assertEqual(result2["subtype"], "Surat Penugasan / Keterangan Kerja")

    def test_training_certificate_is_not_its_management_course(self):
        text = "SERTIFIKAT KOMPETENSI\nTelah lulus uji kompetensi PPR\fDAFTAR UNIT KOMPETENSI\nSISTEM MANAJEMEN"
        self.assertEqual(classify_by_content(text)[:2], ("personel", "Sertifikat Kompetensi PPR"))
        self.assertIsNone(classify_by_content(text.split("\f")[1])[0])

    def test_same_page_training_and_work_permit_is_ambiguous(self):
        self.assertIsNone(
            classify_by_content(
                "SERTIFIKAT KOMPETENSI\nTelah mengikuti uji kompetensi PPR\nIzin Bekerja Petugas Fasilitas Radiasi"
            )[0]
        )

    def test_ocr_uses_installed_configured_languages_and_retries_sparse_text(self):
        from app.classification_reader import ocr

        with (
            patch.dict("os.environ", {"BAPETEN_TESS_LANG": "ind+eng"}),
            patch(
                "app.classification_reader.pytesseract.get_languages", return_value=["eng", "ind"]
            ),
            patch(
                "app.classification_reader.pytesseract.image_to_string",
                side_effect=["", "SURAT IZIN BEKERJA PETUGAS"],
            ) as recognize,
        ):
            self.assertIn("IZIN BEKERJA", ocr(Image.new("RGB", (20, 20))))
        self.assertEqual(recognize.call_count, 2)
        self.assertEqual(recognize.call_args_list[0].kwargs["lang"], "ind+eng")
        self.assertEqual(recognize.call_args.kwargs["config"], "--psm 11")

    def test_english_radiation_survey_title(self):
        self.assertEqual(
            classify_by_content(
                "Thermo Scientific Portable XRF Analyzers\nDXL Radiation Survey Certificate"
            )[0],
            "paparan",
        )

    def test_misleading_filename_cannot_override_content(self):
        with patch(
            "app.classifier.extract_document_text", return_value="SISTEM MANAJEMEN KESELAMATAN"
        ) as read:
            result = classify_document("Program Proteksi.pdf", b"pdf")
        read.assert_called_once()
        self.assertEqual(result["category"], "unknown")

    def test_filename_hint_is_explicitly_unverified_when_content_has_no_title(self):
        with patch(
            "app.classifier.extract_document_text", return_value="Tidak ada judul yang dikenali"
        ):
            result = classify_document("Program Proteksi.pdf", b"pdf")
        self.assertEqual(result["layer"], 1)
        self.assertLess(result["confidence"], 0.9)
        self.assertIn("belum terkonfirmasi", result["reason"])

    def test_read_failure_does_not_trust_filename(self):
        result = classify_document("Program Proteksi.pdf", b"broken pdf")
        self.assertEqual(result["category"], "unknown")

    def test_form_references_do_not_compete_with_its_title(self):
        text = "FORMULIR PERMOHONAN\nNomor Registrasi: 123\nLingkup Kegiatan: Analisis\nInstansi: Klinik ABC\nPROGRAM PROTEKSI RADIASI\nSISTEM MANAJEMEN"
        self.assertEqual(classify_by_content(text)[0], "formulir")

    def test_cover_precedes_later_reference_headings(self):
        self.assertEqual(
            classify_by_content("PROGRAM PROTEKSI RADIASI\fSISTEM MANAJEMEN")[0], "proteksi"
        )
        self.assertIsNone(classify_by_content("PROGRAM PROTEKSI RADIASI\nSISTEM MANAJEMEN")[0])

    def test_bundle_of_personnel_types_requires_manual_choice(self):
        result = classify_by_content(
            "Izin Bekerja Petugas Fasilitas Radiasi\fSertifikat Kompetensi Petugas Proteksi Radiasi"
        )
        self.assertIsNone(result[0])
        self.assertIn("Beberapa jenis", result[2])

    def test_toc_and_body_mentions_are_not_titles(self):
        for text in (
            "DAFTAR ISI\nSistem Manajemen ..... 12",
            "2.1 SISTEM MANAJEMEN",
            "Mengacu pada PROGRAM PROTEKSI RADIASI yang berlaku",
        ):
            self.assertIsNone(classify_by_content(text)[0], text)

    def test_docx_table_cover_and_split_runs_are_read(self):
        doc = Document()
        cell = doc.add_table(rows=1, cols=1).cell(0, 0)
        paragraph = cell.paragraphs[0]
        paragraph.add_run("SISTEM MANA")
        paragraph.add_run("JEMEN KESELAMATAN")
        output = io.BytesIO()
        doc.save(output)
        text = extract_document_text("document.docx", output.getvalue())
        self.assertEqual(classify_by_content(text)[0], "manajemen")

    def test_native_header_does_not_hide_scan_on_later_page(self):
        doc = pymupdf.open()
        for _ in range(4):
            page = doc.new_page()
            page.insert_text((30, 30), "Header Instansi " * 12)
        png = io.BytesIO()
        Image.new("RGB", (400, 500), "white").save(png, format="PNG")
        page.insert_image(pymupdf.Rect(30, 80, 500, 750), stream=png.getvalue())
        with patch(
            "app.classification_reader.ocr", return_value="PROGRAM PROTEKSI RADIASI"
        ) as read:
            text = extract_document_text("scan.pdf", doc.tobytes())
        self.assertEqual(read.call_count, 1)
        self.assertEqual(classify_by_content(text)[0], "proteksi")
        doc.close()

    def test_ocr_is_bounded_and_tiff_supported(self):
        doc = pymupdf.open()
        for _ in range(12):
            doc.new_page()
        with patch("app.classification_reader.ocr", return_value="SCAN") as read:
            text = extract_document_text("scan.pdf", doc.tobytes())
        self.assertEqual(read.call_count, 3)
        self.assertEqual(len(text.split("\f")), 6)
        doc.close()

    def test_english_dose_rate_combined_report_and_equipment_calibration(self):
        self.assertEqual(
            classify_by_content(
                "Test Report\nTesting Type: Commission Test\nItem Name: Radiation protection detection"
            )[0],
            "paparan",
        )
        self.assertEqual(
            classify_by_content(
                "LAPORAN HASIL UJI PAPARAN RADIASI, DAN UJI FUNGSI/ UJI KOMISIONING PESAWAT SINAR-X"
            )[0],
            "fungsi",
        )
        self.assertIsNone(
            classify_by_content(
                "Untuk melampirkan sertifikat kalibrasi alat ukur, lihat bab 5."
            )[0]
        )
        image = io.BytesIO()
        Image.new("RGB", (10, 10)).save(image, format="TIFF")
        with patch("app.classification_reader.ocr", return_value="SURAT IZIN BEKERJA PETUGAS"):
            self.assertEqual(
                classify_by_content(extract_document_text("scan.tiff", image.getvalue()))[0],
                "personel",
            )

    def test_dosimetry_lhu_overrides_weak_lhu_hint_and_structural_fallback(self):
        lhu_text = (
            "LABORATORIUM TEKNOLOGI RADIASI\n"
            "Perihal : Laporan Hasil Uji\n"
            "LAPORAN HASIL UJI\n"
            "PEMANTAUAN DOSIS PERORANGAN DENGAN LENCANA TLD\n"
            "Periode Pemakaian : Februari - April 2026\n"
        )
        with patch("app.classifier.extract_document_text", return_value=lhu_text):
            res = classify_document("LHU 292932.pdf", b"pdf")
        self.assertEqual(
            (res["category"], res["subtype"], res["layer"]),
            ("personel", "Evaluasi Dosis / Zero Check", 2),
        )
        self.assertEqual(
            classify_by_content(
                "No. Urut | No. Lencana | Nama | Hp(10) | Hp(0,07)\n"
                "Periode Pemakaian : Mei - Juli 2026\nElemen TLD dibaca dengan TLD reader"
            )[:2],
            ("personel", "Evaluasi Dosis / Zero Check"),
        )
        # Statutory dose-limit citations mentioning Hp(10) and TLD without badge report fields stay None.
        self.assertIsNone(
            classify_by_content(
                "Berdasarkan PERKA BAPETEN No. 4/2013, NBD untuk Hp(10): 20 mSv/tahun untuk pemakai TLD."
            )[0]
        )

    def test_combined_exposure_and_functional_report_detects_extra_categories(self):
        combined = (
            "LAPORAN HASIL UJI PAPARAN RADIASI, DAN UJI FUNGSI/ UJI KOMISIONING\n"
            "PESAWAT SINAR-X FLUORESENSI (XRF)\n"
        )
        with patch("app.classifier.extract_document_text", return_value=combined):
            res = classify_document("20260911103436-1536367 Uji.pdf", b"pdf")
        self.assertEqual(res["category"], "fungsi")
        self.assertEqual(res["extra_categories"], [{"category": "paparan", "subtype": None}])

        with patch(
            "app.classifier.extract_document_text",
            return_value="Test Report\nTesting Type: Commission Test\nItem Name: Radiation protection detection",
        ):
            single_exp = classify_document("report.pdf", b"pdf")
        self.assertEqual(single_exp["category"], "paparan")
        self.assertEqual(single_exp["extra_categories"], [])

    def test_bundled_personnel_subtypes_across_pages_detects_extra_categories(self):
        bundled_text = "\f".join(
            [
                "BADAN PENGAWAS TENAGA NUKLIR\nIzin Bekerja Petugas Fasilitas Radiasi dan Zat Radioaktif\nNama / Name\nShafira Rafa Maulida",
                "Izin Bekerja hanya dapat digunakan di 1 fasilitas radiasi",
                "Sertifikat Kompetensi Petugas Proteksi Radiasi\nNomor Sertifikat: 468442.120.10.240626\nNama/Name: Shafira Rafa Maulida",
                "Klasifikasi: PPR Analisis\nNilai Ujian",
            ]
        )
        with patch("app.classifier.extract_document_text", return_value=bundled_text):
            res = classify_document(
                "20260831154014-SHAFIRA RAFA MAULIDA_SERTIF & SIB PPR.pdf", b"pdf"
            )
        self.assertEqual(res["category"], "personel")
        self.assertEqual(res["subtype"], "Surat Izin Bekerja (SIB)")
        self.assertEqual(
            res["extra_categories"],
            [{"category": "personel", "subtype": "Sertifikat Kompetensi PPR"}],
        )

        # Ambiguous multi-category filename must STILL remain unknown when content supports only one category.
        with patch("app.classifier.extract_document_text", return_value="PROGRAM PROTEKSI RADIASI"):
            single_only = classify_document("program proteksi dan spesifikasi alat.pdf", b"pdf")
        self.assertEqual(single_only["category"], "unknown")

    def test_adaptive_header_ocr_detects_second_document_after_page_3(self):
        scan_doc = pymupdf.open()
        for _ in range(6):
            scan_doc.new_page()

        def fake_ocr(image):
            idx = fake_ocr.count
            fake_ocr.count += 1
            if idx == 3:
                return "UJI PAPARAN RADIASI"
            return "HASIL UJI FUNGSI PESAWAT SINAR-X"

        fake_ocr.count = 0
        with patch("app.classification_reader.ocr", side_effect=fake_ocr):
            res = classify_document("scan_6pages.pdf", scan_doc.tobytes())
        scan_doc.close()
        self.assertEqual(fake_ocr.count, 6)
        self.assertEqual(res["category"], "fungsi")
        self.assertEqual(res["extra_categories"], [{"category": "paparan", "subtype": None}])

        # Long-form cover page on a 6-page scanned PDF skips bonus header OCR beyond budget=3.
        prot_doc = pymupdf.open()
        for _ in range(6):
            prot_doc.new_page()
        with patch(
            "app.classification_reader.ocr",
            return_value="PROGRAM PROTEKSI RADIASI",
        ) as prot_ocr:
            prot_res = classify_document("ppr_scan.pdf", prot_doc.tobytes())
        prot_doc.close()
        self.assertEqual(prot_ocr.call_count, 3)
        self.assertEqual(prot_res["category"], "proteksi")

    def test_post_analysis_bundle_warning_flags_unselected_category_only(self):
        from app.classifier import audit_unselected_bundle_warnings

        doc = {
            "id": "doc-bundle-1",
            "filename": "gabungan_p12.pdf",
            "category": "fungsi",
            "subtype": None,
            "extra_categories": [],
        }
        pages = [
            (1, "LAPORAN UJI FUNGSI PESAWAT SINAR-X"),
            (12, "PENGUKURAN PAPARAN RADIASI\nNilai Batas"),
        ]
        warn_missing = audit_unselected_bundle_warnings(doc, pages)
        self.assertEqual(len(warn_missing), 1)
        self.assertIn("Uji Paparan Radiasi", warn_missing[0])
        self.assertIn("hal. 12", warn_missing[0])

        doc_selected = {**doc, "extra_categories": [{"category": "paparan", "subtype": None}]}
        self.assertEqual(audit_unselected_bundle_warnings(doc_selected, pages), [])

        # Personnel bundle warns only on distinct unselected personnel subtype.
        doc_personel = {
            "id": "doc-pers-1",
            "filename": "bundel_personel.pdf",
            "category": "personel",
            "subtype": "Surat Izin Bekerja (SIB)",
            "extra_categories": [],
        }
        pers_pages = [
            (1, "Izin Bekerja Petugas Fasilitas Radiasi"),
            (5, "Sertifikat Kompetensi Petugas Proteksi Radiasi"),
        ]
        warn_pers = audit_unselected_bundle_warnings(doc_personel, pers_pages)
        self.assertEqual(len(warn_pers), 1)
        self.assertIn("Sertifikat Kompetensi PPR", warn_pers[0])
        self.assertIn("hal. 5", warn_pers[0])

        # Virtual extra documents do not duplicate warnings.
        self.assertEqual(
            audit_unselected_bundle_warnings({**doc_personel, "_virtual_extra": True}, pers_pages),
            [],
        )

    def test_bundled_exposure_reports_with_form_prefixes_and_filename_align(self):
        pdf = pymupdf.open()
        pdf.new_page().insert_text((50, 50), "Data Instansi: Klinik Contoh\nAlamat: Jl. Merdeka No. 1")
        pdf.new_page().insert_text(
            (50, 50),
            "FORMULIR PENGUKURAN PAPARAN\nRADIASI DAN KEBOCORAN TABUNG\nHasil Uji",
        )
        res = classify_document("LHU Pengukuran Paparan Radiasi +Uji Fungsi Contoh.pdf", pdf.tobytes())
        pdf.close()
        self.assertIn(res["category"], ("paparan", "kebocoran", "fungsi"))
        all_cats = {res["category"], *(e["category"] for e in res.get("extra_categories") or [])}
        self.assertEqual(all_cats, {"paparan", "kebocoran", "fungsi"})

        txt_thc = "Lembar Hasil Uji Paparan Radiasi dan Uji Kebocoran Wadah Tabung\nInstansi: RS Contoh"
        c_cat, _, _, c_extras = __import__(
            "app.classifier", fromlist=["detect_content_categories"]
        ).detect_content_categories(txt_thc)
        self.assertIn(c_cat, ("paparan", "kebocoran"))
        self.assertEqual({c_cat, *(e["category"] for e in c_extras)}, {"paparan", "kebocoran"})

    def test_tight_ocr_exposure_and_roman_numeral_leakage_bundle(self):
        from app.classifier import classify_by_content, detect_content_categories

        bundled_tight = (
            "PENGUKURANPAPARANRADIASI\n"
            "Instansi: RS Contoh\n"
            "\f"
            "V.HASILPENGUKURANKEBOCORANTABUNG @+62 212223 5868\n"
            "Resume : Pengukuran kebocoran tabung dibawah batas maksimal"
        )
        cat, _, _, extras = detect_content_categories(bundled_tight)
        self.assertEqual(cat, "paparan")
        self.assertEqual(extras, [{"category": "kebocoran", "subtype": None}])

        # Negative guards: proteksi docs and TOC lines with 1-3 digit page numbers must not trigger kebocoran.
        p_cat, _, _, p_extras = detect_content_categories(
            "PROGRAM PROTEKSI RADIASI\nBab IV Pengukuran kebocoran tabung dilakukan berkala"
        )
        self.assertEqual(p_cat, "proteksi")
        self.assertEqual(p_extras, [])

        toc_cat, _, toc_reason = classify_by_content("Pengukuran Kebocoran Tabung 12")
        self.assertIsNone(toc_cat)
        self.assertIsNone(toc_reason)

    def test_bundled_page2_dual_headings_beyond_400_chars_aligns_with_filename(self):
        page1 = "PEN PAPARAN RADIASI\nI. DATA INSTANSI\n1. Nama Instansi : RS Contoh"
        filler = "Hasil pengukuran titik A sampai F dalam batas aman sesuai ketentuan.\n" * 8
        page2 = (
            "V. HASIL PENGUKURAN KEBOCORAN TABUNG Lk\n"
            + filler
            + "VI. HASIL PENGUKURAN PAPARAN RADIASI\nFaktor eksposi: 120 kV"
        )
        bundled_text = f"{page1}\f{page2}"
        with patch("app.classifier.extract_document_text", return_value=bundled_text):
            res = classify_document("UPAR XRAY.pdf", b"pdf")
        self.assertEqual(res["category"], "paparan")
        self.assertEqual(res["extra_categories"], [{"category": "kebocoran", "subtype": None}])
