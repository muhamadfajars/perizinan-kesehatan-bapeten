from __future__ import annotations

import re


from .rows import _text
from .constants import FIELDS


def _facility_from_general(g):
    address = _text(g.get("alamat_proyek"))
    name = _text(g.get("nama_fasilitas"))
    if not name:
        head = address.split(",")[0].strip()
        if re.search(r"(?i)\b(?:RSUD|RS\.?|rumah\s+sakit|rumkit|klinik)\b", head):
            name = head
    return name or _text(g.get("instansi"))


def _to_form(app):
    g = app.get("general") or {}
    persons = app.get("personnel") or []
    tools = app.get("equipment") or []
    rad_tools = app.get("radiation_instruments") or []
    personnel = []
    for p in persons:
        if isinstance(p, dict):
            person = _text(
                next(
                    (
                        p.get(k)
                        for k in ("nama", "nama_petugas", "name", "nama_personel")
                        if p.get(k)
                    ),
                    "",
                )
            )
            role = _text(
                next(
                    (
                        p.get(k)
                        for k in (
                            "keahlian_klasifikasi",
                            "keahlian",
                            "profesi",
                            "jabatan",
                            "role",
                        )
                        if p.get(k)
                    ),
                    "",
                )
            )
        else:
            person, role = _text(p), ""
        if person:
            personnel.append({"name": person, "role": role})
    equipment = []
    for i, t in enumerate(tools):
        if isinstance(t, dict):
            equipment.append(
                {"label": f"Peralatan {i + 1}", **{k: _text(t.get(k)) for k in FIELDS}}
            )
    radiation_instruments = []
    for i, t in enumerate(rad_tools):
        if isinstance(t, dict):
            radiation_instruments.append(
                {
                    "label": f"Alat Ukur {i + 1}",
                    "jenis": _text(t.get("jenis")),
                    "merk": _text(t.get("merk")),
                    "tipe": _text(t.get("tipe")),
                    "nomor_seri": _text(t.get("nomor_seri")),
                }
            )
    admin = app.get("administration") or {}
    admin_docs = [
        {
            "document": _text(item.get("document")),
            "number": _text(item.get("number")),
            "date": _text(item.get("date")),
        }
        for item in (admin.get("documents") or [])
        if isinstance(item, dict) and _text(item.get("document"))
    ]
    if not admin_docs:
        for key, label in (
            ("proteksi", "Dokumen Program Proteksi dan Keselamatan Radiasi"),
            ("manajemen", "Dokumen Sistem Manajemen"),
            ("perawatan", "Dokumen Program Perawatan"),
        ):
            item = admin.get(key) or {}
            if _text(item.get("number")) or _text(item.get("date")):
                admin_docs.append(
                    {
                        "document": label,
                        "number": _text(item.get("number")),
                        "date": _text(item.get("date")),
                    }
                )
    return {
        "facility": _facility_from_general(g),
        "address": _text(g.get("alamat_proyek")),
        "applicationNumber": _text(g.get("nomor_registrasi")) or None,
        "activityScope": _text(g.get("lingkup_kegiatan")) or None,
        "institution": _text(g.get("nama_fasilitas") or g.get("instansi") or g.get("instansi_asli")),
        "protectionDocument": admin.get("proteksi", {}),
        "managementDocument": admin.get("manajemen", {}),
        "administrationDocuments": admin_docs,
        "personnel": personnel,
        "equipment": equipment,
        "radiationInstruments": radiation_instruments,
    }
