import unittest

from app.protection.extraction import metadata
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


if __name__ == "__main__":
    unittest.main()
