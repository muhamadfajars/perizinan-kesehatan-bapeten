"""Unit tests for Dokumen Program Perawatan extraction and evaluation."""

from unittest.mock import patch
from app.maintenance.extraction import constancy_clause_evidence
from app.maintenance.service import build_rows
from app.protection.extraction import metadata, native_identity
from app.protection.reader import rescue_kop_address
from app.protection.semantic import constancy_clause_fallback
from engine.src.extraction.form_administration import (
    administration_from_table,
    extract_administration,
)


def test_form_administration_extracts_perawatan():
    text = (
        "Dokumen Program Proteksi dan Keselamatan Radiasi No. Dokumen: 02/X/26 - Tanggal: 01/09/2026 "
        "Dokumen Sistem Manajemen No. Dokumen: 01/X/26 - Tanggal: 01/09/2026 "
        "Dokumen Program Perawatan No. Dokumen: 05/X/SAN/26 - Tanggal: 01/09/2026 "
        "B. Kelengkapan"
    )
    parsed = extract_administration(text)
    assert parsed["perawatan"] == {"number": "05/X/SAN/26", "date": "01/09/2026"}

    table = [
        ["No", "Persyaratan", "Keterangan"],
        ["3", "Dokumen Program Perawatan", "No. Dokumen: 05/X/SAN/26 Tanggal Terbit: 01/09/2026"],
    ]
    assert administration_from_table(table, "perawatan") == {
        "number": "05/X/SAN/26",
        "date": "01/09/2026",
        "date_kind": "issue",
    }


def test_constancy_clause_extraction_spans_pages_and_strips_noise():
    pages = [
        {
            "page": 29,
            "text": (
                "PROGRAM PERAWATAN\nRS HERMINA KEPANJEN\nNo. Dok: 10/JANGMED/2026\n"
                "Halaman : 29/77\n4.4.2. Uji Kebocoran Tabung\n"
                "4.4.3.\nUji Kesesuaian (Constancy Test)\n"
                "Tujuan: Memastikan performa pesawat Sinar-X tetap dalam batas toleransi sesuai\n"
                "standar pabrikan dan pedoman BAPETEN. DetailDetail\n"
            ),
            "has_visual": False,
        },
        {
            "page": 30,
            "text": (
                "PROGRAM PERAWATAN\nRS HERMINA KEPANJEN\nNo. Dok: 10/JANGMED/2026\n"
                "Halaman : 30/77\n"
                "Pelaksana:\nDilakukan oleh PPR atau pihak penguji kesesuaian yang berkompeten.\n"
                "Frekuensi:\n▪\nSetiap 12 bulan sekali.\n"
                "Parameter yang diuji meliputi:\n1.\nKonsistensi kV dan mA.\n"
                "4.5. Dokumentasi Perawatan\nSemua kegiatan dicatat."
            ),
            "has_visual": False,
        },
    ]
    clauses = constancy_clause_evidence(pages)
    assert len(clauses) == 1
    assert clauses[0]["pages"] == [29, 30]
    quote = clauses[0]["quote"]
    assert quote.startswith("4.4.3. Uji Kesesuaian (Constancy Test)")
    assert "Detail" not in quote
    assert "• Setiap 12 bulan sekali." in quote
    assert "1. Konsistensi kV dan mA." in quote
    assert "4.5. Dokumentasi" not in quote


def test_build_rows_separates_comparisons_and_info():
    application = {
        "general": {"nama_fasilitas": "Klinik Insan Utama", "alamat_proyek": "Jl. Ahmad Saili No. 24"},
        "administration": {"perawatan": {"number": "05/X/26", "date": "01/09/2026"}},
    }
    pages = [
        {
            "page": 1,
            "text": "KLINIK INSAN UTAMA\nNo. Dok : 05/X/26\nTanggal : 01/09/2026",
            "native_text": "KLINIK INSAN UTAMA\nNo. Dok : 05/X/26\nTanggal : 01/09/2026",
            "has_visual": False,
        },
        {
            "page": 2,
            "text": "LEMBAR PENGESAHAN\nDisahkan oleh Direktur",
            "native_text": "LEMBAR PENGESAHAN\nDisahkan oleh Direktur",
            "has_visual": True,
        },
        {
            "page": 26,
            "text": (
                "4.4.3. Uji Kesesuaian (Constancy Test)\n"
                "Tujuan: Memastikan performa.\n"
                "Frekuensi:\n• Setiap 4 tahun sekali."
            ),
            "native_text": "",
            "has_visual": False,
        },
    ]
    records = [
        {"institution": "Klinik Insan Utama", "page": 1, "quote": "KLINIK INSAN UTAMA"},
        {"project_address": "Jl. Ahmad Saili No. 24", "page": 1, "quote": "Jl. Ahmad Saili No. 24"},
    ]
    rows = build_rows("doc-perawatan", application, pages, records)
    by_field = {r["field"]: r for r in rows}
    assert by_field["Nama Instansi"]["status"] == "MATCH"
    assert by_field["Alamat"]["status"] == "MATCH"
    assert by_field["Nomor Dokumen"]["status"] == "MATCH"
    assert by_field["Tanggal Dokumen"]["status"] == "MATCH"
    assert by_field["Klausul Uji Kesesuaian"]["status"] == "INFO"
    assert by_field["Klausul Uji Kesesuaian"]["detail"]["pages"] == [26]
    assert by_field["Lembar Pengesahan"]["status"] == "INFO"
    assert by_field["Lembar Pengesahan"]["detail"]["pages"] == [2]


def test_constancy_clause_works_in_other_chapters_and_skips_empty_next_page():
    pages = [
        {
            "page": 1,
            "text": "KLINIK HARAPAN\nJl. Merdeka No. 10\nHalaman 1 dari 20",
            "has_visual": False,
        },
        {
            "page": 12,
            "text": (
                "KLINIK HARAPAN\nJl. Merdeka No. 10\nHalaman 12 dari 20\n"
                "3.2.1. Uji Kesesuaian\n"
                "Tujuan: Rumah sakit wajib memastikan performa pesawat.\n"
                "Frekuensi: Setiap 12 bulan sekali."
            ),
            "has_visual": False,
        },
        {
            "page": 13,
            "text": (
                "KLINIK HARAPAN\nJl. Merdeka No. 10\nHalaman 13 dari 20\n"
                "3.2.2. Kalibrasi Alat Ukur\n"
                "Dilakukan setiap tahun."
            ),
            "has_visual": False,
        },
    ]
    clauses = constancy_clause_evidence(pages)
    assert len(clauses) == 1
    assert clauses[0]["pages"] == [12]
    assert "Rumah sakit wajib memastikan performa pesawat." in clauses[0]["quote"]
    assert "3.2.2." not in clauses[0]["quote"]


def test_constancy_clause_llm_fallback_only_runs_when_regex_empty():
    existing = [{"page": 26, "pages": [26], "quote": "4.4.3. Uji Kesesuaian"}]
    with patch("app.protection.semantic.recover") as mock_recover:
        res, warnings = constancy_clause_fallback([], existing)
        assert res == existing
        assert warnings == []
        mock_recover.assert_not_called()

    llm_hit = [{"page": 18, "category": "constancy_test", "quote": "Evaluasi kesesuaian dilakukan setiap tahun oleh PPR."}]
    with patch("app.protection.semantic.recover", return_value=(llm_hit, [])) as mock_recover:
        res, warnings = constancy_clause_fallback([{"page": 18, "text": "Evaluasi kesesuaian..."}], [])
        assert len(res) == 1
        assert res[0]["page"] == 18
        assert res[0]["method"] == "llm"
        assert warnings == []
        mock_recover.assert_called_once()


def test_ocr_kop_address_multiline_number_and_noisy_heading():
    pages = [
        {
            "page": 1,
            "method": "ocr",
            "text": (
                "PROGRAM PERAWATAN PESAWAT Nomor 100/ABC/XYZ-\n"
                "SINAR-X RADIOLOGI DIAGNOSTIK DEF/I/2026_\n"
                "LOGO RS HARAPAN Jl Mawar No. 5, Kec. Tengah,\n"
                "Kab. Contoh, Kalimantan Selatan. 0 mail.com\n"
            ),
            "native_text": "",
            "has_visual": False,
        },
        {
            "page": 2,
            "method": "ocr",
            "text": "Nomor 100/ABC/XYZ-\nPROGRAM PERAWATAN DEF/I/2026\nLEMBAR PENGESAHAN",
            "native_text": "",
            "has_visual": True,
        },
        {
            "page": 3,
            "method": "ocr",
            "text": "Nomor 100/ABC/XYZ-\nPROGRAM PERAWATAN DEF/I/2026\nRevisi -\nHalaman 2 dari 20\nDAFTAR ISI\n...",
            "native_text": "",
            "has_visual": False,
        },
        {
            "page": 4,
            "method": "ocr",
            "text": "Nomor 100/ABC/XYZ-\nPROGRAM PERAWATAN DEF/I/2026\nTanggal 10/01/2026\nRevisi -\nHalaman 3 dari 20\n4.4.3, Uji Kesesunian (Constancy Test)\nTujuan: Memastikan performa.\n",
            "native_text": "",
            "has_visual": False,
        },
        {
            "page": 5,
            "method": "ocr",
            "text": (
                "Nomor 100/ABC/XYZ-\nPROGRAM PERAWATAN DEF/I/2026\n"
                "Tanggal 10/01/2026\nRevisi -\nHalaman 4 dari 20\n"
                "Frekuensi:\n» Setiap 12 bulan sekali.\n"
            ),
            "native_text": "",
            "has_visual": False,
        },
    ]
    id_records = native_identity(pages[:2])
    addrs = [r["project_address"] for r in id_records if r.get("project_address")]
    assert addrs and addrs[0].startswith("Jl Mawar No. 5")
    assert "mail.com" not in addrs[0]

    meta = metadata(pages, expected_number="100/ABC/XYZ-DEF/I/2026")
    assert [n["value"] for n in meta["number"]] == ["100/ABC/XYZ-DEF/I/2026"]

    clauses = constancy_clause_evidence(pages)
    assert len(clauses) == 1
    assert clauses[0]["pages"] == [4, 5]
    assert "Tujuan: Memastikan performa." in clauses[0]["quote"]
    assert "Setiap 12 bulan sekali." in clauses[0]["quote"]
    assert "Halaman 4 dari 20" not in clauses[0]["quote"]


def test_rescue_kop_address_skips_when_matched_or_non_ocr(tmp_path=None):
    pages_ocr = [{"page": 1, "method": "ocr", "text": "Jl. Merpati No. 1", "native_text": ""}]
    already_ok = [{"project_address": "Jl. Merpati No. 1 Kota Jaya", "page": 1}]
    assert rescue_kop_address("dummy.pdf", pages_ocr, already_ok, "Jl. Merpati No. 1 Kota Jaya") == []

    pages_text = [{"page": 1, "method": "text", "text": "Jl. Buram", "native_text": "Jl. Buram"}]
    partial = [{"project_address": "Jl. Buram", "page": 1}]
    assert rescue_kop_address("dummy.pdf", pages_text, partial, "Jl. Merpati No. 1") == []


def test_rescue_kop_address_two_tier_flow():
    import os, tempfile, pymupdf

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        pdf_path = tmp.name
    try:
        doc = pymupdf.open()
        doc.new_page()
        doc.save(pdf_path)
        doc.close()

        pages = [{"page": 1, "method": "ocr", "text": "Jl Lingkar Salah", "native_text": ""}]
        existing = [{"project_address": "Jl Lingkar Salah", "page": 1}]
        expected = "Jl. Lingkar Walangsi KM 5,2 Kab. Hulu Sungai Tengah"

        # Tier 1 finds MATCH -> Tier 2 Vision must NOT be called.
        with (
            patch("app.protection.reader._run_tesseract", return_value="Jl. Lingkar Walangsi KM 5,2 Kab. Hulu Sungai Tengah"),
            patch("app.protection.llm.transcribe_image_text") as mock_vision,
        ):
            out = rescue_kop_address(pdf_path, pages, existing, expected)
            assert any(r["method"] == "ocr_hidpi" for r in out)
            mock_vision.assert_not_called()

        # Tier 1 still misses -> Tier 2 Vision rescues when enabled.
        with (
            patch("app.protection.reader._run_tesseract", return_value="Jl Masik Buram"),
            patch("app.protection.llm.configuration", return_value={"enabled": "1", "model": "qwen3", "url": "http://x"}),
            patch("app.protection.llm.vision_configuration", return_value={"enabled": "1", "model": "glm-ocr", "url": "http://x"}),
            patch("app.protection.llm.transcribe_image_text", return_value="Jl. Lingkar Walangsi KM 5,2\nKab. Hulu Sungai Tengah"),
        ):
            out = rescue_kop_address(pdf_path, pages, existing, expected)
            assert any(r["method"] == "vision" and "Walangsi" in r["project_address"] for r in out)
    finally:
        if os.path.exists(pdf_path):
            os.unlink(pdf_path)



