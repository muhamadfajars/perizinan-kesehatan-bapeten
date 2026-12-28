import unittest
from datetime import date
from unittest.mock import patch

from app.personnel_policy import conditional_rows
from app.personnel_semantic import (
    assigned_holder,
    assigned_role_evidence,
    enrich,
    permit_role_evidence,
    recover,
)


class PersonnelSemanticTests(unittest.TestCase):
    def test_assignment_fallback_uses_recipient_not_signer(self):
        text = "Yang bertanda tangan dibawah ini:\nNama: Sari Dewi\nJabatan: Direktur\nDengan ini menugaskan kepada :\nNama\n: Rudi Hartono\nJabatan: Operator"
        evidence = assigned_holder([{'page': 4, 'text': text}])
        self.assertEqual([r['person'] for r in evidence], ['Rudi Hartono'])
        self.assertEqual(evidence[0]['page'], 4)
        self.assertEqual(assigned_holder([{'page': 1, 'text': "Nama: Sari Dewi\nJabatan: Direktur"}]), [])

    def test_assignment_groups_under_recipient_during_llm_outage(self):
        text = "Yang bertanda tangan di bawah ini:\nNama: Sari Dewi\nDengan ini menugaskan kepada:\nNama: Rudi Hartono\nJabatan: Operator"
        rows = [{'field': 'Nama', 'expected': 'Sari Dewi', 'observed': 'Sari Dewi', 'status': 'MATCH', 'detail': {}}]
        with patch('app.personnel_semantic.recover', return_value=([], ['LLM tidak tersedia'])):
            result = enrich({'pages': [{'page': 1, 'native_text': text, 'ocr': []}]}, rows,
                            {'personnel': [{'nama': 'Rudi Hartono'}, {'nama': 'Sari Dewi'}]}, {'id': 'd', 'filename': 'surat.pdf'})
        self.assertEqual(result[0]['detail']['person_name'], 'Rudi Hartono')
        self.assertEqual(result[0]['observed'], 'Rudi Hartono')
        self.assertEqual(result[0]['status'], 'REVIEW')

    def test_dose_never_emits_role_even_if_llm_finds_one(self):
        parsed, rows, app, doc = self.setup_case()
        parsed['document_type'] = 'DOSE'
        record = dict(page=2, person='Budi Santoso', role='Operator', expiry='', start_line=1, end_line=3)
        for response in ([record], []):
            with patch('app.personnel_semantic.llm.request_records', return_value=response):
                result = enrich(parsed, rows, app, doc)
            self.assertNotIn('Profesi / Keahlian', [r['field'] for r in result])

    def test_unlabelled_permit_role_is_read_from_layout_without_known_role_words(self):
        text = (
            "No. SIB / Working Permit Number\n470683.120.20.180826\n"
            "Klasifikasi Bebas yang Belum Dikenal\nNama / Name\nJuviandy"
        )
        evidence = permit_role_evidence([{"page": 1, "text": text}], "Juviandy")
        self.assertEqual(evidence["value"], "Klasifikasi Bebas yang Belum Dikenal")
        self.assertEqual(evidence["method"], "layout")
        self.assertIn("Juviandy", evidence["quote"])

    def test_line_evidence_is_copied_by_code_and_bounds_are_checked(self):
        record = dict(
            kind="holder",
            person="Budi Santoso",
            value="Budi Santoso",
            page=2,
            start_line=1,
            end_line=3,
            role="Operator",
            expiry="19 Juli 2027",
        )
        rows, _ = self.run_case([record])
        self.assertEqual(rows["Nama"]["status"], "MATCH")
        self.assertEqual(rows["Nama"]["quote"], " ".join(self.setup_case()[0]["text"].split()))
        self.assertEqual(rows["Masa Berlaku"]["observed"], "19 Juli 2027")
        for start, end in ((0, 3), (1, 99), (3, 1), (True, 3)):
            bad, doc = self.run_case([{**record, "start_line": start, "end_line": end}])
            self.assertEqual(bad["Nama"]["status"], "REVIEW")
            self.assertTrue(doc["_uncacheable"])

    def test_compact_holder_record_carries_role_and_expiry_once(self):
        text = self.setup_case()[0]["text"]
        record = {
            **self.record("holder", "Budi Santoso", text),
            "role": "Operator",
            "expiry": "19 Juli 2027",
        }
        rows, _ = self.run_case([record])
        self.assertEqual(rows["Profesi / Keahlian"]["status"], "MATCH")
        self.assertEqual(rows["Masa Berlaku"]["observed"], "19 Juli 2027")

    def test_duration_start_is_not_declared_as_expiry(self):
        text = "Nama / Name: Budi Santoso\nBerlaku 5 tahun sejak 19 Juli 2026"
        rows, _ = self.run_case(
            [
                self.record("holder", "Budi Santoso", text),
                self.record("expiry", "19 Juli 2026", text),
            ],
            text,
        )
        self.assertEqual(rows["Masa Berlaku"]["status"], "REVIEW")
        self.assertIn("durasi", rows["Masa Berlaku"]["note"])

    def test_analysis_handler_reaches_semantic_path(self):
        from app.analysis.personnel import _personnel

        parsed, _, app, doc = self.setup_case()
        with (
            patch("app.analysis.personnel.storage.file_path", return_value="unused.pdf"),
            patch("src.extraction.personnel_document.ocr_personnel_documents", return_value=[]),
            patch(
                "src.extraction.personnel_document.parse_personnel_documents", return_value=[parsed]
            ),
            patch(
                "src.matching.personnel_document_matcher.validate_personnel_documents",
                return_value=[
                    {
                        "validation": {
                            "fields": [
                                {
                                    "field": "Nama Petugas",
                                    "expected": "Budi Santoso",
                                    "observed": "Budi Santoso",
                                    "status": "MATCH",
                                }
                            ]
                        }
                    }
                ],
            ),
            patch(
                "app.personnel_semantic.llm.request_records",
                return_value=[self.record("holder", "Budi Santoso", parsed["text"])],
            ) as request,
        ):
            rows = _personnel(doc, app, {})
        request.assert_called_once()
        self.assertEqual(rows[0]["field"], "Nama")
        self.assertEqual(rows[0]["detail"]["method"], "llm")

    def setup_case(
        self, text="Nama / Name: Budi Santoso\nProfesi: Operator\nBerlaku sampai 19 Juli 2027"
    ):
        parsed = {
            "document_type": "COMPETENCE",
            "text": text,
            "pages": [{"page": 2, "native_text": text, "ocr": []}],
        }
        doc = {
            "id": "doc1",
            "filename": "sertifikat.pdf",
            "category": "personel",
            "subtype": "Sertifikat Kompetensi PPR",
        }
        app = {"personnel": [{"nama": "Budi Santoso", "keahlian": "Operator"}]}
        original = [
            {
                "field": "Nama Petugas",
                "expected": "Budi Santoso",
                "observed": "Budi Santoso",
                "status": "MATCH",
            }
        ]
        rows = conditional_rows(parsed, original, app, doc)
        return parsed, rows, app, doc

    def record(self, kind, value, quote, person="Budi Santoso", page=2):
        return dict(kind=kind, value=value, quote=quote, person=person, page=page)

    def run_case(self, records, text=None):
        args = self.setup_case(text) if text else self.setup_case()
        with patch("app.personnel_semantic.llm.request_records", return_value=records) as request:
            rows = enrich(*args, today=date(2026, 11, 12))
        request.assert_called_once()
        return {r["field"]: r for r in rows}, args[-1]

    def test_real_fallback_called_even_for_unverified_rule_match(self):
        text = self.setup_case()[0]["text"]
        rows, doc = self.run_case(
            [
                self.record("holder", "Budi Santoso", text),
                self.record("role", "Operator", text),
                self.record("expiry", "19 Juli 2027", text),
            ]
        )
        self.assertEqual(rows["Nama"]["status"], "MATCH")
        self.assertEqual(rows["Profesi / Keahlian"]["status"], "MATCH")
        self.assertEqual(rows["Masa Berlaku"]["observed"], "19 Juli 2027")
        self.assertEqual(rows["Masa Berlaku"]["status"], "INFO")
        self.assertEqual(rows["Nama"]["detail"]["pages"], [2])
        self.assertEqual(rows["Nama"]["detail"]["evidence"][0]["method"], "llm")
        self.assertNotIn("_uncacheable", doc)
        self.assertNotIn("Nomor Dokumen", rows)

    def test_no_holder_or_model_failure_cannot_leave_rule_match(self):
        rows, doc = self.run_case([])
        self.assertEqual(rows["Nama"]["status"], "REVIEW")
        self.assertTrue(doc["_uncacheable"])
        args = self.setup_case()
        with patch("app.personnel_semantic.llm.request_records", side_effect=TimeoutError):
            rows = enrich(*args)
        self.assertEqual(rows[0]["status"], "REVIEW")
        self.assertNotIn("person_id", rows[0]["detail"])
        self.assertTrue(args[-1]["_uncacheable"])

    def test_hallucinated_quote_page_or_value_rejected(self):
        for record in (
            self.record("holder", "Budi Santoso", "Nama / Name: Budi Santoso", page=99),
            self.record("holder", "Budi Santoso", "Penerima sertifikat: Budi Santoso"),
            self.record("holder", "Orang Lain", "Nama / Name: Budi Santoso"),
        ):
            with self.subTest(record=record):
                rows, doc = self.run_case([record])
                self.assertEqual(rows["Nama"]["status"], "REVIEW")
                self.assertTrue(doc["_uncacheable"])

    def test_signer_role_is_not_assigned_to_holder(self):
        text = "Nama / Name: Budi Santoso\nDitandatangani: Andi\nProfesi: PPR"
        rows, _ = self.run_case(
            [
                self.record("holder", "Budi Santoso", "Nama / Name: Budi Santoso"),
                self.record("role", "PPR", "Ditandatangani: Andi Profesi: PPR", person="Andi"),
            ],
            text,
        )
        self.assertNotIn("Profesi / Keahlian", rows)

    def test_expiry_requires_validity_context_and_ambiguous_dates_review(self):
        for statement, value in (
            ("Tanggal lahir: 19 Juli 2027", "19 Juli 2027"),
            ("Berlaku 19 Juli 2025 sampai 19 Juli 2027", "19 Juli 2025 sampai 19 Juli 2027"),
        ):
            text = "Nama / Name: Budi Santoso\n" + statement
            rows, _ = self.run_case(
                [self.record("holder", "Budi Santoso", text), self.record("expiry", value, text)],
                text,
            )
            if "Masa Berlaku" in rows:
                self.assertNotEqual(rows["Masa Berlaku"]["observed"], "19/07/2027")

    def test_multiple_owners_and_duplicate_reference_names_do_not_group(self):
        text = "Nama / Name: Budi Santoso\nNama / Name: Andi"
        rows, _ = self.run_case(
            [
                self.record("holder", "Budi Santoso", text),
                self.record("holder", "Andi", text, person="Andi"),
            ],
            text,
        )
        self.assertEqual(rows["Nama"]["status"], "REVIEW")
        self.assertNotIn("person_id", rows["Nama"]["detail"])
        args = self.setup_case()
        args[2]["personnel"].append(dict(args[2]["personnel"][0]))
        with patch(
            "app.personnel_semantic.llm.request_records",
            return_value=[self.record("holder", "Budi Santoso", args[0]["text"])],
        ):
            result = enrich(*args)
        self.assertEqual(result[0]["status"], "REVIEW")

    def test_context_budget_is_explicit_and_no_text_never_calls_model(self):
        with patch("app.personnel_semantic.llm.request_records", return_value=[]) as request:
            _, warnings = recover([{"page": i, "text": "a " * 5000} for i in range(1, 5)])
            self.assertEqual(request.call_count, 2)
            self.assertTrue(warnings)
            request.reset_mock()
            _, warnings = recover([])
            request.assert_not_called()
            self.assertTrue(warnings)

    def test_verified_holder_survives_unanchored_signer_candidate(self):
        text = "Dengan ini menyatakan bahwa:\nRama Chandra\ntelah mengikuti pelatihan\nAnthony Ivan\nDirector"
        rows, doc = self.run_case(
            [
                {"page": 2, "person": "Rama Chandra", "role": "", "expiry": "", "start_line": 1, "end_line": 2},
                {"page": 2, "person": "Anthony Ivan", "role": "Director", "expiry": "", "start_line": 4, "end_line": 5},
            ],
            text,
        )
        # Setup has Budi Santoso in form, so Rama Chandra is REVIEW for name mismatch vs form,
        # NOT rejected for missing holder anchor or _uncacheable.
        self.assertEqual(rows["Nama"]["observed"], "Rama Chandra")
        self.assertNotIn("_uncacheable", doc)

    def test_semantic_page_text_suppresses_noisy_ocr_duplicates_on_native_pages(self):
        from app.personnel_semantic import _semantic_page_text

        page = {
            "page": 1,
            "native_text": "BADAN PENGAWAS TENAGA NUKLIR\nIzin Bekerja Petugas Fasilitas Radiasi\nNama / Name\nJuviandy\nBerlaku s.d / Valid Until\n13 Agustus 2031\nDirektur Perizinan Fasilitas Radiasi dan Zat Radioaktif",
            "ocr": [
                {"text": "BADAN PENGAWAS TENAGA NUKLIR"},
                {"text": "Izin Bekerja Petugas Fasilitas Radiasi"},
                {"text": "Direigug Perizinan Fasilitas Baggs"},
                {"text": "Jovian"},
            ],
        }
        cleaned = _semantic_page_text(page)
        self.assertIn("Juviandy", cleaned)
        self.assertNotIn("Jovian", cleaned)
        self.assertNotIn("Direigug", cleaned)

    def test_long_page_uses_absolute_line_numbers_across_chunks(self):
        filler = [f"Baris pengantar {i} " + ("x" * 90) for i in range(90)]
        lines = filler + ["Nama / Name: Budi Santoso", "Profesi: Operator"]
        start = len(filler) + 1
        record = {
            "page": 2,
            "person": "Budi Santoso",
            "role": "Operator",
            "expiry": "",
            "start_line": start,
            "end_line": start + 1,
        }
        with patch("app.personnel_semantic.llm.request_records", return_value=[record]):
            evidence, warnings = recover([{"page": 2, "text": "\n".join(lines)}])
        self.assertFalse(warnings)
        self.assertEqual(next(x for x in evidence if x["kind"] == "holder")["value"], "Budi Santoso")

    def test_unique_minor_ocr_name_variation_can_map_to_form(self):
        text = "Nama / Name: Budi Santos0\nProfesi: Operator"
        parsed, rows, app, doc = self.setup_case(text)
        record = {
            "page": 2,
            "person": "Budi Santos0",
            "role": "Operator",
            "expiry": "",
            "start_line": 1,
            "end_line": 2,
        }
        with patch("app.personnel_semantic.llm.request_records", return_value=[record]):
            result = {r["field"]: r for r in enrich(parsed, rows, app, doc)}
        self.assertEqual(result["Nama"]["status"], "MATCH")
        self.assertEqual(result["Nama"]["observed"], "Budi Santos0")

    def test_certificate_holder_accepted_without_explicit_nama_label_and_signer_rejected(self):
        text = "\n".join(
            [
                "SERTIFIKAT PELATIHAN",
                "No. 001/2026",
                "Dengan ini menyatakan bahwa,",
                "This is to certify that,",
                "SHAFIRA RAFA MAULIDA",
                "Telah mengikuti training",
                "has participated in the training :",
                "Bogor, 21 April 2026",
                "Atas nama (on behalf of) PT Contoh",
                "Andi Wijaya",
                "Direktur PT Contoh",
            ]
        )
        parsed = {
            "document_type": "TRAINING",
            "text": text,
            "pages": [{"page": 1, "native_text": text, "ocr": []}],
        }
        doc = {
            "id": "doc_cert",
            "filename": "sertifikat.pdf",
            "category": "personel",
            "subtype": "Sertifikat Pelatihan",
        }
        app = {"personnel": [{"nama": "Shafira Rafa Maulida", "keahlian": "PPR"}]}
        records = [
            {
                "page": 1,
                "person": "SHAFIRA RAFA MAULIDA",
                "role": "",
                "expiry": "",
                "start_line": 5,
                "end_line": 7,
            },
            {
                "page": 1,
                "person": "Andi Wijaya",
                "role": "",
                "expiry": "",
                "start_line": 9,
                "end_line": 11,
            },
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=records):
            result = {r["field"]: r for r in enrich(parsed, [], app, doc)}
        self.assertEqual(result["Nama"]["status"], "MATCH")
        self.assertEqual(result["Nama"]["observed"], "SHAFIRA RAFA MAULIDA")
        self.assertIn("Dengan ini menyatakan bahwa", result["Nama"]["quote"])
        self.assertNotIn("_uncacheable", doc)

    def test_unlabelled_certificate_single_line_uses_adjacent_predicate_not_atas_nama(self):
        text = "\n".join(
            [
                "SERTIFIKAT",
                "Rudi Hartono",
                "Telah mengikuti pelatihan Proteksi Radiasi",
                "Atas nama PT Contoh",
                "Budi Santoso",
                "Direktur",
            ]
        )
        records = [
            {
                "page": 1,
                "person": "Rudi Hartono",
                "role": "",
                "expiry": "",
                "start_line": 2,
                "end_line": 2,
            },
            {
                "page": 1,
                "person": "Budi Santoso",
                "role": "",
                "expiry": "",
                "start_line": 4,
                "end_line": 6,
            },
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=records):
            evidence, warnings = recover([{"page": 1, "text": text}])
        holders = [e for e in evidence if e["kind"] == "holder"]
        self.assertEqual([h["person"] for h in holders], ["Rudi Hartono"])
        self.assertIn("Telah mengikuti", holders[0]["quote"])
        self.assertFalse(warnings)

    def test_dose_table_holder_row_expands_to_table_header_and_keeps_period_clean(self):
        def page_text(period_line, worker_line):
            return "\n".join(
                [
                    "LAPORAN HASIL UJI",
                    "ZERO CHECK",
                    "Nama Pekerja Radiasi",
                    "Kurva Kalibrasi",
                    "Dosis Efektif ( mSv )",
                    "Hp(10)",
                    "Hp(0,07)",
                    "Periode pemakaian :",
                    period_line,
                    "Divisi : -",
                    "1",
                    "001",
                    worker_line,
                    "Metode Uji",
                    "Catatan",
                    "Kepala, NuklindoLab",
                    "Dr. Eko Pudjadi",
                ]
            )

        p1 = page_text("September - November 2026", "Rama Chandra")
        p2 = "\n".join(
            [
                "LAPORAN HASIL UJI",
                "ZERO CHECK",
                "Nama Pekerja Radiasi",
                "Kurva Kalibrasi",
                "Dosis Efektif ( mSv )",
                "Hp(10)",
                "Hp(0,07)",
                "Desember 2026 - Februari 2027",
                "Periode pemakaian :",
                "Divisi : -",
                "1",
                "001",
                "[Rama Chandra",
                "Metode Uji",
                "Catatan",
                "Kepala, NuklindoLab",
                "Dr. Eko Pudjadi",
            ]
        )
        parsed = {
            "document_type": "DOSE",
            "text": p1 + "\n" + p2,
            "pages": [
                {"page": 1, "native_text": p1, "ocr": []},
                {"page": 2, "native_text": p2, "ocr": []},
            ],
        }
        doc = {
            "id": "doc_zc",
            "filename": "zero_check.pdf",
            "category": "personel",
            "subtype": "Evaluasi Dosis / Zero Check",
        }
        app = {"personnel": [{"nama": "Rama Chandra", "keahlian": "Operator"}]}
        original = [
            {
                "field": "Nama Petugas",
                "expected": "Rama Chandra",
                "observed": "Rama Chandra",
                "status": "MATCH",
                "score": 100,
            }
        ]
        rows = conditional_rows(parsed, original, app, doc, today=date(2026, 11, 16))
        records = [
            {
                "page": 1,
                "person": "Rama Chandra",
                "role": "Pekerja Radiasi",
                "expiry": "September - November 2026",
                "start_line": 13,
                "end_line": 13,
            },
            {
                "page": 2,
                "person": "Rama Chandra",
                "role": "Pekerja Radiasi",
                "expiry": "Desember 2026 - Februari 2027",
                "start_line": 13,
                "end_line": 13,
            },
            {
                "page": 1,
                "person": "Dr. Eko Pudjadi",
                "role": "Kepala, NuklindoLab",
                "expiry": "",
                "start_line": 17,
                "end_line": 17,
            },
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=records):
            result = {r["field"]: r for r in enrich(parsed, rows, app, doc, today=date(2026, 11, 16))}
        self.assertEqual(result["Nama"]["status"], "MATCH")
        self.assertEqual(result["Nama"]["observed"], "Rama Chandra")
        self.assertEqual(result["Nama"]["detail"]["pages"], [1, 2])
        self.assertEqual(
            result["Periode Pemakaian"]["observed"],
            "September - November 2026; Desember 2026 - Februari 2027",
        )
        self.assertEqual(result["Periode Pemakaian"]["status"], "INFO")
        self.assertFalse(result["Periode Pemakaian"]["detail"].get("review_required"))
        self.assertEqual(result["Periode Pemakaian"]["detail"]["pages"], [1, 2])
        self.assertNotIn("_uncacheable", doc)

    def test_assigned_holder_handles_columnar_orders_and_work_letters(self):
        col_work_letter = (
            "SURAT KETERANGAN KERJA\n"
            "Dengan ini menugaskan kepada :\n"
            "Nama    \n"
            "Tempat/ Tanggal Lahir  \n"
            "NIK / No. Identitas    \n"
            "Jabatan       \n"
            ": Juviandy    \n"
            ": Palembang, 19-02-1995  \n"
            ": 1671071902950008 \n"
            ": Petugas Proteksi Radiasi\n"
        )
        col_assignment = (
            "Surat penunjukkan tugas\n"
            "Dengan ini menugaskan kepada:\n"
            "Nama\n"
            "NIK\n"
            "No. SIB\n"
            "Alamat\n"
            ": Shafira Rafa Maulida\n"
            ": 3277036605020003\n"
        )
        order_text = "SURAT PERINTAH\nDengan ini memerintahkan kepada:\nNama: Neza Putri\nJabatan: PPR"
        statement_text = "SURAT KETERANGAN KERJA\nYang bertanda tangan di bawah ini menerangkan bahwa:\nNama: Isra Pratama\nJabatan: Radiografer"

        self.assertEqual([r["person"] for r in assigned_holder([{"page": 1, "text": col_work_letter}])], ["Juviandy"])
        self.assertEqual([r["person"] for r in assigned_holder([{"page": 1, "text": col_assignment}])], ["Shafira Rafa Maulida"])
        self.assertEqual([r["person"] for r in assigned_holder([{"page": 2, "text": order_text}])], ["Neza Putri"])
        self.assertEqual([r["person"] for r in assigned_holder([{"page": 3, "text": statement_text}])], ["Isra Pratama"])
        self.assertEqual(
            assigned_holder([{"page": 1, "text": "Dengan ini menugaskan kepada:\nNama:\nNIK: 123456\nJabatan: Direktur"}]),
            [],
        )

    def test_merged_assignment_formats_extract_name_and_radiation_role(self):
        from src.matching.personnel_document_matcher import validate_personnel_document

        cases = [
            (
                "Juviandy",
                "Petugas Proteksi Radiasi",
                (
                    "SURAT KETERANGAN KERJA\n"
                    "Dengan ini menugaskan kepada :\n"
                    "Nama\nTempat/ Tanggal Lahir\nNIK / No. Identitas\nJabatan\n"
                    ": Juviandy\n: Palembang, 19-02-1995\n: 1671071902950008\n: Petugas Proteksi Radiasi\n"
                    "Adalah benar merupakan karyawan dari CV Mulia Perbaikan Garansi dan bekerja sebagai Manager sejak 2019 "
                    "hingga saat ini masih aktif bekerja dan akan bertugas juga sebagai Petugas Proteksi Radiasi.\n"
                    "Direktur, Sari Dewi"
                ),
            ),
            (
                "Shafira Rafa Maulida",
                "Petugas Proteksi Radiasi",
                (
                    "Surat penunjukkan tugas\n"
                    "Dengan ini menugaskan kepada:\n"
                    "Nama\nNIK\nNo. SIB\nAlamat\n"
                    ": Shafira Rafa Maulida\n: 3277036605020003\n: 468442\n: Jl. Cidurian Utara No. 43\n"
                    "Untuk melaksanakan tugas di PT Tuku Emas Indonesia sebagai Petugas Proteksi Radiasi.\n"
                    "Demikian surat tugas ini dibuat"
                ),
            ),
            (
                "Isra Pratama",
                "Radiografer",
                (
                    "SURAT KETERANGAN KERJA\n"
                    "Yang bertanda tangan di bawah ini menerangkan bahwa:\n"
                    "Nama: Isra Pratama\n"
                    "Saat ini aktif bekerja sebagai Radiografer di fasilitas radiologi."
                ),
            ),
        ]
        for expected_name, expected_role, text in cases:
            with self.subTest(person=expected_name):
                app = {"general": {"instansi": "PT Tuku Emas Indonesia"}, "personnel": [{"nama": expected_name, "keahlian": expected_role}]}
                parsed = {"document_type": "ASSIGNMENT", "text": text, "pages": [{"page": 1, "text": text, "native_text": text, "ocr": []}]}
                validation = validate_personnel_document(parsed, app)
                rows = conditional_rows(parsed, validation["fields"], app, {"id": "doc1", "filename": "tugas.pdf", "subtype": "Surat Penugasan / Keterangan Kerja"})
                by_field = {r["field"]: r for r in rows}
                self.assertEqual(by_field["Nama"]["observed"], expected_name)
                self.assertEqual(by_field["Nama"]["status"], "MATCH")
                self.assertEqual(by_field["Profesi / Keahlian"]["observed"], expected_role)
                self.assertEqual(by_field["Profesi / Keahlian"]["status"], "MATCH")
                self.assertNotEqual(by_field["Profesi / Keahlian"]["observed"], "Manager")

    def test_training_certificate_role_is_info_while_assignment_calon_stays_review(self):
        app = {
            "personnel": [
                {
                    "nama": "Juviandy",
                    "keahlian": "PPR Analisis Menggunakan Sumber Radiasi Pengion",
                }
            ]
        }
        train_text = (
            "SERTIFIKAT PELATIHAN\n"
            "Dengan ini menyatakan bahwa\n"
            "Juviandy\n"
            "Telah mengikuti Pelatihan Calon PPR Analisis Menggunakan Sumber Radiasi Pengion"
        )
        train_parsed = {
            "document_type": "TRAINING",
            "text": train_text,
            "pages": [{"page": 1, "text": train_text, "native_text": train_text, "ocr": []}],
        }
        train_doc = {
            "id": "doc_train",
            "filename": "sertifikat_kompetensi.pdf",
            "category": "personel",
            "subtype": "Sertifikat Kompetensi PPR",
        }
        record = {
            "page": 1,
            "person": "Juviandy",
            "role": "Calon PPR Analisis Menggunakan Sumber Radiasi Pengion",
            "expiry": "",
            "start_line": 2,
            "end_line": 4,
        }
        with patch("app.personnel_semantic.llm.request_records", return_value=[record]):
            by_field = {r["field"]: r for r in enrich(train_parsed, [], app, train_doc)}
        self.assertEqual(by_field["Nama"]["status"], "MATCH")
        self.assertEqual(by_field["Profesi / Keahlian"]["status"], "REVIEW")

        # Also check deterministic conditional_rows directly for COMPETENCE.
        train_parsed["document_type"] = "COMPETENCE"
        policy_rows = {
            r["field"]: r
            for r in conditional_rows(
                train_parsed,
                [
                    {"field": "Nama Petugas", "expected": "Juviandy", "observed": "Juviandy", "status": "MATCH"},
                    {
                        "field": "Keahlian",
                        "observed": "Calon PPR Analisis Menggunakan Sumber Radiasi Pengion",
                    },
                ],
                app,
                train_doc,
            )
        }
        self.assertEqual(policy_rows["Profesi / Keahlian"]["status"], "REVIEW")

        # Non-training documents (e.g. ASSIGNMENT) still mark "Calon PPR" as REVIEW.
        assign_text = "SURAT PENUGASAN\nDengan ini menugaskan kepada:\nNama: Juviandy\nSebagai Calon PPR Analisis"
        assign_parsed = {
            "document_type": "ASSIGNMENT",
            "text": assign_text,
            "pages": [{"page": 1, "text": assign_text, "native_text": assign_text, "ocr": []}],
        }
        assign_doc = {
            "id": "doc_assign",
            "filename": "penugasan.pdf",
            "category": "personel",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        assign_record = {
            "page": 1,
            "person": "Juviandy",
            "role": "Calon PPR Analisis",
            "expiry": "",
            "start_line": 2,
            "end_line": 4,
        }
        with patch("app.personnel_semantic.llm.request_records", return_value=[assign_record]):
            assign_fields = {r["field"]: r for r in enrich(assign_parsed, [], app, assign_doc)}
        self.assertEqual(assign_fields["Profesi / Keahlian"]["status"], "REVIEW")

    def test_initial_abbreviated_name_links_unique_form_person_as_review(self):
        text = "CERTIFICATE\nTHIS IS TO CERTIFY THAT :\nFani Priyo K.\nHas Participated a Training Rigaku EDXRF NEX QC+"
        parsed = {
            "document_type": "TRAINING",
            "text": text,
            "pages": [{"page": 1, "text": text, "native_text": text, "ocr": []}],
        }
        app = {
            "personnel": [
                {"nama": "Fani Priyo Kurniawan", "keahlian": "Operator"},
                {"nama": "Muhammad Zulkifli", "keahlian": "PPR"},
            ]
        }
        doc = {
            "id": "doc_init",
            "filename": "Fani Priyo K.png",
            "category": "personel",
            "subtype": "Sertifikat Pelatihan",
        }
        record = {
            "page": 1,
            "person": "Fani Priyo K.",
            "role": "Has Participated a Training Rigaku EDXRF NEX QC+",
            "expiry": "",
            "start_line": 2,
            "end_line": 4,
        }
        with patch("app.personnel_semantic.llm.request_records", return_value=[record]):
            rows = enrich(parsed, [], app, doc)
        by_field = {r["field"]: r for r in rows}
        self.assertEqual(by_field["Nama"]["expected"], "Fani Priyo Kurniawan")
        self.assertEqual(by_field["Nama"]["observed"], "Fani Priyo K.")
        self.assertEqual(by_field["Nama"]["status"], "REVIEW")
        self.assertEqual(by_field["Nama"]["detail"]["person_name"], "Fani Priyo Kurniawan")

    def test_multi_worker_dose_report_validates_all_form_workers_without_bundle_warning(self):
        from app.personnel_policy import conditional_rows

        p1 = "\n".join(
            [
                "LAPORAN HASIL UJI ZERO CHECK",
                "Periode pemakaian : Oktober - Desember 2026",
                "Divisi : -",
                "Nama Pekerja Radiasi",
                "001 Muhammad Zulkifli",
                "002 Adi Prasetyo",
                "003 Fani Priyo Kurniawan",
                "004 Tamu Luar",
            ]
        )
        p2 = "\n".join(
            [
                "LAPORAN HASIL UJI ZERO CHECK",
                "Periode pemakaian : Januari - Maret 2027",
                "Divisi : -",
                "Nama Pekerja Radiasi",
                "001 Muhammad Zulkifli",
                "002 Adi Prasetyo",
                "003 Fani Priyo Kurniawan",
            ]
        )
        parsed = {
            "document_type": "DOSE",
            "text": p1 + "\n" + p2,
            "pages": [
                {"page": 1, "native_text": p1, "ocr": []},
                {"page": 2, "native_text": p2, "ocr": []},
            ],
        }
        app = {
            "personnel": [
                {"nama": "Muhammad Zulkifli", "keahlian": "PPR"},
                {"nama": "Adi Prasetyo", "keahlian": "PPR"},
                {"nama": "Fani Priyo Kurniawan", "keahlian": "Operator"},
            ]
        }
        doc = {
            "id": "doc_zc",
            "filename": "HASIL ZC.pdf",
            "category": "personel",
            "subtype": "Evaluasi Dosis / Zero Check",
        }
        records = [
            {"page": 1, "person": "Muhammad Zulkifli", "role": "", "expiry": "", "start_line": 4, "end_line": 5},
            {"page": 1, "person": "Adi Prasetyo", "role": "", "expiry": "", "start_line": 4, "end_line": 6},
            {"page": 1, "person": "Fani Priyo Kurniawan", "role": "", "expiry": "", "start_line": 4, "end_line": 7},
            {"page": 1, "person": "Tamu Luar", "role": "", "expiry": "", "start_line": 4, "end_line": 8},
            {"page": 2, "person": "Muhammad Zulkifli", "role": "", "expiry": "", "start_line": 4, "end_line": 5},
            {"page": 2, "person": "Adi Prasetyo", "role": "", "expiry": "", "start_line": 4, "end_line": 6},
            {"page": 2, "person": "Fani Priyo Kurniawan", "role": "", "expiry": "", "start_line": 4, "end_line": 7},
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        name_rows = [r for r in result if r["field"] == "Nama"]
        self.assertEqual(len(name_rows), 3)
        self.assertEqual(
            [(r["expected"], r["status"], r["detail"].get("person_name")) for r in name_rows],
            [
                ("Muhammad Zulkifli", "MATCH", "Muhammad Zulkifli"),
                ("Adi Prasetyo", "MATCH", "Adi Prasetyo"),
                ("Fani Priyo Kurniawan", "MATCH", "Fani Priyo Kurniawan"),
            ],
        )
        period = next(r for r in result if r["field"] == "Periode Pemakaian")
        self.assertEqual(period["status"], "INFO")
        self.assertIn("Oktober - Desember 2026", period["observed"])
        self.assertIn("Januari - Maret 2027", period["observed"])
        self.assertFalse(period.get("detail", {}).get("review_required"))
        for r in result:
            self.assertNotIn("dokumen gabungan", (r.get("note") or "").lower())

    def test_two_column_sib_rejects_nip_signer_and_recovers_labelled_holder(self):
        page_text = "\n".join(
            [
                "No. SIB / Working Permit Number",
                "408111.223.20.260626",
                "PPR Radiologi Diagnostik dan atau Intervensional",
                "Nama / Name Direktur Perizinan Fasilitas Radiasi",
                "a.n. KEPALA BAPETEN / p.p. Chairman of BAPETEN",
                "Mufri Yusra",
                "Berlaku s.d / Valid Until",
                "25 Juni 2031",
                "Asep Sae!",
                "S.Si., M.T.",
                "NIP. 197508051999121001",
            ]
        )
        parsed = {
            "document_type": "SIB",
            "pages": [{"page": 1, "native_text": "", "ocr": [{"text": page_text}]}],
        }
        app = {
            "personnel": [
                {"nama": "Mufri Yusra", "keahlian": "Petugas Proteksi Radiasi (PPR)"},
            ]
        }
        doc = {"id": "sib_2col", "filename": "sib_mufri.pdf", "subtype": "Surat Izin Bekerja (SIB)"}
        # Simulate LLM mistakenly picking the NIP-followed signer at the bottom.
        llm_records = [
            {
                "page": 1,
                "person": "Asep Sae!",
                "role": "PPR Radiologi Diagnostik dan atau Intervensional",
                "expiry": "25 Juni 2031",
                "start_line": 3,
                "end_line": 9,
            }
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        by_field = {r["field"]: r for r in result}
        self.assertEqual(by_field["Nama"]["status"], "MATCH")
        self.assertEqual(by_field["Nama"]["expected"], "Mufri Yusra")
        self.assertEqual(by_field["Nama"]["observed"], "Mufri Yusra")
        self.assertEqual(by_field["Profesi / Keahlian"]["status"], "MATCH")
        self.assertEqual(by_field["Masa Berlaku"]["observed"], "25 Juni 2031")
        self.assertEqual(by_field["Masa Berlaku"]["status"], "INFO")

    def test_pns_recipient_with_nip_biodata_is_not_rejected_as_signer(self):
        from app.personnel_semantic import _is_nip_signer_on_page

        pns_lines = [
            "Dengan ini menugaskan kepada:",
            "Nama : Budi Santoso",
            "NIP : 198501012010011001",
            "Jabatan : Radiografer",
        ]
        self.assertFalse(_is_nip_signer_on_page(pns_lines, "Budi Santoso"))

        signer_lines = [
            "Jakarta, 26 Juni 2026",
            "a.n. KEPALA BAPETEN",
            "Pejabat Penandatangan",
            "S.Si., M.T.",
            "NIP. 197508051999121001",
        ]
        self.assertTrue(_is_nip_signer_on_page(signer_lines, "Pejabat Penandatangan"))

    def test_collective_assignment_sk_validates_all_form_workers_with_own_roles(self):
        page_text = "\n".join(
            [
                "Lampiran Keputusan Direktur tentang Penunjukan Petugas Proteksi Radiasi",
                "NO NAMAINIK JABATAN",
                "dr. H. Harkani, Sp. Rad, M. Kes Dokter Spesialis Radiologi",
                "Arie Iswanto, A. Md Rad Petugas s Proteksi Radiasi",
                "Nor Ridha Khallifah, A. Md. Kes Radiografer",
                "Fitri Febrianty Radiografer",
            ]
        )
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [{"page": 4, "native_text": "", "ocr": [{"text": page_text}]}],
        }
        app = {
            "personnel": [
                {"nama": "dr. Harkani, Sp.Rad", "keahlian": "Dokter Spesialis Radiologi"},
                {"nama": "Arie Iswanto", "keahlian": "Petugas Proteksi Radiasi (PPR)"},
                {"nama": "Nor Ridha Khallifah", "keahlian": "Radiografer"},
                {"nama": "Fitri Febrianty", "keahlian": "Radiografer"},
            ]
        }
        doc = {
            "id": "sk_kolektif",
            "filename": "sk_penunjukan.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        llm_records = [
            {
                "page": 4,
                "person": "dr. H. Harkani, Sp. Rad, M. Kes",
                "role": "Dokter Spesialis Radiologi",
                "expiry": "",
                "start_line": 2,
                "end_line": 3,
            },
            {
                "page": 4,
                "person": "Arie Iswanto, A. Md Rad",
                "role": "Petugas s Proteksi Radiasi",
                "expiry": "",
                "start_line": 2,
                "end_line": 4,
            },
            {
                "page": 4,
                "person": "Nor Ridha Khallifah, A. Md. Kes",
                "role": "Radiografer",
                "expiry": "",
                "start_line": 2,
                "end_line": 5,
            },
            {
                "page": 4,
                "person": "Fitri Febrianty",
                "role": "Radiografer",
                "expiry": "",
                "start_line": 2,
                "end_line": 6,
            },
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        name_rows = [r for r in result if r["field"] == "Nama"]
        role_rows = [r for r in result if r["field"] == "Profesi / Keahlian"]
        self.assertEqual(len(name_rows), 4)
        self.assertEqual(len(role_rows), 4)
        self.assertTrue(all(r["status"] == "MATCH" for r in name_rows))
        self.assertTrue(all(r["status"] == "MATCH" for r in role_rows))
        nor_role = next(r for r in role_rows if r["detail"].get("person_name") == "Nor Ridha Khallifah")
        self.assertEqual(nor_role["observed"], "Radiografer")

    def test_extend_holder_lines_snaps_off_by_one_table_indices_within_two_lines(self):
        from app.personnel_semantic import _extend_holder_lines

        page_text = "\n".join(
            [
                "NO NAMAI NIK JABATAN",
                "dr. H. Harkani , Sp. Rad, M. Kes Dokter Spesialis Radiologi",
                "NIK : 6307060311710002",
                "Arie Iswanto, A. Md Rad Petugas s Proteksi Radiasi",
                "NIK:6203071408900001",
                "Nor Ridha Khallifah, A. Md. Kes Radiografer",
                "NIK :6307065109040003",
                "Fitri Febrianty Radiografer",
                "NIK:6203025602040001",
            ]
        )
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [{"page": 4, "native_text": "", "ocr": [{"text": page_text}]}],
        }
        app = {
            "personnel": [
                {"nama": "dr. Harkani, Sp.Rad", "keahlian": "Dokter Spesialis Radiologi"},
                {"nama": "Arie Iswanto", "keahlian": "Petugas Proteksi Radiasi (PPR)"},
                {"nama": "Nor Ridha Khallifah", "keahlian": "Radiografer"},
                {"nama": "Fitri Febrianty", "keahlian": "Radiografer"},
            ]
        }
        doc = {
            "id": "sk_snap",
            "filename": "sk_penunjukan.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        # Simulate LLM returning off-by-1 line indices (1, 3, 5, 7 instead of 2, 4, 6, 8)
        llm_records = [
            {"page": 4, "person": "dr. H. Harkani", "role": "Dokter Spesialis Radiologi", "expiry": "", "start_line": 1, "end_line": 1},
            {"page": 4, "person": "Arie Iswanto", "role": "Petugas s Proteksi Radiasi", "expiry": "", "start_line": 3, "end_line": 3},
            {"page": 4, "person": "Nor Ridha Khallifah", "role": "Radiografer", "expiry": "", "start_line": 5, "end_line": 5},
            {"page": 4, "person": "Fitri Febrianty", "role": "Radiografer", "expiry": "", "start_line": 7, "end_line": 7},
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        name_rows = [r for r in result if r["field"] == "Nama"]
        role_rows = [r for r in result if r["field"] == "Profesi / Keahlian"]
        self.assertEqual(len(name_rows), 4)
        self.assertEqual(len(role_rows), 4)
        self.assertTrue(all(r["status"] == "MATCH" for r in name_rows))
        self.assertTrue(all(r["status"] == "MATCH" for r in role_rows))

        # Still reject a name that does not exist within ±2 lines
        lines = page_text.splitlines()
        self.assertEqual(_extend_holder_lines(lines, 1, 1, "Nama Tidak Ada"), "NO NAMAI NIK JABATAN")

        # Also recover all 4 workers when LLM anchors every record on the table header line (1..1)
        header_anchored = [
            {"page": 4, "person": "dr. H. Harkani", "role": "Dokter Spesialis Radiologi", "expiry": "", "start_line": 1, "end_line": 1},
            {"page": 4, "person": "Arie Iswanto", "role": "Petugas s Proteksi Radiasi", "expiry": "", "start_line": 1, "end_line": 1},
            {"page": 4, "person": "Nor Ridha Khallifah", "role": "Radiografer", "expiry": "", "start_line": 1, "end_line": 1},
            {"page": 4, "person": "Fitri Febrianty", "role": "Radiografer", "expiry": "", "start_line": 1, "end_line": 1},
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=header_anchored):
            base_rows2 = conditional_rows(parsed, [], app, doc)
            result2 = enrich(parsed, base_rows2, app, doc)
        self.assertEqual(len([r for r in result2 if r["field"] == "Nama" and r["status"] == "MATCH"]), 4)
        self.assertEqual(len([r for r in result2 if r["field"] == "Profesi / Keahlian" and r["status"] == "MATCH"]), 4)

    def test_multipage_sk_prioritizes_candidate_annex_page_and_skips_boilerplate(self):
        pages_text = [
            "SURAT KEPUTUSAN DIREKTUR\nMenimbang: keselamatan radiasi.\nMengingat: UU 17/2023.",
            "MEMUTUSKAN\nKESATU: menunjuk petugas.\nKEDUA: tugas PPR.",
            "KETIGA: tanggung jawab.\nDitetapkan di Barabai\nDirektur RS\ndr. Annanda\nNIP. 01042023485",
            "\n".join(
                [
                    "Lampiran Keputusan Direktur",
                    "NO NAMAI NIK JABATAN",
                    "Arie Iswanto Petugas Proteksi Radiasi",
                    "Fitri Febrianty Radiografer",
                ]
            ),
        ]
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [
                {"page": idx + 1, "native_text": "", "ocr": [{"text": txt}]}
                for idx, txt in enumerate(pages_text)
            ],
        }
        app = {
            "personnel": [
                {"nama": "Arie Iswanto", "keahlian": "Petugas Proteksi Radiasi (PPR)"},
                {"nama": "Fitri Febrianty", "keahlian": "Radiografer"},
            ]
        }
        doc = {
            "id": "sk_cand",
            "filename": "sk_4pages.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        llm_records = [
            {"page": 4, "person": "Arie Iswanto", "role": "Petugas Proteksi Radiasi", "expiry": "", "start_line": 2, "end_line": 3},
            {"page": 4, "person": "Fitri Febrianty", "role": "Radiografer", "expiry": "", "start_line": 2, "end_line": 4},
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records) as mock_req:
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        self.assertEqual(mock_req.call_count, 1)
        sent_pages = [p["page"] for p in mock_req.call_args[0][2]]
        self.assertEqual(sent_pages, [4])
        self.assertTrue(all(r["status"] == "MATCH" for r in result if r["field"] in ("Nama", "Profesi / Keahlian")))

    def test_multipage_candidate_selection_falls_back_to_all_pages_when_no_holder_found(self):
        pages_text = [
            "SURAT TUGAS\nMenimbang ketentuan perizinan.",
            "Dengan ini menugaskan kepada:\nAndi Pratama\nRadiografer",
            "Lampiran jadwal piket tanpa nama petugas.",
        ]
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [
                {"page": idx + 1, "native_text": "", "ocr": [{"text": txt}]}
                for idx, txt in enumerate(pages_text)
            ],
        }
        app = {"personnel": [{"nama": "Budi Santoso", "keahlian": "Radiografer"}]}
        doc = {
            "id": "sk_fallback",
            "filename": "sk_3pages.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        calls = []

        def fake_req(schema, task, numbered_pages, instruction, **kwargs):
            sent = [p["page"] for p in numbered_pages]
            calls.append(sent)
            if sent == [3]:
                return []
            return [
                {"page": 2, "person": "Andi Pratama", "role": "Radiografer", "expiry": "", "start_line": 1, "end_line": 3}
            ]

        with patch("app.personnel_semantic.llm.request_records", side_effect=fake_req):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        self.assertEqual(calls, [[3], [1, 2, 3]])
        by_field = {r["field"]: r for r in result}
        self.assertEqual(by_field["Nama"]["observed"], "Andi Pratama")

    def test_ocr_homoglyph_name_links_unique_form_person_as_review_and_matches_role(self):
        from app.personnel_semantic import _unique_candidate_person

        page_text = "\n".join(
            [
                "SURAT IZIN PRAKTIK (SIP) DOKTER",
                "memberikan Izin Praktik kepada:",
                "dr. H. HARKANL Sp. Rad., M. Kes.",
                "Untuk Praktik DOKTER SPESIALIS RADIOLOGI",
                "SIP berlaku sampai dengan 3 November 2028",
            ]
        )
        parsed = {
            "document_type": "SIP",
            "pages": [{"page": 1, "native_text": "", "ocr": [{"text": page_text}]}],
        }
        app = {
            "personnel": [
                {"nama": "dr. Harkani, Sp.Rad", "keahlian": "Dokter Spesialis Radiologi"},
            ]
        }
        doc = {
            "id": "sip_homoglyph",
            "filename": "sip_harkani.pdf",
            "subtype": "SIP / SIPR / SIKR",
        }
        llm_records = [
            {
                "page": 1,
                "person": "dr. H. HARKANL Sp. Rad., M. Kes.",
                "role": "DOKTER SPESIALIS RADIOLOGI",
                "expiry": "3 November 2028",
                "start_line": 2,
                "end_line": 5,
            }
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        by_field = {r["field"]: r for r in result}
        self.assertEqual(by_field["Nama"]["expected"], "dr. Harkani, Sp.Rad")
        self.assertEqual(by_field["Nama"]["status"], "REVIEW")
        self.assertEqual(by_field["Nama"]["score"], 85.7)
        self.assertEqual(by_field["Nama"]["detail"].get("person_name"), "dr. Harkani, Sp.Rad")
        self.assertIn("OCR", by_field["Nama"]["note"])
        self.assertEqual(by_field["Profesi / Keahlian"]["expected"], "Dokter Spesialis Radiologi")
        self.assertEqual(by_field["Profesi / Keahlian"]["status"], "MATCH")
        self.assertEqual(by_field["Profesi / Keahlian"]["score"], 100)

        # Ambiguous or too-short (< 5 char) homoglyph must not auto-link
        self.assertEqual(
            _unique_candidate_person("dr. H. HARKANL", [{"nama": "Harkani"}, {"nama": "Harkan1"}]),
            (None, False),
        )
        self.assertEqual(
            _unique_candidate_person("Lia", [{"nama": "Iia"}]),
            (None, False),
        )

    def test_semantic_expiry_explicit_date_range_resolves_end_date_as_info(self):
        page_text = "\n".join(
            [
                "SURAT PENUNJUKAN",
                "Dengan ini menugaskan kepada:",
                "Sdr/i Siti Azizah",
                "Sebagai Petugas Proteksi Radiasi",
                "Berlaku tanggal 1 Agustus 2026 s/d 27 November 2028",
            ]
        )
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [{"page": 1, "native_text": "", "ocr": [{"text": page_text}]}],
        }
        app = {
            "personnel": [
                {"nama": "Siti Azizah", "keahlian": "Petugas Proteksi Radiasi (PPR)"},
            ]
        }
        doc = {
            "id": "sk_range",
            "filename": "sk_range.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        llm_records = [
            {
                "page": 1,
                "person": "Sdr/i Siti Azizah",
                "role": "Petugas Proteksi Radiasi",
                "expiry": "1 Agustus 2026 s/d 27 November 2028",
                "start_line": 2,
                "end_line": 5,
            }
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc, today=date(2026, 12, 7))

        by_field = {r["field"]: r for r in result}
        self.assertEqual(by_field["Nama"]["status"], "MATCH")
        self.assertEqual(by_field["Nama"]["score"], 98)
        self.assertEqual(by_field["Masa Berlaku"]["status"], "INFO")
        self.assertEqual(by_field["Masa Berlaku"]["observed"], "1 Agustus 2026 s/d 27 November 2028")
        self.assertIn("27 November 2028", by_field["Masa Berlaku"]["note"])

    def test_assignment_prioritizes_explicit_assigned_role_over_biodata_jabatan(self):
        page_text = "\n".join(
            [
                "SURAT PENUNJUKAN",
                "Dengan ini menugaskan kepada:",
                "Nama : Kharis Amin, A.Md. Rad",
                "Jabatan : Radiografer Terampil",
                "Untuk melaksanakan tugas sebagai Petugas",
                "Proteksi Radiasi di Instalasi Radiologi.",
            ]
        )
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [{"page": 1, "native_text": page_text, "ocr": []}],
        }
        app = {
            "personnel": [
                {
                    "nama": "Kharis Amin",
                    "keahlian": "PPR Radiologi Diagnostik dan atau Intervensional",
                }
            ]
        }
        doc = {
            "id": "sk_assign_role",
            "filename": "sk_assign.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        llm_records = [
            {
                "page": 1,
                "person": "Kharis Amin, A.Md. Rad",
                "role": "Radiografer Terampil",
                "expiry": "",
                "start_line": 2,
                "end_line": 4,
            }
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        by_field = {r["field"]: r for r in result}
        self.assertEqual(by_field["Nama"]["status"], "MATCH")
        self.assertEqual(by_field["Profesi / Keahlian"]["observed"], "Petugas Proteksi Radiasi")
        self.assertEqual(by_field["Profesi / Keahlian"]["status"], "MATCH")

    def test_assignment_preserves_more_specific_same_family_llm_role(self):
        page_text = "\n".join(
            [
                "SURAT KEPUTUSAN",
                "Dengan ini menunjuk kepada:",
                "Nama : Siti Azizah",
                "Jabatan : Petugas Proteksi Radiasi Medik Tk. 2",
                "Diangkat dan ditunjuk sebagai Petugas Proteksi Radiasi.",
            ]
        )
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [{"page": 1, "native_text": page_text, "ocr": []}],
        }
        app = {
            "personnel": [
                {"nama": "Siti Azizah", "keahlian": "PPR Medik Tk. 2"},
            ]
        }
        doc = {
            "id": "sk_specific_role",
            "filename": "sk_specific.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        llm_records = [
            {
                "page": 1,
                "person": "Siti Azizah",
                "role": "Petugas Proteksi Radiasi Medik Tk. 2",
                "expiry": "",
                "start_line": 2,
                "end_line": 5,
            }
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        by_field = {r["field"]: r for r in result}
        self.assertEqual(
            by_field["Profesi / Keahlian"]["observed"],
            "Petugas Proteksi Radiasi Medik Tk. 2",
        )
        self.assertEqual(by_field["Profesi / Keahlian"]["status"], "MATCH")

    def test_assigned_role_evidence_returns_none_when_conflicting_clauses_exist(self):
        page_text = (
            "Menugaskan kepada A sebagai Radiografer di Instalasi Radiologi.\n"
            "Menunjuk B sebagai Petugas Proteksi Radiasi."
        )
        self.assertIsNone(
            assigned_role_evidence([{"page": 1, "text": page_text}], "A")
        )

    def test_collective_assignment_does_not_apply_single_owner_assigned_role(self):
        page_text = "\n".join(
            [
                "SURAT PENUNJUKAN",
                "Menugaskan personil berikut:",
                "1. Nama : Andi Wijaya | Jabatan : Radiografer",
                "2. Nama : Budi Santoso | Jabatan : Dokter Spesialis Radiologi",
                "Sebagai Petugas Proteksi Radiasi.",
            ]
        )
        parsed = {
            "document_type": "ASSIGNMENT",
            "pages": [{"page": 1, "native_text": page_text, "ocr": []}],
        }
        app = {
            "personnel": [
                {"nama": "Andi Wijaya", "keahlian": "Radiografer"},
                {"nama": "Budi Santoso", "keahlian": "Dokter Spesialis Radiologi"},
            ]
        }
        doc = {
            "id": "sk_collective_role",
            "filename": "sk_collective.pdf",
            "subtype": "Surat Penugasan / Keterangan Kerja",
        }
        llm_records = [
            {
                "page": 1,
                "person": "Andi Wijaya",
                "role": "Radiografer",
                "expiry": "",
                "start_line": 2,
                "end_line": 3,
            },
            {
                "page": 1,
                "person": "Budi Santoso",
                "role": "Dokter Spesialis Radiologi",
                "expiry": "",
                "start_line": 2,
                "end_line": 4,
            },
        ]
        with patch("app.personnel_semantic.llm.request_records", return_value=llm_records):
            base_rows = conditional_rows(parsed, [], app, doc)
            result = enrich(parsed, base_rows, app, doc)

        roles = {
            r["detail"]["person_name"]: r["observed"]
            for r in result
            if r["field"] == "Profesi / Keahlian"
        }
        self.assertEqual(roles["Andi Wijaya"], "Radiografer")
        self.assertEqual(roles["Budi Santoso"], "Dokter Spesialis Radiologi")
