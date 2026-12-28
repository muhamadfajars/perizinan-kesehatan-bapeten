"""Compare Program Perawatan identities to the form; surface Uji Kesesuaian & Pengesahan."""

from functools import partial
from .. import storage
from ..management.extraction import identities
from ..protection.evidence import approval_evidence
from ..protection.extraction import metadata, norm
from ..protection.matching import choose, date_key
from ..protection.reader import read_document, rescue_kop_address
from ..protection.semantic import constancy_clause_fallback
from ..protection.service import (
    _extract_revision_label,
    _has_institution_conflict,
    _number_matches_form,
    _prune_truncated_doc_numbers,
    make_row,
    mark_unread_information,
)
from .extraction import constancy_clause_evidence


def build_rows(document_id, application, pages, records, *, clauses=None, approval=None):
    def row(*args, **kwargs):
        result = make_row(document_id, *args, **kwargs)
        result["detail"]["type"] = "maintenance"
        return result

    general = application.get("general") or {}
    administration = (application.get("administration") or {}).get("perawatan") or {}
    rows = []

    for title, key, expected, kind in (
        (
            "Nama Instansi",
            "institution",
            general.get("nama_fasilitas") or general.get("instansi") or general.get("instansi_asli"),
            "institution",
        ),
        ("Alamat", "project_address", general.get("alamat_proyek"), "address"),
    ):
        candidates = [r for r in records if r.get(key)]
        best = choose(candidates, key, expected)
        evidence = [best] + [r for r in candidates if r is not best] if best else []
        rows.append(
            row(
                title,
                expected,
                best.get(key) if best else "",
                evidence,
                "Acuan identitas lokasi adalah Alamat Proyek pada formulir."
                if kind == "address"
                else "",
                kind=kind,
                conflict=kind == "institution" and _has_institution_conflict(
                    expected,
                    best,
                    candidates,
                    general.get("alamat_proyek") or "",
                    general.get("instansi_asli") or "",
                ),
            )
        )
        if best:
            rows[-1]["page"], rows[-1]["quote"] = best["page"], best["quote"]

    meta = metadata(
        pages,
        expected_number=administration.get("number") or "",
        expected_date=administration.get("date") or "",
        expected_date_kind=administration.get("date_kind") or "",
    )
    num_matched = _number_matches_form(meta, administration.get("number") or "")
    rev_label = _extract_revision_label(pages)
    has_rev = bool(rev_label)
    for key, title in (("number", "Nomor Dokumen"), ("date", "Tanggal Dokumen")):
        values = (
            _prune_truncated_doc_numbers(meta[key], administration.get("number") or "")
            if key == "number"
            else meta[key]
        )
        unique = {}
        for value in values:
            identity = date_key(value["value"]) if key == "date" else norm(value["value"])
            unique.setdefault(identity or value["value"], value["value"])
        observed = " / ".join(unique.values())
        rows.append(
            row(
                title,
                administration.get(key),
                observed,
                values,
                kind=key,
                conflict=len(unique) > 1,
                reference_date_kind=administration.get("date_kind") or "",
                number_matched=num_matched if key == "date" else False,
                has_revision=has_rev if key == "date" else False,
                revision_label=rev_label if key == "date" else "",
            )
        )

    clauses = constancy_clause_evidence(pages) if clauses is None else clauses
    clause_pages: list[int] = []
    for item in clauses:
        for pg in item.get("pages") or ([item["page"]] if item.get("page") else []):
            if pg not in clause_pages:
                clause_pages.append(pg)
    clause_row = row(
        "Klausul Uji Kesesuaian",
        "",
        clauses[0]["quote"] if clauses else "Subbab Uji Kesesuaian (Constancy Test) belum ditemukan otomatis.",
        clauses,
        "Periksa kesesuaian tujuan, pelaksana, frekuensi, dan parameter pengujian pada dokumen sumber.",
        group="Uji Kesesuaian",
    )
    if clause_pages:
        clause_row["page"] = clause_pages[0]
        clause_row["detail"]["pages"] = clause_pages
    rows.append(clause_row)

    approval = approval_evidence(pages) if approval is None else approval
    rows.append(
        row(
            "Lembar Pengesahan",
            "",
            "Halaman pengesahan ditemukan" if approval else "Belum ditemukan",
            approval,
            "Periksa tanda tangan pimpinan/penanggung jawab pada dokumen sumber.",
            group="Pengesahan",
            images=True,
        )
    )
    return rows


def evaluate(doc, application, reference):
    path = storage.file_path(doc)
    pages, warnings = read_document(path)
    reading_incomplete = bool(warnings)
    records, extraction_warnings = identities(pages)
    expected_addr = (application.get("general") or {}).get("alamat_proyek")
    records.extend(rescue_kop_address(path, pages, records, expected_addr))
    clauses = constancy_clause_evidence(pages)
    clauses, semantic_warnings = constancy_clause_fallback(pages, clauses)
    rows = build_rows(doc["id"], application, pages, records, clauses=clauses)
    if reading_incomplete:
        mark_unread_information(rows)
    if warnings or extraction_warnings or semantic_warnings:
        doc["_uncacheable"] = True
    return rows
