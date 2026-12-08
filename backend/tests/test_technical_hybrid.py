from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import technical_hybrid


def test_select_bab2_skips_toc_and_surveymeter_attachments():
    pages = [
        {"page": 2, "text": "DAFTAR ISI\nBAB II Deskripsi Pesawat Sinar-X .... 6\nBAB III Perhitungan .... 8", "table_lines": []},
        {"page": 6, "text": "BAB II\nDESKRIPSI PESAWAT SINAR-X\nA. Data Pesawat Sinar-X\nMerk Unit : Shimadzu\nType Unit : Radspeed Fit\nNomor Seri : MP41F0BD8004", "table_lines": []},
        {"page": 7, "text": "B. Ruangan Penyinaran Pesawat Sinar-X\nNama Ruangan : Ruang Radiologi", "table_lines": []},
        {"page": 8, "text": "BAB III\nPERHITUNGAN TEBAL DINDING", "table_lines": []},
        {"page": 19, "text": "HASIL PENGUKURAN KEBOCORAN TABUNG\nData Alat Ukur\nNama Alat Ukur : Surveymeter Radcal", "table_lines": []},
    ]
    selected = technical_hybrid._select_bab2_pages(pages)
    assert [p["page"] for p in selected] == [6, 7]


def test_deterministic_multi_unit_spaced_letters_and_insersi_priority():
    pages = [
        {
            "page": 6,
            "text": (
                "BAB II\n2.1. Data Pesawat Sinar-X\n"
                "A. Pesawat konvensional\n"
                "Merek/Pabrikan : Alerio/ Iatome Electric India Pvt Ltd.\n"
                "Tipe/Model : Smart 4000\n"
                "Serial Number Generator : S04KC0425475\n"
                "Serial Number Tube Head Sinar-X : TH022504\n"
                "Serial Number Insersi : NI04912\n"
                "Model/type : KL10-0.6/1.8-125\n"
                "Merk : Kailong\n"
                "Tegangan Maksimum : 110 kV\n"
            ),
            "table_lines": [],
        },
        {
            "page": 7,
            "text": (
                "B. Pesawat X-ray Mobile\n"
                "Merk pesawat sinar-X : Shanghai United Imaging Healthcare Co.,Ltd\n"
                "Tipe/model pesawat sinar-X : uDR 380i\n"
                "No. Seri pesawat sinar-X : 422867\n"
                "Data tabung\n"
                "M e rk t abung : C A N O N  E L E C T R O N\n"
                "T ip e t abung : XRR-3332\n"
                "N o . S e r i t a b u n g : 24K1599\n"
            ),
            "table_lines": [],
        },
    ]
    recs = technical_hybrid._extract_technical_units_deterministic(pages)
    assert len(recs) == 2
    assert recs[0]["merk_unit"] == "Alerio/ Iatome Electric India Pvt Ltd."
    assert recs[0]["nomor_seri_tabung"] == "NI04912"  # Insersi wins over Tube Head
    assert recs[0]["merk_tabung"] == "Kailong"
    assert recs[0]["tipe_tabung"] == "KL10-0.6/1.8-125"

    assert recs[1]["tipe_unit"] == "uDR 380i"
    assert recs[1]["nomor_seri_unit"] == "422867"
    assert recs[1]["tipe_tabung"] == "XRR-3332"
    assert recs[1]["nomor_seri_tabung"] == "24K1599"


def test_evaluate_emits_facility_approval_and_6_equipment_fields_with_thresholds(monkeypatch):
    pages = [
        {
            "page": 1,
            "source": "text",
            "text": (
                "DOKUMEN RENCANA TEKNIS FASILITAS BANGUNAN PENAHAN RADIASI\n"
                "RSU CONTOH\n"
                "Jl. Merdeka No. 10, Jakarta\n"
            ),
            "table_lines": [],
        },
        {
            "page": 2,
            "source": "text",
            "text": "LEMBAR PENGESAHAN\nDisahkan oleh Direktur\n",
            "table_lines": [],
        },
        {
            "page": 6,
            "source": "text",
            "text": (
                "BAB II\nData Pesawat Sinar-X\n"
                "Merk Unit Carestrm\n"
                "Tipe/Model Unit : GEMSS Horizon XVISION-525\n"
                "No Seri Generator : XV5252PJ1616\n"
                "Merk Tabung : Canon\n"
                "Model Tabung : E7252\n"
                "S/N Tabung : 25J0572\n"
            ),
            "table_lines": [],
        },
    ]
    monkeypatch.setattr(technical_hybrid, "read_technical_pages", lambda _p: pages)
    monkeypatch.setattr(technical_hybrid.storage, "file_path", lambda _d: Path("dummy.pdf"))
    monkeypatch.setattr(technical_hybrid, "_extract_technical_llm", lambda *_a, **_kw: ([], False))

    doc = {"id": "doc-1", "filename": "teknis.pdf"}
    app = {
        "general": {
            "nama_fasilitas": "RSU Contoh",
            "alamat_proyek": "Jl. Merdeka No. 10, Jakarta",
        },
        "equipment": [
            {
                "merk_unit": "Carestream",
                "tipe_unit": "GEMSS Horizon XVISION-525",
                "nomor_seri_unit": "XV5252PJ1616",
                "merk_tabung": "Canon",
                "tipe_tabung": "E7252",
                "nomor_seri_tabung": "25J0572",
            }
        ],
    }
    rows = technical_hybrid.evaluate(doc, app, {})
    assert [r["field"] for r in rows] == [
        "Nama Instansi",
        "Alamat",
        "Lembar Pengesahan",
        "Alat 1: Merek Unit",
        "Alat 1: Tipe Unit",
        "Alat 1: Nomor Seri Unit",
        "Alat 1: Merek Tabung",
        "Alat 1: Tipe Tabung",
        "Alat 1: No. Seri Insersi Tabung",
    ]
    by_field = {r["field"]: r for r in rows}
    assert by_field["Nama Instansi"]["status"] == "MATCH"
    assert by_field["Nama Instansi"]["detail"]["threshold"] == "≥ 85%"
    assert by_field["Alamat"]["status"] == "MATCH"
    assert by_field["Alamat"]["detail"]["threshold"] == "≥ 85%"
    assert by_field["Lembar Pengesahan"]["status"] == "INFO"
    assert by_field["Lembar Pengesahan"]["page"] == 2
    assert by_field["Alat 1: Merek Unit"]["status"] == "REVIEW"
    assert by_field["Alat 1: Merek Unit"]["detail"]["threshold"] == "≥ 90%"
    assert by_field["Alat 1: Tipe Unit"]["status"] == "MATCH"
    assert by_field["Alat 1: Tipe Unit"]["detail"]["threshold"] == "100%"
    assert by_field["Alat 1: Nomor Seri Unit"]["status"] == "MATCH"
    assert by_field["Alat 1: Merek Tabung"]["status"] == "MATCH"
    assert by_field["Alat 1: Tipe Tabung"]["status"] == "MATCH"
    assert by_field["Alat 1: No. Seri Insersi Tabung"]["status"] == "MATCH"


def test_ocr_single_char_serial_diff_is_review_not_mismatch(monkeypatch):
    pages = [
        {
            "page": 6,
            "source": "ocr",
            "text": (
                "BAB II\nData Pesawat Sinar-X\n"
                "Merk Unit : Carestream\n"
                "Tipe/Model Unit : GEMSS Horizon XVISION-525\n"
                "No Seri Generator : XV5252PJ1616\n"
                "Model Tabung : E7252\n"
                "S/N Tabung : 2550572\n"
            ),
            "table_lines": [],
        }
    ]
    monkeypatch.setattr(technical_hybrid, "read_technical_pages", lambda _p: pages)
    monkeypatch.setattr(technical_hybrid.storage, "file_path", lambda _d: Path("dummy.pdf"))
    monkeypatch.setattr(technical_hybrid, "_vision_rescue_bab2_pages", lambda *_a, **_kw: [])
    monkeypatch.setattr(technical_hybrid, "_extract_technical_llm", lambda *_a, **_kw: ([], False))

    app = {
        "equipment": [
            {
                "merk_unit": "Carestream",
                "tipe_unit": "GEMSS Horizon XVISION-525",
                "nomor_seri_unit": "XV5252PJ1616",
                "merk_tabung": "",
                "tipe_tabung": "E7252",
                "nomor_seri_tabung": "25J0572",
            }
        ]
    }
    rows = technical_hybrid.evaluate({"id": "doc-ocr"}, app, {})
    by_field = {r["field"]: r for r in rows}
    assert by_field["Alat 1: No. Seri Insersi Tabung"]["status"] == "REVIEW"

    # Same 1-char diff on native text PDF must remain MISMATCH
    pages[0]["source"] = "text"
    rows_text = technical_hybrid.evaluate({"id": "doc-text"}, app, {})
    by_field_text = {r["field"]: r for r in rows_text}
    assert by_field_text["Alat 1: No. Seri Insersi Tabung"]["status"] == "MISMATCH"
