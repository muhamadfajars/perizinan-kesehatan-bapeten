from __future__ import annotations

from .. import storage


from .rows import _row, _text
from .equipment import _absent_value
from .constants import SUPP


def _supp(doc, app, ref):
    from src.extraction.supplementary_matching import analyze

    path = str(storage.file_path(doc))
    raw = analyze(path, SUPP[doc["category"]], ref)
    if doc["category"] in ("paparan", "kebocoran"):
        from ..exposure_hybrid import enrich_exposure_rows

        raw, llm_warn = enrich_exposure_rows(doc, app, path, raw)
        if llm_warn:
            doc["_uncacheable"] = True
    rows = []
    for x in raw.get("rows") or []:
        evidence = (x.get("evidence") or [{}])[0]
        page = x.get("page") or evidence.get("page")
        is_approval = "pengesahan" in _text(x.get("field")).casefold()
        if is_approval and doc["category"] in ("paparan", "kebocoran"):
            continue
        field_name = _text(x.get("field"))
        status = x.get("status")
        score = x.get("score")
        reason = x.get("reason") or ""
        # A model suffix is material, never silently accept E7894X as E7894.
        # Partial multi-word model families (e.g. DXL 800 vs DXL 800 Niton) remain REVIEW + score.
        if "tipe" in field_name.lower() and (x.get("expected") and x.get("observed")):
            from ..exposure_hybrid import (
                evaluate_exposure_field,
                has_alphabetic_variant_suffix,
                has_housing_vs_insert_match,
                is_token_subset_model,
                read_exposure_pages,
            )
            from src.matching.import_approval_matcher import compare_field

            kind = "tipe_tabung" if "tabung" in field_name.lower() else "tipe_unit"
            check = compare_field(kind, x["expected"], x["observed"])
            if check["status"] == "MISMATCH":
                eq_status, eq_score, eq_note = evaluate_exposure_field(
                    kind, x["expected"], x["observed"]
                )
                variant_suffix = has_alphabetic_variant_suffix(x["expected"], x["observed"])
                if eq_status == "MATCH":
                    status = "MATCH"
                    score = eq_score
                    reason = eq_note or reason
                elif is_token_subset_model(x["expected"], x["observed"]):
                    status = "REVIEW"
                    score = check["score"]
                elif variant_suffix:
                    status = "REVIEW"
                    score = check["score"]
                    from ..exposure_hybrid import norm as _eq_norm

                    if len(_eq_norm(x["observed"])) > len(_eq_norm(x["expected"])):
                        reason = (
                            f"Tipe alat sesuai pada nama dasar dengan tambahan varian '{variant_suffix}'; periksa kesesuaian model."
                        )
                    else:
                        reason = (
                            f"Tipe alat sesuai pada nama dasar, tetapi dokumen tidak mencantumkan akhiran varian '{variant_suffix}'; periksa kesesuaian model."
                        )
                elif kind == "tipe_tabung" and has_housing_vs_insert_match(
                    read_exposure_pages(path), x["expected"], x["observed"]
                ):
                    status = "REVIEW"
                    score = check["score"]
                    reason = (
                        f"Nilai yang dibandingkan berasal dari kode Insert Tabung ({x['observed']}); "
                        f"pada dokumen yang sama, kode Wadah Tabung (Housing) sesuai dengan formulir ({x['expected']}). "
                        "Periksa apakah formulir mengacu pada Housing atau Insert."
                    )
                else:
                    status = "MISMATCH"
                    score = check["score"]
            elif check["status"] == "REVIEW":
                status = "REVIEW"
                if score is None and check.get("score") is not None:
                    score = check["score"]
                if "wadah tabung" in str(check.get("reason") or "").lower():
                    reason = check["reason"]
        if (
            "alamat fasilitas" in field_name.lower()
            and status == "REVIEW"
            and not _absent_value(x.get("expected"))
            and not _absent_value(x.get("observed"))
        ):
            from ..protection.matching import compare_address

            addr_status, addr_score, addr_note = compare_address(x["expected"], x["observed"])
            if addr_status == "MISMATCH":
                status = "MISMATCH"
                score = addr_score
                reason = addr_note
        from ..protection.matching import threshold_label_for_kind

        is_facility_field = field_name.lower() in ("nama fasilitas", "alamat fasilitas")
        if (
            doc["category"] in ("paparan", "kebocoran")
            and _absent_value(x.get("observed"))
            and not (doc["category"] in ("paparan", "kebocoran") and is_facility_field)
        ):
            continue
        display_field = x.get("field")
        expected = x.get("expected")
        observed_val = x.get("observed")
        if (
            doc["category"] in ("paparan", "kebocoran")
            and is_facility_field
            and _absent_value(observed_val)
        ):
            observed_val = "Belum terbaca"
            if not status:
                status = "REVIEW"
        detail = None
        if is_approval:
            display_field = "Lembar Pengesahan"
            expected = ""
            status = "INFO"
            score = None
            reason = (
                reason
                or "Halaman pengesahan ditemukan; tanda tangan tetap memerlukan verifikasi visual."
            )
            detail = {
                "type": "exposure",
                "group": "Pengesahan",
                "pages": [page] if isinstance(page, int) and page > 0 else [],
            }
        built = _row(
            display_field,
            expected,
            observed_val,
            status,
            score,
            page,
            reason,
            doc["id"],
            x.get("quote") or evidence.get("quote"),
            detail,
        )
        if (
            doc["category"] in ("paparan", "kebocoran")
            and _absent_value(built["observed"])
            and not (doc["category"] in ("paparan", "kebocoran") and is_facility_field)
        ):
            continue
        if built.get("status") != "INFO":
            low_f = display_field.lower()
            supp_kind = (
                "institution"
                if "nama fasilitas" in low_f
                else "address"
                if "alamat fasilitas" in low_f
                else "serial"
                if "seri" in low_f
                else "brand"
                if "merek" in low_f
                else "model"
                if "tipe" in low_f
                else ""
            )
            th = threshold_label_for_kind(supp_kind)
            if th:
                det = built.get("detail")
                if not isinstance(det, dict):
                    det = {}
                    built["detail"] = det
                det.setdefault("threshold", th)
        rows.append(built)
    if not rows:
        rows.append(
            _row(
                "Ringkasan Dokumen",
                "—",
                "Belum terbaca",
                "REVIEW",
                None,
                1,
                "Tidak ada informasi fasilitas, pesawat, atau pengesahan yang berhasil dibaca otomatis; periksa dokumen sumber.",
                doc["id"],
            )
        )
    return rows
