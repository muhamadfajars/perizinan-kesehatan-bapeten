"""Compare management identities to the form; show culture and approval as information."""

from .. import storage
from ..protection.reader import read_document, rescue_kop_address
from ..protection.extraction import metadata, norm
from ..protection.matching import choose, date_key
from ..protection.service import (
    _extract_revision_label,
    _has_institution_conflict,
    _number_matches_form,
    _prune_truncated_doc_numbers,
    make_row,
    mark_unread_information,
)
from ..protection.evidence import approval_evidence
from .extraction import identities, culture_evidence, culture_heading, culture_sections


def build_rows(document_id, application, pages, records, *, topics=None):
    def row(*args, **kwargs):
        result = make_row(document_id, *args, **kwargs)
        result["detail"]["type"] = "management"
        return result

    general = application.get("general") or {}
    administration = (application.get("administration") or {}).get("manajemen") or {}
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
    approval = approval_evidence(pages)
    rows.append(
        row(
            "Lembar Pengesahan",
            "",
            "Halaman pengesahan ditemukan" if approval else "Belum ditemukan",
            approval,
            "Periksa tanda tangan pada dokumen sumber; stempel tidak diwajibkan.",
            group="Pengesahan",
            images=True,
        )
    )
    topics = culture_evidence(pages) if topics is None else topics
    found = all(topic["found"] for topic in topics)
    evidence = [item for topic in topics for item in topic["evidence"]]
    unique = {(item["page"], item["quote"]): item for item in evidence}
    culture = row(
        "Budaya Keselamatan",
        "",
        "Ditemukan" if found else "Belum lengkap" if evidence else "Belum ditemukan",
        list(unique.values()),
        "Status menunjukkan ditemukannya uraian, bukan penilaian kecukupan penerapan budaya keselamatan.",
        group="Budaya",
    )
    if evidence:
        sections = culture_sections(pages)
        if sections:
            start_page = sections[0]["page"]
            culture["page"] = start_page
            culture["detail"]["pages"] = [
                start_page,
                *[p for p in culture["detail"]["pages"] if p != start_page],
            ]
            heading = culture_heading(sections)
            if heading:
                culture["detail"]["section_heading"] = heading
    culture["detail"]["topics"] = [{"label": t["label"], "found": t["found"]} for t in topics]
    if any(t.get("review_required") for t in topics):
        culture["detail"].update(
            review_required=True,
            review_reason="Uraian budaya keselamatan belum terkonfirmasi; periksa dokumen sumber.",
        )
    rows.append(culture)
    return rows


def evaluate(doc, application, reference):
    path = storage.file_path(doc)
    pages, warnings = read_document(path)
    reading_incomplete = bool(warnings)
    records, extraction_warnings = identities(pages)
    expected_addr = (application.get("general") or {}).get("alamat_proyek")
    records.extend(rescue_kop_address(path, pages, records, expected_addr))
    from ..protection.semantic import culture_fallback

    topics, semantic_warnings = culture_fallback(pages, culture_evidence(pages))
    rows = build_rows(doc["id"], application, pages, records, topics=topics)
    if reading_incomplete:
        mark_unread_information(rows)
    if warnings or extraction_warnings or semantic_warnings:
        doc["_uncacheable"] = True
    return rows
