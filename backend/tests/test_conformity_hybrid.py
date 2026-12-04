from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import conformity_hybrid


def test_certificate_extraction_and_evaluate(monkeypatch):
    pages = [
        {
            "page": 1,
            "text": (
                "SERTIFIKAT UJI KESESUAIAN PESAWAT SINAR-X\n"
                "Nomor : 24015631105312\n"
                "Berlaku sampai dengan 09 Februari 2028\n"
                "Data Pemohon uji\n"
                "Nama Instansi : Central Rontgen\n"
                "Alamat : Jl. Tgk. Daud Beureueh No. 183, Banda Aceh\n"
                "Data Pesawat\n"
                "Merk Tabung : Shimadzu\n"
                "Model/Tipe Tabung : 0612P18DE\n"
                "Nomor Seri Tabung : 18493\n"
                "Generator dan panel Kendali Sinar-X\n"
                "Pabrikan/Merk : Shimadzu\n"
                "Model/Tipe : Radspeed Fit\n"
                "Nomor Seri : MP41F0BD8004\n"
            ),
        }
    ]
    monkeypatch.setattr(conformity_hybrid, "read_exposure_pages", lambda _p: pages)
    monkeypatch.setattr(conformity_hybrid.storage, "file_path", lambda _d: Path("dummy.pdf"))
    monkeypatch.setattr(conformity_hybrid, "_extract_conformity_llm", lambda *_a, **_kw: ({}, False))

    app = {
        "general": {
            "nama_fasilitas": "Klinik Utama Central Rontgen",
            "alamat_proyek": "Jl. Tgk. Daud Beureueh No. 183, Kota Banda Aceh",
        },
        "equipment": [
            {
                "merk_unit": "Shimadzu",
                "tipe_unit": "Radspeed Fit",
                "nomor_seri_unit": "MP41F0BD8004",
                "merk_tabung": "Shimadzu",
                "tipe_tabung": "0.6 / 1.2P18DE",
                "nomor_seri_tabung": "18493",
            }
        ],
    }
    rows = conformity_hybrid.evaluate({"id": "doc-1"}, app, {})
    assert len(rows) == 8
    assert all(r["status"] != "INFO" for r in rows)
    by_field = {r["field"]: r for r in rows}
    assert by_field["Alat 1: Merek Unit"]["status"] == "MATCH"
    assert by_field["Alat 1: Tipe Tabung"]["status"] == "MATCH"


def test_lhu_ignores_tube_housing_and_emits_info_row(monkeypatch):
    pages = [
        {
            "page": 1,
            "text": (
                "FORM PERMOHONAN HASIL UJI\n"
                "Data Pemohon uji\n"
                "Nama Instansi : RS Contoh\n"
                "Alamat : Jl. Kesehatan No. 2, Pekanbaru\n"
                "Data Pesawat\n"
                "Merek Tabung : CANON\n"
                "Model Tabung : E7894\n"
                "Nomor Seri Tabung : 0F1376\n"
                "Data Persyaratan\n"
                "A. Generator dan panel Kendali Sinar-X\n"
                "1. Pabrikan/Merk    GE\n"
                "2. Model/Tipe       OPTIMA XR200AMX\n"
                "3. Nomor Seri       SB2002000027WK\n"
                "B. Wadah Tabung Sinar-X (Tube Housing)\n"
                "1. Pabrikan/Merk    CANON\n"
                "2. Model/Tipe       E7894X\n"
                "3. Nomor Seri       20G225\n"
            ),
        }
    ]
    monkeypatch.setattr(conformity_hybrid, "read_exposure_pages", lambda _p: pages)
    monkeypatch.setattr(conformity_hybrid.storage, "file_path", lambda _d: Path("dummy.pdf"))
    monkeypatch.setattr(conformity_hybrid, "_extract_conformity_llm", lambda *_a, **_kw: ({}, False))

    app = {
        "general": {
            "nama_fasilitas": "RS Contoh",
            "alamat_proyek": "Jl. Kesehatan No. 2, Pekanbaru",
        },
        "equipment": [
            {
                "merk_unit": "GE",
                "tipe_unit": "Optima XR200amx",
                "nomor_seri_unit": "SB2002000027WK",
                "merk_tabung": "Canon",
                "tipe_tabung": "E7894",
                "nomor_seri_tabung": "0F1376",
            }
        ],
    }
    rows = conformity_hybrid.evaluate({"id": "doc-2"}, app, {})
    assert len(rows) == 9
    by_field = {r["field"]: r for r in rows}
    assert by_field["Alat 1: Tipe Tabung"]["observed"] == "E7894"
    assert by_field["Alat 1: No. Seri Insersi Tabung"]["observed"] == "0F1376"
    assert by_field["Status Dokumen Uji Kesesuaian"]["status"] == "INFO"
