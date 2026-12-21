import unittest

from app.protection.extraction import metadata, _kv_personnel_records
from app.protection.service import build_rows
from src.extraction.form_administration import extract_administration


def page(text, number=1, **extra):
    return {"page": number, "text": text, "method": "text", **extra}


class DocumentDateContextTests(unittest.TestCase):
    def test_form_retains_requested_date_kind_per_document(self):
        admin = extract_administration(
            "Dokumen Program Proteksi No. Dokumen: PP/012 Tanggal Pengesahan Dokumen: 12/06/2027 "
            "Dokumen Sistem Manajemen No. Dokumen: SM/012 Tanggal Terbit: 13/06/2027 "
            "Dokumen Program Perawatan No. Dokumen: PR/012 Tanggal Efektif: 14/06/2027"
        )
        self.assertEqual(admin["proteksi"]["date_kind"], "approval")
        self.assertEqual(admin["manajemen"]["date_kind"], "issue")
        self.assertEqual(admin["perawatan"]["date_kind"], "effective")

    def test_wrapped_table_date_label_preserves_approval_kind(self):
        from src.extraction.form_administration import administration_from_table

        for separator in ("\n", "\\n"):
            with self.subTest(separator=separator):
                table = [["1", "Dokumen Program Proteksi",
                          separator.join(("No. Dokumen: PP/012", "Tanggal: 12/06/2027", "Pengesahan", "Dokumen"))]]
                self.assertEqual(administration_from_table(table)["date_kind"], "approval")

    def test_embedded_sop_date_does_not_replace_parent_header(self):
        for location in (4, 16, 39):
            with self.subTest(location=location):
                pages = [
                    page("PROGRAM PROTEKSI\nNo. Dok: PP/012\nTanggal: 12/06/2027"),
                    page(
                        "PROGRAM PROTEKSI\nNo. Dok: PP/012\nTanggal: 12/06/2027\n"
                        "STANDAR PROSEDUR OPERASIONAL\nNo. Dokumen: SOP/009\nTanggal Terbit: 03/01/2024",
                        location,
                    ),
                ]
                selected = metadata(pages, expected_date="03/01/2024")["date"]
                self.assertEqual([c["value"] for c in selected], ["12/06/2027"])
                self.assertEqual(selected[0]["document_number"], "PP/012")

    def test_approval_date_wins_by_kind_even_when_issue_matches_reference(self):
        pages = [page(
            "PROGRAM PROTEKSI\nNo. Dok: PP/012\nTanggal Terbit: 12/06/2027\n"
            "Tanggal Pengesahan: 15/06/2027"
        )]
        app = {"administration": {"proteksi": {"date": "12/06/2027", "date_kind": "approval"}}}
        row = next(r for r in build_rows("d", app, pages, {}) if r["field"] == "Tanggal Dokumen")
        self.assertEqual(row["observed"], "15/06/2027")
        self.assertEqual(row["status"], "MISMATCH")

    def test_embedded_sop_with_unreadable_control_number_is_excluded(self):
        pages = [page("PROGRAM PROTEKSI\nNo. Dok: PP/012\nTanggal: 12/06/2027"),
                 page("PROGRAM PROTEKSI\nNo. Dok: PP/012\nTanggal: 12/06/2027\n"
                      "STANDAR PROSEDUR OPERASIONAL\nNo. Dokumen: [tidak terbaca]\n"
                      "Tanggal Terbit: 03/01/2024", 18)]
        self.assertEqual([c["value"] for c in metadata(pages)["date"]], ["12/06/2027"])

    def test_unconfirmed_approval_remains_review_with_source(self):
        for label in ("Tanggal", "Tanggal Dibuat", "Tanggal Terbit"):
            with self.subTest(label=label):
                app = {"administration": {"proteksi": {"date": "12/06/2027", "date_kind": "approval"}}}
                pages = [page(f"No. Dok: PP/012\n{label}: 12/06/2027")]
                row = next(r for r in build_rows("d", app, pages, {}) if r["field"] == "Tanggal Dokumen")
                self.assertEqual(row["status"], "REVIEW")
                self.assertEqual(row["observed"], "12/06/2027")
                self.assertEqual(row["page"], 1)
                self.assertIn("Jenis tanggal", row["note"])

    def test_conflicting_approval_dates_are_preserved(self):
        pages = [page(f"No. Dok: PP/012\nTanggal Pengesahan: {value}", i)
                 for i, value in enumerate(("12/06/2027", "15/06/2027"), 1)]
        app = {"administration": {"proteksi": {"date": "12/06/2027", "date_kind": "approval"}}}
        row = next(r for r in build_rows("d", app, pages, {}) if r["field"] == "Tanggal Dokumen")
        self.assertEqual(row["status"], "REVIEW")
        self.assertEqual(len(row["detail"]["evidence"]), 2)

    def test_unknown_approval_shows_alternative_date_types_and_sources(self):
        pages = [page("No. Dok: PP/012\nTanggal Dibuat: 12/06/2027\nTanggal Terbit: 15/06/2027")]
        app = {"administration": {"proteksi": {"date": "12/06/2027", "date_kind": "approval"}}}
        row = next(r for r in build_rows("d", app, pages, {}) if r["field"] == "Tanggal Dokumen")
        self.assertEqual(row["status"], "REVIEW")
        self.assertEqual({e["date_kind"] for e in row["detail"]["evidence"]}, {"created", "issue"})
        self.assertTrue(all(e["quote"] and e["page"] for e in row["detail"]["evidence"]))

    def test_three_program_evaluators_share_date_policy(self):
        from app.management.service import build_rows as management
        from app.maintenance.service import build_rows as maintenance

        pages = [page("No. Dok: PR/012\nTanggal Terbit: 12/06/2027")]
        for category, builder, records in (("proteksi", build_rows, {}),
                                          ("manajemen", management, []),
                                          ("perawatan", maintenance, [])):
            with self.subTest(category=category):
                app = {"administration": {category: {"date": "12/06/2027", "date_kind": "approval"}}}
                row = next(r for r in builder("d", app, pages, records) if r["field"] == "Tanggal Dokumen")
                self.assertEqual(row["status"], "REVIEW")


class InstitutionEvidenceContextTests(unittest.TestCase):
    def test_geographic_extension_requires_supporting_reference_address(self):
        from app.protection.service import _has_institution_conflict

        best = {"institution": "RSUD Angkasa", "page": 1, "quote": "RSUD Angkasa", "method": "text"}
        found = [best, {**best, "institution": "RSUD Angkasa Kota Utara"}]
        self.assertFalse(_has_institution_conflict(best["institution"], best, found, "Jl. Pelangi, Kota Utara"))
        self.assertTrue(_has_institution_conflict(best["institution"], best, found, "Jl. Pelangi, Kota Selatan"))
        found[1]["institution"] = "RSUD Angkasa Cabang Kota Utara"
        self.assertTrue(_has_institution_conflict(best["institution"], best, found, "Jl. Pelangi, Kota Utara"))

    def candidates(self, candidate, *, method="ocr", labeled=False, corroborated=True):
        main = {"institution": "RS Bintang Sejahtera Bandung", "page": 1,
                "quote": "Nama Instansi: RS Bintang Sejahtera Bandung", "method": "text"}
        other = {"institution": candidate, "page": 7, "method": method,
                 "quote": ("Nama Instansi: " if labeled else "") + candidate}
        found = [main, other]
        if corroborated:
            found.append({**main, "page": 7})
        return main, found

    def test_split_ocr_logo_with_same_page_full_identity_is_not_conflict(self):
        from app.protection.service import _has_institution_conflict

        for candidate in ("RS BINTANG SEJAH TERA", "RS BINTANG SEJAH TERA BANDUNG"):
            best, found = self.candidates(candidate)
            self.assertFalse(_has_institution_conflict(best["institution"], best, found))
            rows = build_rows("d", {"general": {"nama_fasilitas": best["institution"]}}, [], {"identity": found})
            row = next(r for r in rows if r["field"] == "Nama Instansi")
            self.assertEqual(row["status"], "MATCH")
            self.assertEqual(len(row["detail"]["evidence"]), len(found))

    def test_labeled_or_uncorroborated_ocr_variant_remains_conflict(self):
        from app.protection.service import _has_institution_conflict

        for options in ({"labeled": True}, {"corroborated": False}, {"method": "text"}):
            best, found = self.candidates("RS BINTANG SEJAH TERA", **options)
            self.assertTrue(_has_institution_conflict(best["institution"], best, found))

    def test_different_branch_is_conflict_even_when_string_similarity_is_high(self):
        from app.protection.service import _has_institution_conflict

        for candidate in ("RS Bintang Sejahtera Jakarta", "RS Bintang Sejahtera Bandung Barat",
                          "RS Bintang Sejahtera Bandung Unit Dua", "RS Bintang Sejahtera Bandungan"):
            best, found = self.candidates(candidate)
            self.assertTrue(_has_institution_conflict(best["institution"], best, found))


class PersonTitleContextTests(unittest.TestCase):
    def test_title_chains_are_removed_without_sample_name_rules(self):
        from app.protection.identity import person_key
        from app.protection.matching import compare

        for name in ("Ratna Sari", "Hendra Wibawa", "Nadia A. Pratama"):
            for titles in ("S.Si, F.Med", "S. Si., F. Med.", "A.Md.Rad", "S.Tr.Kes, M.Kes",
                           "S.Si, M.Si, M.Kes, MARS, MKM, Ph.D, F.Med"):
                with self.subTest(name=name, titles=titles):
                    observed = f"{name}, {titles}"
                    self.assertEqual(person_key(name), person_key(observed))
                    self.assertEqual(compare(name, observed, "person_name")[0], "MATCH")

    def test_initials_unknown_suffixes_and_different_names_are_preserved(self):
        from app.protection.identity import person_key
        from app.protection.matching import compare

        self.assertNotEqual(person_key("Nadia A. Pratama"), person_key("Nadia B. Pratama"))
        self.assertNotEqual(person_key("Ratna Sari, XYZ"), person_key("Ratna Sari"))
        self.assertEqual(compare("Ratna Sari", "Ratna Suri, S.Si, F.Med", "person_name")[0], "REVIEW")
        self.assertEqual(compare("Muhammmad Putra", "Muhamad Putra, M.Si", "person_name")[0], "REVIEW")
        self.assertEqual(compare("Ratna Sari", "Hendra Wijaya, F.Med", "person_name")[0], "MISMATCH")


class PersonnelGroupContextTests(unittest.TestCase):
    def test_role_applies_to_every_name_in_group(self):
        for count in (2, 3, 7):
            with self.subTest(count=count):
                names = [f"Petugas {chr(65+i)} Utama" for i in range(count)]
                content = "4. Radiografer\n" + "\n".join(
                    f"Nama : {name}\nPendidikan Terakhir : Teknik Radiologi\n"
                    "Nomor STR : 123456\nMasa Berlaku STR : Seumur Hidup"
                    for name in names
                )
                records = _kv_personnel_records([page(content, 8)])
                self.assertEqual([r["name"] for r in records], names)
                self.assertTrue(all(r["role"] == "Radiografer" for r in records))
                self.assertTrue(all(r["page"] == 8 for r in records))

    def test_same_person_is_compared_for_each_source_backed_role(self):
        pages = [page(
            "2. Petugas Proteksi Radiasi\nNama : Ratna Putri\n"
            "4. Radiografer\nNama : Satria Wijaya\nNama : Ratna Putri"
        )]
        records = _kv_personnel_records(pages)
        self.assertEqual(len(records), 3)
        app = {"personnel": [
            {"nama": "Ratna Putri", "keahlian_klasifikasi": role}
            for role in ("Radiografer", "PPR")
        ]}
        rows = build_rows("d", app, pages, {"personnel": records})
        roles = [r for r in rows if r["detail"].get("field_label") == "Profesi / Keahlian"]
        self.assertEqual([r["status"] for r in roles], ["MATCH", "MATCH"])
        self.assertEqual([r["observed"] for r in roles], ["Radiografer", "Petugas Proteksi Radiasi"])

    def test_role_does_not_leak_to_next_section_or_next_page(self):
        for boundary in ("2.2. Tanggung Jawab", "BAB III KEGIATAN", "Disahkan oleh Direktur"):
            with self.subTest(boundary=boundary):
                pages = [page(f"Radiografer\nNama : Ratna Putri\n{boundary}\nNama : Orang Lain"),
                         page("Nama : Nama Berikutnya", 2)]
                records = _kv_personnel_records(pages)
                self.assertEqual([r["name"] for r in records], ["Ratna Putri"])

    def test_existing_role_record_does_not_hide_second_role(self):
        prior = [{"name": "Ratna Putri", "role": "PPR", "page": 3}]
        pages = [page("Radiografer\nNama : Ratna Putri", 3)]
        found = _kv_personnel_records(pages, prior)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["role"], "Radiografer")


if __name__ == "__main__":
    unittest.main()
