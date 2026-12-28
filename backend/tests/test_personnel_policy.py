"""Conditional personnel fields and grouping must preserve source ownership."""

import unittest
from datetime import date

from app.personnel_policy import conditional_rows, group_sections


class PersonnelPolicyTests(unittest.TestCase):
    def test_duplicate_form_names_do_not_link_automatically(self):
        rows = self.evaluate(
            "Budi Santoso", people=[{"nama": "Budi Santoso"}, {"nama": "Budi Santoso"}]
        )
        self.assertEqual(rows[0]["status"], "REVIEW")
        self.assertNotIn("person_id", rows[0]["detail"])

    def test_same_person_with_distinct_roles_links_and_picks_matching_role(self):
        people = [
            {"npr": "470096", "nama": "Siti Azizah", "keahlian_klasifikasi": "Radiografer"},
            {"npr": "352403", "nama": "Siti Azizah", "keahlian_klasifikasi": "PPR Medik Tk. 2"},
        ]
        original = [
            {
                "field": "Nama Petugas",
                "expected": "Siti Azizah",
                "observed": "Siti Azizah",
                "status": "MATCH",
                "score": 100,
            },
            {
                "field": "Profesi / Keahlian",
                "expected": "PPR Medik Tk. 2",
                "observed": "PPR Medik Tk. 2",
                "status": "MATCH",
                "score": 100,
            },
        ]
        rows = self.evaluate(
            "Siti Azizah\nPPR Medik Tk. 2\nBerlaku sampai 10 Desember 2028",
            original=original,
            kind="SIB",
            people=people,
        )
        fields = {r["field"]: r for r in rows}
        self.assertEqual(fields["Nama"]["status"], "MATCH")
        self.assertEqual(fields["Nama"]["detail"]["person_id"], "sitiazizah")
        self.assertEqual(fields["Profesi / Keahlian"]["expected"], "PPR Medik Tk. 2")
        self.assertEqual(fields["Profesi / Keahlian"]["status"], "MATCH")

        from app.personnel_semantic import _unique_candidate_person

        matched, via_initial = _unique_candidate_person("Siti Azizah", people)
        self.assertIsNotNone(matched)
        self.assertFalse(via_initial)

    def evaluate(self, text, *, original=None, kind="COMPETENCE", people=None):
        people = (
            people if people is not None else [{"nama": "Budi Santoso", "keahlian": "Operator"}]
        )
        original = (
            original
            if original is not None
            else [
                {
                    "field": "Nama Petugas",
                    "expected": "Budi Santoso",
                    "observed": "Budi Santoso",
                    "status": "MATCH",
                    "score": 100,
                }
            ]
        )
        parsed = {
            "text": text,
            "document_type": kind,
            "pages": [{"page": 3, "native_text": text, "ocr": []}],
        }
        doc = {"id": "doc1", "filename": "sertifikat.pdf", "subtype": "Sertifikat Kompetensi PPR"}
        return conditional_rows(
            parsed, original, {"personnel": people}, doc, today=date(2026, 11, 12)
        )

    def test_only_name_mandatory_no_document_number_or_invented_expiry(self):
        rows = self.evaluate(
            "Sertifikat Budi Santoso\nNomor: ABC-123\nTanggal pelatihan 20 November 2027"
        )
        fields = {r["field"]: r for r in rows}
        self.assertEqual(set(fields), {"Nama"})
        self.assertEqual(fields["Nama"]["status"], "MATCH")
        self.assertEqual(fields["Nama"]["detail"]["pages"], [3])

    def test_permit_requires_role_and_expiry_even_when_not_read(self):
        rows = self.evaluate("Nama / Name: Budi Santoso", kind="SIB")
        fields = {r["field"]: r for r in rows}
        self.assertEqual(set(fields), {"Nama", "Profesi / Keahlian", "Masa Berlaku"})
        self.assertEqual(fields["Profesi / Keahlian"]["status"], "REVIEW")
        self.assertEqual(fields["Masa Berlaku"]["status"], "REVIEW")

    def test_dose_does_not_compare_profession(self):
        rows = self.evaluate(
            "Budi Santoso\nProfesi: Operator\nPeriode pemakaian Januari - Maret 2027", kind="DOSE"
        )
        self.assertNotIn("Profesi / Keahlian", [r["field"] for r in rows])

    def test_dose_uses_usage_period_instead_of_expiry(self):
        rows = self.evaluate(
            "Budi Santoso\nPeriode pemakaian September 2026 - Februari 2027",
            kind="DOSE",
        )
        fields = {r["field"]: r for r in rows}
        self.assertIn("Periode Pemakaian", fields)
        self.assertNotIn("Masa Berlaku", fields)
        self.assertEqual(fields["Periode Pemakaian"]["status"], "INFO")
        self.assertEqual(fields["Periode Pemakaian"]["detail"]["pages"], [3])

    def test_period_label_never_returns_dose_column_or_empty_label(self):
        for text, expected in (
            (
                "Hp(0,07)\nPeriode pemakaian :\nSeptember - November 2026\nDivisi : -",
                "September - November 2026",
            ),
            ("Periode penggunaan:\n01/02/2026\n-\n28/02/2026", "01/02/2026 - 28/02/2026"),
            (
                "Periode pemakaian :\nDivisi: -\nTanggal pelayanan 01/02/2026",
                "Belum ditemukan dalam teks terbaca",
            ),
            ("Periode pemakaian: 31/02/2026 - 01/03/2026", "Belum ditemukan dalam teks terbaca"),
            (
                "Tanggal Pelayanan\n23 April - 05 Mei 2026\nPeriode pemakaian :\nDivisi : -",
                "Belum ditemukan dalam teks terbaca",
            ),
        ):
            rows = self.evaluate(text, kind="DOSE")
            row = next(r for r in rows if r["field"] == "Periode Pemakaian")
            self.assertEqual(row["observed"], expected)
            self.assertEqual(row["status"], "REVIEW" if expected.startswith("Belum") else "INFO")

    def test_multi_page_dose_period_handles_skewed_line_above_label(self):
        parsed = {
            "text": "",
            "document_type": "DOSE",
            "pages": [
                {
                    "page": 1,
                    "native_text": "Nama Pekerja Radiasi\nShafira Rafa Maulida\nPeriode pemakaian :\nMei - Juli 2026\nDivisi : -",
                    "ocr": [],
                },
                {
                    "page": 2,
                    "native_text": "Nama Pekerja Radiasi\nHp(0,07)\nAgustus - Oktober 2026\nPeriode pemakaian :\nDivisi : -\nShafira Rafa Maulida",
                    "ocr": [],
                },
            ],
        }
        original = [
            {
                "field": "Nama Petugas",
                "expected": "Shafira Rafa Maulida",
                "observed": "Shafira Rafa Maulida",
                "status": "MATCH",
                "score": 100,
            }
        ]
        doc = {"id": "doc_dose", "filename": "evaluasi_dosis.pdf", "subtype": "Evaluasi Dosis / Zero Check"}
        rows = conditional_rows(
            parsed,
            original,
            {"personnel": [{"nama": "Shafira Rafa Maulida", "keahlian": "PPR"}]},
            doc,
            today=date(2026, 11, 16),
        )
        period = next(r for r in rows if r["field"] == "Periode Pemakaian")
        self.assertEqual(period["observed"], "Mei - Juli 2026; Agustus - Oktober 2026")
        self.assertEqual(period["status"], "INFO")
        self.assertEqual(period["detail"]["pages"], [1, 2])

    def test_dose_usage_period_skips_intervening_divisi_line(self):
        parsed = {
            "document_type": "DOSE",
            "pages": [
                {
                    "page": 1,
                    "native_text": "LAPORAN HASIL UJI ZERO CHECK\nPeriode pemakaian :\nDivisi : -\nOktober - Desember 2026\nNama Pekerja Radiasi",
                }
            ],
        }
        doc = {"id": "doc_dose_div", "filename": "zc.pdf", "subtype": "Evaluasi Dosis / Zero Check"}
        rows = conditional_rows(
            parsed,
            [],
            {"personnel": [{"nama": "Fani Priyo Kurniawan", "keahlian": "Operator"}]},
            doc,
            today=date(2026, 11, 30),
        )
        period = next(r for r in rows if r["field"] == "Periode Pemakaian")
        self.assertEqual(period["observed"], "Oktober - Desember 2026")
        self.assertEqual(period["status"], "INFO")

    def test_name_without_actual_source_cannot_match_or_group(self):
        rows = self.evaluate("Sertifikat milik orang lain")
        self.assertEqual(rows[0]["status"], "REVIEW")
        self.assertNotIn("person_id", rows[0]["detail"])

    def test_no_form_name_is_review_even_if_no_original_name_row(self):
        rows = self.evaluate("Sertifikat milik orang lain", original=[], people=[])
        self.assertEqual(rows[0]["field"], "Nama")
        self.assertEqual(rows[0]["status"], "REVIEW")

    def test_expiry_active_is_info_expired_or_ambiguous_is_review(self):
        for statement, status in (
            ("Berlaku sampai 19 Juli 2027", "INFO"),
            ("Berlaku sampai 19 Juli 2025", "REVIEW"),
            ("Masa berlaku: tanggal tidak terbaca", "REVIEW"),
            ("Berlaku sampai 19 Juli 2027\nBerlaku sampai 19 Juli 2028", "REVIEW"),
        ):
            with self.subTest(statement=statement):
                rows = self.evaluate("Budi Santoso\n" + statement)
                validity = next(r for r in rows if r["field"] == "Masa Berlaku")
                self.assertEqual(validity["status"], status)
                self.assertIsNone(validity["score"])
                self.assertEqual(validity["expected"], "—")
                self.assertEqual(validity["detail"]["pages"], [3])

    def test_role_with_evidence_is_compared_and_negation_is_review(self):
        for role, status in (("Operator", "MATCH"), ("Bukan Operator", "REVIEW")):
            original = [
                {
                    "field": "Nama Petugas",
                    "expected": "Budi Santoso",
                    "observed": "Budi Santoso",
                    "status": "MATCH",
                },
                {"field": "Keahlian", "observed": role},
            ]
            rows = self.evaluate("Budi Santoso\n" + role, original=original)
            self.assertEqual(rows[1]["status"], status)

    def test_personnel_does_not_emit_approval_row(self):
        for kind in ("SIB", "SIP", "ASSIGNMENT", "SPRINT", "WORK_LETTER", "COMPETENCE", "DOSE"):
            with self.subTest(kind=kind):
                rows = self.evaluate("Budi Santoso\nDisahkan oleh direktur", kind=kind)
                self.assertFalse(any(r["field"] == "Pengesahan" for r in rows))

    def test_grouping_keeps_file_ids_and_does_not_link_ambiguous_owner(self):
        rows = self.evaluate("Budi Santoso")
        sections = [
            {
                "id": "prot",
                "category": "proteksi",
                "name": "Program Proteksi Radiasi",
                "rows": [],
            },
            {
                "id": "a",
                "category": "personel",
                "name": "SIB",
                "rows": rows,
                "source_documents": [{"id": "doc1", "filename": "sib_budi.pdf"}],
            },
        ]
        rows2 = [{**r, "document_id": "doc2"} for r in rows]
        sections.append(
            {
                "id": "b",
                "category": "personel",
                "name": "Sertifikat",
                "rows": rows2,
                "source_documents": [{"id": "doc2", "filename": "serkom_budi.pdf"}],
            }
        )
        unknown_rows = [{**r, "document_id": "doc3"} for r in self.evaluate("Nama tidak terbaca")]
        unknown = {
            "id": "c",
            "category": "personel",
            "rows": unknown_rows,
            "source_documents": [{"id": "doc3", "filename": "scan_buram.pdf"}],
        }
        sections.append(unknown)
        sections.append({"id": "lbl", "category": "label", "name": "Label", "rows": []})

        groups = group_sections(sections)
        self.assertEqual([g["category"] for g in groups], ["proteksi", "personel", "label"])
        personel = groups[1]
        self.assertEqual(personel["name"], "Dokumen Personel · 3 Dokumen")
        self.assertEqual({r["document_id"] for r in personel["rows"]}, {"doc1", "doc2", "doc3"})
        self.assertEqual(
            [d["id"] for d in personel["source_documents"]],
            ["doc1", "doc2", "doc3"],
        )
        unknown_row = next(r for r in personel["rows"] if r["document_id"] == "doc3")
        self.assertEqual(unknown_row["status"], "REVIEW")
        self.assertNotIn("person_id", unknown_row["detail"])

    def test_shared_document_kept_unified_and_tagged_as_collective(self):
        rows_budi = self.evaluate(
            "Budi Santoso", people=[{"nama": "Budi Santoso", "keahlian": "PPR"}]
        )
        orig_rama = [
            {
                "field": "Nama Petugas",
                "expected": "Rama Chandra",
                "observed": "Rama Chandra",
                "status": "MATCH",
                "score": 100,
            }
        ]
        rows_rama = self.evaluate(
            "Rama Chandra",
            original=orig_rama,
            people=[{"nama": "Rama Chandra", "keahlian": "Operator"}],
        )
        shared_rows = [{**r, "document_id": "doc_shared"} for r in rows_budi] + [
            {**r, "document_id": "doc_shared"} for r in rows_rama
        ]
        sections = [
            {
                "id": "s1",
                "category": "personel",
                "name": "SIB",
                "rows": [{**r, "document_id": "doc_budi"} for r in rows_budi],
                "source_documents": [{"id": "doc_budi", "filename": "sib_budi.pdf"}],
            },
            {
                "id": "s2",
                "category": "personel",
                "name": "SK Kolektif",
                "rows": shared_rows,
                "source_documents": [{"id": "doc_shared", "filename": "sk_kolektif.pdf"}],
            },
            {
                "id": "s3",
                "category": "personel",
                "name": "Sertifikat",
                "rows": [{**r, "document_id": "doc_rama"} for r in rows_rama],
                "source_documents": [{"id": "doc_rama", "filename": "sertif_rama.pdf"}],
            },
        ]
        groups = group_sections(sections)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["name"], "Dokumen Personel · 3 Dokumen")
        self.assertEqual(
            {r["document_id"] for r in groups[0]["rows"]},
            {"doc_budi", "doc_shared", "doc_rama"},
        )
        shared_doc_rows = [r for r in groups[0]["rows"] if r["document_id"] == "doc_shared"]
        self.assertEqual(len(shared_doc_rows), len(shared_rows))
        shared_budi = next(
            r for r in shared_doc_rows if r["detail"].get("person_name") == "Budi Santoso"
        )
        self.assertTrue(shared_budi["detail"]["shared_document"])
        self.assertEqual(shared_budi["detail"]["co_owners"], ["Rama Chandra"])

    def test_expiry_prefers_clean_native_text_over_reordered_ocr_duplicate(self):
        native = "\n".join(
            [
                "Sertifikat Kompetensi Petugas Proteksi Radiasi",
                "Nomor Sertifikat/Certificate Number: 470683.120.10.140826",
                "Nama/Name : Budi Santoso",
                "LULUS/HAS PASSED",
                "Ujian Sertifikasi Kompetensi Petugas Proteksi Radiasi",
                "Berlaku sampai dengan/Valid until :",
                "13 Agustus 2031 / 13",
                "th August 2031",
                "Jakarta, 14 Agustus 2026 / 14",
                "th August 2026",
            ]
        )
        ocr = [
            {"text": "Sertifikat Kompetensi Petugas Proteksi Radiasi"},
            {"text": "Nama/Name : Budi Santoso"},
            {"text": "Berlaku sampai dengan/Valid until :"},
            {"text": "Jakarta, 14 Agustus 2026 / 14” August 2026"},
            {"text": "13 Agustus 2031 / 13\" August 2031"},
        ]
        parsed = {
            "text": native,
            "document_type": "COMPETENCE",
            "pages": [{"page": 1, "native_text": native, "ocr": ocr}],
        }
        original = [
            {
                "field": "Nama Petugas",
                "expected": "Budi Santoso",
                "observed": "Budi Santoso",
                "status": "MATCH",
                "score": 100,
            }
        ]
        doc = {"id": "doc_tte", "filename": "serkom_tte.pdf", "subtype": "Sertifikat Kompetensi PPR"}
        rows = conditional_rows(
            parsed,
            original,
            {"personnel": [{"nama": "Budi Santoso", "keahlian": "PPR"}]},
            doc,
            today=date(2026, 11, 18),
        )
        validity = next(r for r in rows if r["field"] == "Masa Berlaku")
        self.assertEqual(validity["observed"], "13 Agustus 2031")
        self.assertEqual(validity["status"], "INFO")

    def test_bundled_personnel_page_scoping_and_group_sections(self):
        from app.analysis.personnel import _scope_personnel_pages

        pages = [
            {
                "page": 1,
                "native_text": "Izin Bekerja Petugas Fasilitas Radiasi dan Zat Radioaktif\nNo. SIB 468442.120.20.240626\nNama: Shafira Rafa Maulida",
                "ocr": [],
            },
            {
                "page": 2,
                "native_text": "Izin Bekerja hanya dapat digunakan di 1 fasilitas radiasi",
                "ocr": [],
            },
            {
                "page": 3,
                "native_text": "Sertifikat Kompetensi Petugas Proteksi Radiasi\nNomor Sertifikat: 468442.120.10.240626\nNama: Shafira Rafa Maulida",
                "ocr": [],
            },
            {
                "page": 4,
                "native_text": "Tanggal Ujian: 11 - 12 Juni 2026\nNilai Ujian: 70",
                "ocr": [],
            },
        ]
        sib_pages = _scope_personnel_pages(pages, "Surat Izin Bekerja (SIB)")
        cert_pages = _scope_personnel_pages(pages, "Sertifikat Kompetensi PPR")
        self.assertEqual([p["page"] for p in sib_pages], [1, 2])
        self.assertEqual([p["page"] for p in cert_pages], [3, 4])

        # Bundled sections sharing the same document_id should not falsely flag co_owners for distinct subtypes.
        row_sib = {
            "id": "r1",
            "field": "Nama",
            "expected": "Shafira Rafa Maulida",
            "observed": "Shafira Rafa Maulida",
            "status": "MATCH",
            "detail": {"type": "personnel", "person_id": "p1", "person_name": "Shafira Rafa Maulida"},
        }
        row_cert = {
            "id": "r2",
            "field": "Nama",
            "expected": "Shafira Rafa Maulida",
            "observed": "Shafira Rafa Maulida",
            "status": "MATCH",
            "detail": {"type": "personnel", "person_id": "p1", "person_name": "Shafira Rafa Maulida"},
        }
        grouped = group_sections(
            [
                {
                    "id": "doc_bundle",
                    "category": "personel",
                    "name": "Dokumen Personel - SIB",
                    "document_id": "doc_bundle",
                    "source_documents": [{"id": "doc_bundle", "filename": "bundle.pdf"}],
                    "rows": [row_sib],
                },
                {
                    "id": "doc_bundle__personel__Sertifikat Kompetensi PPR",
                    "category": "personel",
                    "name": "Dokumen Personel - Sertifikat Kompetensi PPR",
                    "document_id": "doc_bundle",
                    "source_documents": [{"id": "doc_bundle", "filename": "bundle.pdf"}],
                    "rows": [row_cert],
                },
            ]
        )
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]["name"], "Dokumen Personel · 2 Dokumen")
        self.assertEqual(grouped[0]["rows"][0]["detail"]["source_label"], "SIB")
        self.assertEqual(
            grouped[0]["rows"][1]["detail"]["source_label"],
            "Sertifikat Kompetensi PPR",
        )
        self.assertFalse(grouped[0]["rows"][0]["detail"].get("shared_document"))

    def test_name_titles_and_collapsed_prefix_titles_score_98_match(self):
        from app.protection.matching import compare

        cases = [
            ("Mufri Yusra", "Mufri Yusra A.Md.Rad"),
            ("Dikna Ayudia Lantapa", "DIKNA AYUDIALANTAPA Amd.KeS"),
            ("Dr. dr. Iskandar Zakaria, Sp. Rad", "Dr.dr. ISKANDAR ZAKARIA, Sp.Rad (K)"),
            ("dr. Harkani, Sp.Rad", "Harkani"),
            ("dr. Denny Andrea, Sp.Rad", "Denny Andrea"),
        ]
        for expected, observed in cases:
            with self.subTest(expected=expected, observed=observed):
                status, score, _ = compare(expected, observed, "person_name")
                self.assertEqual(status, "MATCH")
                self.assertEqual(score, 98)

    def test_sip_practice_address_is_supporting_information_not_matched(self):
        rows = self.evaluate(
            "Budi Santoso\nRadiografer\nBerlaku sampai 19 Juli 2029\n"
            "Alamat Tempat Praktik : RSUD Contoh Jl. Merdeka No. 10\n",
            kind="SIP",
        )
        addr = next(r for r in rows if r["field"] == "Alamat Praktik")
        self.assertEqual(addr["status"], "INFO")
        self.assertEqual(addr["expected"], "—")
        self.assertIsNone(addr["score"])
        self.assertIn("RSUD Contoh", addr["observed"])

    def test_sip_practice_address_matches_application_project_address(self):
        from app.personnel_policy import conditional_rows

        app = {
            "general": {"alamat_proyek": "Jl. Merdeka No. 10, Kota Bandung, Jawa Barat 40111"},
            "personnel": [{"nama": "Budi Santoso", "keahlian": "Radiografer"}],
        }
        parsed = {
            "text": (
                "Budi Santoso\nRadiografer\nBerlaku sampai 19 Juli 2029\n"
                "Alamat Tempat Praktik : RSUD Contoh Jl. Merdeka No. 10, Kota Bandung\n"
            ),
            "pages": [
                {
                    "page": 1,
                    "native_text": (
                        "Budi Santoso\nRadiografer\nBerlaku sampai 19 Juli 2029\n"
                        "Alamat Tempat Praktik : RSUD Contoh Jl. Merdeka No. 10, Kota Bandung\n"
                    ),
                }
            ],
            "document_type": "SIP",
        }
        rows = conditional_rows(parsed, [], app, {"id": "sip_addr_1", "filename": "sip.pdf"})
        addr = next(r for r in rows if r["field"] == "Alamat Praktik")
        self.assertEqual(addr["status"], "MATCH")
        self.assertGreaterEqual(addr["score"], 85)
        self.assertEqual(addr["expected"], "Jl. Merdeka No. 10, Kota Bandung, Jawa Barat 40111")
        self.assertIn("Jl. Merdeka No. 10", addr["observed"])

    def test_rapidocr_rescue_updates_nested_document_pages_without_mutation(self):
        from unittest.mock import MagicMock, patch
        from app.analysis.personnel import _is_ocr_page, _rapidocr_rescue_personnel_pages

        nested = [{"name": "sk.pdf", "pages": [{"page": 1, "method": "OCR", "text": "garbled"}]}]
        self.assertTrue(_is_ocr_page(nested[0]))

        fake_page = MagicMock()
        fake_page.get_pixmap.return_value.tobytes.return_value = b"png"
        fake_doc = MagicMock()
        fake_doc.__enter__.return_value = [fake_page]
        fake_doc.__len__.return_value = 1

        with patch("fitz.open", return_value=fake_doc), patch(
            "app.ocr_fallback.run_rapidocr_png", return_value="Clean RapidOCR Line\nSecond Line"
        ):
            rescued = _rapidocr_rescue_personnel_pages("/tmp/sk.pdf", nested)

        self.assertTrue(rescued)
        self.assertEqual(rescued[0]["pages"][0]["method"], "RAPIDOCR")
        self.assertEqual(rescued[0]["pages"][0]["text"], "Clean RapidOCR Line\nSecond Line")
        self.assertEqual(rescued[0]["pages"][0]["native_text"], "Clean RapidOCR Line\nSecond Line")
        self.assertEqual(rescued[0]["pages"][0]["lines"], ["Clean RapidOCR Line", "Second Line"])
        self.assertEqual(nested[0]["pages"][0]["method"], "OCR")
        self.assertEqual(nested[0]["pages"][0]["text"], "garbled")

    def test_prefer_rapidocr_first_scopes_to_scanned_dose_and_multipage_assignment(self):
        from app.analysis.personnel import _prefer_rapidocr_first

        ocr_page = {"page": 1, "method": "OCR", "native_text": "", "ocr": [{"text": "scan"}]}
        native_page = {
            "page": 1,
            "method": "NATIVE",
            "native_text": "Dokumen digital dengan teks native yang cukup panjang untuk langsung diproses tanpa OCR tambahan.",
            "ocr": [],
        }

        self.assertTrue(_prefer_rapidocr_first([ocr_page], "DOSE"))
        self.assertTrue(_prefer_rapidocr_first([ocr_page, {**ocr_page, "page": 2}], "ASSIGNMENT"))
        self.assertFalse(_prefer_rapidocr_first([native_page, {**native_page, "page": 2}], "DOSE"))
        self.assertFalse(_prefer_rapidocr_first([native_page, {**native_page, "page": 2}], "ASSIGNMENT"))
        self.assertFalse(_prefer_rapidocr_first([ocr_page], "ASSIGNMENT"))
        self.assertFalse(_prefer_rapidocr_first([ocr_page], "SIB"))
        self.assertFalse(_prefer_rapidocr_first([ocr_page, {**ocr_page, "page": 2}], "SIP"))
        self.assertFalse(_prefer_rapidocr_first([ocr_page, {**ocr_page, "page": 2}], "COMPETENCE"))

    def test_indonesian_salutation_prefixes_strip_cleanly_for_match(self):
        from app.protection.matching import compare

        for raw in ("SDR/I SITI AZIZAH", "Sdr. Siti Azizah", "Bpk. Siti Azizah", "Ibu Siti Azizah"):
            with self.subTest(raw=raw):
                status, score, _ = compare("Siti Azizah", raw, "person_name")
                self.assertEqual(status, "MATCH")
                self.assertEqual(score, 98)

    def test_explicit_expiry_date_range_uses_end_date_status(self):
        for statement, status in (
            ("Masa berlaku: 1 Agustus 2026 s/d 27 November 2028", "INFO"),
            ("Masa berlaku: 1 Agustus 2020 s/d 27 November 2024", "REVIEW"),
            ("Berlaku sampai 19 Juli 2027\nBerlaku sampai 19 Juli 2028", "REVIEW"),
        ):
            with self.subTest(statement=statement):
                rows = self.evaluate("Budi Santoso\n" + statement)
                validity = next(r for r in rows if r["field"] == "Masa Berlaku")
                self.assertEqual(validity["status"], status)
                self.assertIsNone(validity["score"])

    def test_compact_cleans_zero_width_unicode_spaces(self):
        from app.protection.evidence import compact

        self.assertEqual(
            compact("\u200bSDR/I\u200b \u200bSITI\u200b \u200bAZIZAH\u200b"),
            "SDR/I SITI AZIZAH",
        )
        self.assertEqual(
            compact("Pengangkatan\u200b\u200bSdr/i\u200b\u200bSiti"),
            "Pengangkatan Sdr/i Siti",
        )

    def test_extract_practice_address_survives_colon_subfields_and_column_noise(self):
        from app.personnel_policy import _extract_practice_address

        sip_text = "\n".join(
            [
                "Alamat Tempat Praktik",
                "PRAKTIK PRIBADI CENTRAL RONTGEN, JI, Tgk. Daud",
                "Les",
                "Ketiga",
                "Beureveh No, 183'E Gp: Bandar Baru Kec. Kuta Alam",
                "Banda Aceh",
                "Waktu Praktik",
                "Senin s/d Sabtu",
            ]
        )
        addr, ev = _extract_practice_address([{"page": 1, "native_text": sip_text, "ocr": []}])
        self.assertEqual(
            addr,
            "PRAKTIK PRIBADI CENTRAL RONTGEN, JI, Tgk. Daud Beureveh No, 183'E Gp: Bandar Baru Kec. Kuta Alam Banda Aceh",
        )
        self.assertEqual(ev[0]["page"], 1)
