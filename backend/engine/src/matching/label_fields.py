import re
import unicodedata
from rapidfuzz import fuzz
from .label_normalization import (
    compact_text,
    extract_inline_serial_tokens,
    is_serial_labeled_line,
    is_type_labeled_line,
    normalize_serial_candidate,
    normalize_text,
    normalize_type_candidate,
    serial_ocr_ambiguity,
    split_expected_type,
    type_ocr_ambiguity,
)
from .label_candidates import (
    find_best_fuzzy_line,
    find_contained_line,
    find_exact_line,
    get_source_metadata,
)

_ELECTRICAL_RATING_SUFFIX_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?(?:KW|KVA|KVP|KV|MA|MAS|HZ|V|W))+$",
    re.IGNORECASE,
)

_HOUSING_SCOPE_RE = re.compile(
    r"(?:TU[BD]E\s*(?:HOUSING|CONTAINER)|HOUSING\s+ASSEMBLY|WADAH\s+TABUNG|"
    r"ASSEMBLY\s+SERIAL|UNIT\s*[#:]|UNIT\s+MODEL|X[- ]?RAY\s+TU[BD]E\s+ASSEMBLY|"
    r"^\s*UNIT(?:\s+[A-Z0-9\-]{3,})?\s*$)",
    re.IGNORECASE,
)
_INSERT_SCOPE_RE = re.compile(
    r"(?:INSERT(?:ION)?\s*TU[BD][EI]|INSERT\s*[#:]|INSERT\s+(?:MODEL|TYPE|SERIAL|NO)|"
    r"TABUNG\s+INSERSI|管芯|\bINSERT\s+[A-Z0-9\-]{3,}\b|^\s*INSERT\s*$)",
    re.IGNORECASE,
)
_BARE_SERIAL_TOKEN_RE = re.compile(r"\b([A-Z0-9]{2,}[0-9][A-Z0-9\-]{2,})\b")
_NON_SERIAL_SPEC_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?(?:KV|KW|KVA|MA|MAS|HZ|MM|AI|AL|KHZ|W|V)|CE\d+|FDA\d+|"
    r"\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?|20\d{6}|21CFR.*)$",
    re.IGNORECASE,
)


def _match_compact_with_rating_suffix(expected_compact, raw_line):
    """Match an exact compact model code or one with a trailing electrical rating (e.g. 30KW)."""
    if not expected_compact or len(expected_compact) < 5 or not raw_line:
        return None
    text = unicodedata.normalize("NFKC", str(raw_line)).upper()
    for tok in re.findall(r"[A-Z0-9]+", text):
        if tok == expected_compact:
            return tok
        if tok.startswith(expected_compact):
            tail = tok[len(expected_compact) :]
            if tail and _ELECTRICAL_RATING_SUFFIX_RE.fullmatch(tail):
                return tok[: len(expected_compact)]
    return None


def _box_center(box):
    if not box or not isinstance(box, (list, tuple)):
        return None
    if len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
        return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
    pts = [p for p in box if isinstance(p, (list, tuple)) and len(p) >= 2]
    if pts:
        return (
            sum(float(p[0]) for p in pts) / len(pts),
            sum(float(p[1]) for p in pts) / len(pts),
        )
    return None


def _detect_tube_housing_vs_insert_serial(expected, page_data):
    """Detect when a form tube serial matches the Housing SN while the sticker states a distinct Insert SN."""
    expected_compact = compact_text(expected)
    if not expected_compact:
        return None
    ocr_items = page_data.get("ocr") or []
    if not ocr_items:
        return None

    housing_pts = []
    insert_pts = []
    max_y = 0.0
    for row in ocr_items:
        raw = str(row.get("text") or "").strip()
        if not raw:
            continue
        pt = _box_center(row.get("box"))
        if pt:
            max_y = max(max_y, pt[1])
            h = bool(_HOUSING_SCOPE_RE.search(raw))
            ins = bool(_INSERT_SCOPE_RE.search(raw))
            if h and not ins:
                housing_pts.append(pt)
            elif ins and not h:
                insert_pts.append(pt)

    side_by_side = None
    y_tol = max(45.0, 0.05 * max_y)
    for hp in housing_pts:
        for ip in insert_pts:
            if abs(hp[1] - ip[1]) <= y_tol and abs(hp[0] - ip[0]) >= 40.0:
                side_by_side = (hp, ip)
                break
        if side_by_side:
            break

    housing_serials = {}
    insert_serials = {}
    ambiguous_column_serials = {}
    seen_lines = set()
    scope = None
    has_insert_marker = False
    has_housing_marker = False

    # Prefer original/merged lines in reading order; avoid scrambled rescue noise unless needed.
    for row in ocr_items:
        raw = str(row.get("text") or "").strip()
        if not raw:
            continue
        key_line = re.sub(r"\s+", " ", raw).casefold()
        if key_line in seen_lines:
            continue
        seen_lines.add(key_line)

        line_has_housing = bool(_HOUSING_SCOPE_RE.search(raw))
        line_has_insert = bool(_INSERT_SCOPE_RE.search(raw))
        if line_has_housing:
            has_housing_marker = True
        if line_has_insert:
            has_insert_marker = True

        # Ignore unsplit two-column lines when assigning exclusive housing vs insert ownership.
        two_column_line = line_has_housing and line_has_insert
        if two_column_line:
            scope = None
            for tok in extract_inline_serial_tokens(raw):
                ambiguous_column_serials.setdefault(compact_text(tok), tok)
            continue

        if side_by_side:
            pt = _box_center(row.get("box"))
            hp, ip = side_by_side
            if pt and pt[1] >= min(hp[1], ip[1]) - y_tol:
                scope = "insert" if abs(pt[0] - ip[0]) < abs(pt[0] - hp[0]) else "housing"
            elif line_has_insert:
                scope = "insert"
            elif line_has_housing:
                scope = "housing"
            else:
                scope = None
        else:
            if line_has_insert:
                scope = "insert"
            elif line_has_housing:
                scope = "housing"

        # Inline or labeled serial tokens take precedence, then bare alphanumeric serials under a tube scope.
        candidates = list(extract_inline_serial_tokens(raw))
        if scope in ("housing", "insert") and (
            is_serial_labeled_line(raw)
            or re.search(r"序列号|\bS\s*/\s*N\b|\bSN\b", raw, re.I)
            or (
                len(candidates) == 0
                and not re.search(r"(?:MODEL|TYPE|TIPE|型号|NAME)\s*[:#]?", raw, re.I)
            )
        ):
            cleaned_for_bare = re.sub(
                r"(?:MODEL|TYPE|TIPE|型号|INSERT\s*#|UNIT\s*#)\s*[:#]?\s*[A-Z0-9\-/]+",
                " ",
                unicodedata.normalize("NFKC", raw).upper(),
                flags=re.I,
            )
            for m in _BARE_SERIAL_TOKEN_RE.finditer(cleaned_for_bare):
                tok = m.group(1)
                if _NON_SERIAL_SPEC_RE.fullmatch(tok):
                    continue
                if re.search(r"^(?:MODEL|TYPE|UNIT|INSERT|FOCUS|KV|MA|MM)", tok):
                    continue
                if tok not in candidates:
                    candidates.append(tok)

        for tok in candidates:
            comp = compact_text(tok)
            if len(comp) < 4 or _NON_SERIAL_SPEC_RE.fullmatch(comp):
                continue
            if scope == "insert":
                insert_serials.setdefault(comp, tok)
            elif scope == "housing":
                housing_serials.setdefault(comp, tok)

    if not (has_insert_marker and has_housing_marker):
        return None
    if expected_compact in insert_serials:
        return None
    if expected_compact not in housing_serials:
        return None
    if expected_compact in ambiguous_column_serials and expected_compact not in housing_serials:
        return None

    metadata = get_source_metadata(page_data)
    # Pick best readable Insert SN (different from expected housing serial & from model codes).
    insert_candidates = [
        tok
        for comp, tok in insert_serials.items()
        if comp != expected_compact and len(comp) >= 4
    ]
    # Prefer tokens tagged via explicit serial label over generic model-like codes.
    labeled_insert = []
    for row in ocr_items:
        raw = str(row.get("text") or "").strip()
        if not raw:
            continue
        if _INSERT_SCOPE_RE.search(raw) or "管芯" in raw:
            for tok in extract_inline_serial_tokens(raw):
                comp = compact_text(tok)
                if comp in insert_serials and comp != expected_compact:
                    labeled_insert.append(tok)
    if not labeled_insert:
        # Also check the line immediately following an INSERT marker.
        seen_ins = False
        for row in ocr_items:
            raw = str(row.get("text") or "").strip()
            if not raw:
                continue
            if _INSERT_SCOPE_RE.search(raw):
                seen_ins = True
                for tok in extract_inline_serial_tokens(raw):
                    if compact_text(tok) != expected_compact:
                        labeled_insert.append(tok)
                continue
            if seen_ins:
                if _HOUSING_SCOPE_RE.search(raw):
                    seen_ins = False
                    continue
                for tok in extract_inline_serial_tokens(raw):
                    if compact_text(tok) != expected_compact:
                        labeled_insert.append(tok)

    chosen_insert = labeled_insert[0] if labeled_insert else (insert_candidates[0] if insert_candidates else None)
    if chosen_insert:
        score = round(fuzz.ratio(expected_compact, compact_text(chosen_insert)), 1)
        return {
            "status": "REVIEW",
            "expected": expected,
            "evidence": chosen_insert,
            "score": score,
            "housing_conflict": True,
            "housing_serial": expected,
            "reason": (
                f"No. seri formulir ({expected}) cocok dengan No. Seri Housing/Wadah tabung "
                f"pada label, sedangkan No. Seri Insersi terbaca {chosen_insert} — perlu verifikasi evaluator."
            ),
            **metadata,
        }
    return {
        "status": "REVIEW",
        "expected": expected,
        "evidence": None,
        "score": None,
        "housing_conflict": True,
        "housing_serial": expected,
        "reason": (
            f"No. seri formulir ({expected}) cocok dengan No. Seri Housing/Wadah tabung "
            f"pada label, namun No. Seri Insersi tidak terbaca jelas — perlu verifikasi evaluator."
        ),
        **metadata,
    }


def match_simple_field_on_page(
    expected,
    page_data,
    fuzzy_threshold=90,
):
    metadata = get_source_metadata(page_data)

    if not expected:
        return {
            "status": "MISSING",
            "expected": expected,
            "evidence": None,
            "score": 0.0,
            **metadata,
        }

    evidence = find_exact_line(
        expected,
        page_data,
    )

    if evidence:
        return {
            "status": "MATCH",
            "expected": expected,
            "evidence": evidence,
            "score": 100.0,
            **metadata,
        }

    evidence = find_contained_line(
        expected,
        page_data,
    )

    if evidence:
        return {
            "status": "MATCH",
            "expected": expected,
            "evidence": evidence,
            "score": 100.0,
            **metadata,
        }

    fuzzy = find_best_fuzzy_line(
        expected,
        page_data,
    )

    exp_len = len(compact_text(expected))
    if exp_len >= 5 and fuzzy["score"] >= fuzzy_threshold:
        return {
            "status": "MATCH",
            "expected": expected,
            "evidence": fuzzy["text"],
            "score": fuzzy["score"],
            "reason": "Kecocokan merek memenuhi ambang batas (≥ 90%)",
            **metadata,
        }
    if fuzzy["score"] >= min(fuzzy_threshold, 75.0):
        status = "REVIEW"

    else:
        status = "MISMATCH"

    return {
        "status": status,
        "expected": expected,
        "evidence": fuzzy["text"],
        "score": fuzzy["score"],
        **metadata,
    }


def _match_parenthetical_type(expected, page_data):
    """Respect model aliases explicitly provided by the form, not suffix guessing."""
    if not expected or "(" not in str(expected) or ")" not in str(expected):
        return None
    raw = str(expected)
    primary = raw[: raw.index("(")].strip()
    alias = raw[raw.index("(") + 1 : raw.rindex(")")].strip()
    variants = [x for x in (primary, alias) if x]
    if not variants:
        return None
    meta = get_source_metadata(page_data)
    items = [str(x.get("text", "")) for x in page_data.get("ocr", [])]
    for variant in variants:
        # Contiguous model codes may be split by spaces/hyphens in OCR.
        tokens = re.findall(r"[A-Za-z0-9]+", variant)
        if not tokens:
            continue
        pattern = r"(?<![A-Za-z0-9])" + r"[\s\-]*".join(map(re.escape, tokens)) + r"(?![A-Za-z0-9])"
        for line in items:
            match = re.search(pattern, line, re.I)
            if match:
                return {
                    "status": "MATCH",
                    "expected": expected,
                    "components": [
                        {
                            "component": variant,
                            "found": True,
                            "score": 100.0,
                            "evidence": match.group(0),
                            "variant": next(
                                (
                                    x.get("variant", "original")
                                    for x in page_data.get("ocr", [])
                                    if str(x.get("text", "")) == line
                                ),
                                "original",
                            ),
                        }
                    ],
                    **meta,
                }
    # Check single-character OCR optical ambiguity (e.g. 0R-XD1000 vs DR-XD 1000) before generic partial.
    for variant in variants:
        v_comp = compact_text(variant)
        if len(v_comp) >= 4 and re.search(r"\d", v_comp):
            for line in items:
                for tok in re.findall(r"[A-Za-z0-9\-/]+", unicodedata.normalize("NFKC", line)):
                    if type_ocr_ambiguity(v_comp, tok):
                        sim = round(fuzz.ratio(v_comp, compact_text(tok)), 1)
                        return {
                            "status": "REVIEW",
                            "expected": expected,
                            "components": [
                                {
                                    "component": variant,
                                    "found": False,
                                    "score": sim,
                                    "evidence": tok,
                                }
                            ],
                            "reason": "Kemungkinan ambiguitas OCR pada kode tipe/model; perlu verifikasi visual",
                            **meta,
                        }
    # Keep true model extensions visible: DR-XD1000PX is not DR-XD1000.
    closest = max(
        (
            fuzz.ratio(compact_text(v), compact_text(line))
            for v in variants
            for line in items
            if line
        ),
        default=0.0,
    )
    near = None
    for line in items:
        for v in variants:
            if compact_text(v) and compact_text(v) in compact_text(line):
                near = line
                break
        if near:
            break
    if near:
        return {
            "status": "REVIEW",
            "expected": expected,
            "components": [
                {
                    "component": primary,
                    "found": False,
                    "score": closest,
                    "evidence": near,
                }
            ],
            "reason": "Kode model memiliki sufiks/varian tambahan, perlu verifikasi",
            **meta,
        }
    return None


def match_type_field_on_page(
    expected,
    page_data,
):
    parenthetical_result = _match_parenthetical_type(expected, page_data)
    if parenthetical_result is not None:
        return parenthetical_result

    metadata = get_source_metadata(page_data)

    if not expected:
        return {
            "status": "MISSING",
            "expected": expected,
            "components": [],
            **metadata,
        }

    components = split_expected_type(expected)

    ocr_items = page_data.get(
        "ocr",
        [],
    )

    # A full compound model may be printed on one row (e.g. KL10-0.6/1.8-125).
    # First compare the WHOLE code, not pieces independently; no suffix deletion.
    normalized_expected = compact_text(expected)
    if normalized_expected and not ("(" in str(expected) and ")" in str(expected)):
        for item in ocr_items:
            raw = str(item.get("text") or "")
            extracted = normalize_type_candidate(raw)
            if compact_text(extracted) == normalized_expected:
                return {
                    "status": "MATCH",
                    "expected": expected,
                    "components": [
                        {
                            "component": expected,
                            "found": True,
                            "score": 100.0,
                            "evidence": extracted,
                        }
                    ],
                    **metadata,
                }
            rating_matched = _match_compact_with_rating_suffix(normalized_expected, raw)
            if rating_matched:
                return {
                    "status": "MATCH",
                    "expected": expected,
                    "components": [
                        {
                            "component": expected,
                            "found": True,
                            "score": 100.0,
                            "evidence": rating_matched,
                        }
                    ],
                    **metadata,
                }
        # Separator-tolerant whole-code boundary match (e.g. form "OX / 80-0,8" vs label "CEI/OX80-0.8").
        if len(normalized_expected) >= 5:
            exp_tokens = re.findall(r"[A-Za-z0-9]+", str(expected))
            if exp_tokens:
                sep_pat = re.compile(
                    r"(?<![A-Za-z0-9])"
                    + r"[\s\-./,]*".join(map(re.escape, exp_tokens))
                    + r"(?![A-Za-z0-9])",
                    re.IGNORECASE,
                )
                for item in ocr_items:
                    raw = str(item.get("text") or "")
                    m = sep_pat.search(unicodedata.normalize("NFKC", raw))
                    if m:
                        return {
                            "status": "MATCH",
                            "expected": expected,
                            "components": [
                                {
                                    "component": expected,
                                    "found": True,
                                    "score": 100.0,
                                    "evidence": m.group(0),
                                }
                            ],
                            **metadata,
                        }

    component_results = []

    for component in components:
        component_normalized = normalize_text(component)

        component_compact = compact_text(component)

        found_result = None

        # 1. Prioritaskan line yang memang punya label MODEL/TYPE
        for item in ocr_items:
            candidate = item.get("text")

            if not candidate:
                continue

            if not is_type_labeled_line(candidate):
                continue

            candidate_value = normalize_type_candidate(candidate)

            candidate_compact = compact_text(candidate_value)

            if candidate_value == component_normalized or candidate_compact == component_compact:
                found_result = {
                    "component": component,
                    "found": True,
                    "score": 100.0,
                    "evidence": candidate,
                }

                break

        if found_result:
            component_results.append(found_result)
            continue

        # 2. Exact OCR line
        for item in ocr_items:
            candidate = item.get("text")

            if not candidate:
                continue

            candidate_normalized = normalize_text(candidate)

            candidate_compact = compact_text(candidate)

            if (
                candidate_normalized == component_normalized
                or candidate_compact == component_compact
            ):
                found_result = {
                    "component": component,
                    "found": True,
                    "score": 100.0,
                    "evidence": candidate,
                }

                break

            rating_matched = _match_compact_with_rating_suffix(component_compact, candidate)
            if rating_matched:
                found_result = {
                    "component": component,
                    "found": True,
                    "score": 100.0,
                    "evidence": rating_matched,
                }

                break

        if found_result:
            component_results.append(found_result)
            continue

        # 3. Whole-token containment.
        # E7894 boleh cocok dengan "MODEL E7894"
        # tapi tidak dengan E7894X.
        pattern = r"(?:^|\s)" + re.escape(component_normalized) + r"(?:\s|$)"

        for item in ocr_items:
            candidate = item.get("text")

            if not candidate:
                continue

            candidate_normalized = normalize_text(candidate)

            if re.search(
                pattern,
                candidate_normalized,
            ):
                found_result = {
                    "component": component,
                    "found": True,
                    "score": 100.0,
                    "evidence": candidate,
                }

                break

        if found_result:
            component_results.append(found_result)
            continue

        # 4. Fuzzy sebagai fallback terakhir
        best_score = 0.0
        best_candidate = None

        for item in ocr_items:
            candidate = item.get("text")

            if not candidate:
                continue

            candidate_value = normalize_type_candidate(candidate)

            if not candidate_value:
                continue

            minimum_length = max(
                3,
                int(len(component_normalized) * 0.6),
            )

            if len(candidate_value) < minimum_length:
                continue

            comp_tokens = set(component_normalized.split())
            cand_tokens = set(candidate_value.split())
            if comp_tokens and comp_tokens.issubset(cand_tokens):
                score = max(
                    fuzz.ratio(
                        component_normalized,
                        candidate_value,
                    ),
                    fuzz.token_set_ratio(
                        component_normalized,
                        candidate_value,
                    ),
                )
            else:
                score = max(
                    fuzz.ratio(
                        component_normalized,
                        candidate_value,
                    ),
                    fuzz.token_sort_ratio(
                        component_normalized,
                        candidate_value,
                    ),
                )

            if is_type_labeled_line(candidate):
                score += 5

            if score > best_score:
                best_score = score
                best_candidate = candidate

        component_results.append(
            {
                "component": component,
                "found": best_score >= 90,
                "score": round(
                    min(
                        best_score,
                        100.0,
                    ),
                    2,
                ),
                "evidence": best_candidate,
            }
        )

    found_count = sum(item["found"] for item in component_results)

    if components and found_count == len(components):
        status = "MATCH"

    elif found_count > 0:
        status = "REVIEW"

    else:
        # Check OCR character ambiguity (e.g. 5/S, 0/O, 1/I/L) on single-model codes
        # before falling back to MISMATCH so minor optical substitutions stay REVIEW.
        ambiguous_candidate = None
        if len(expected_compact := compact_text(expected)) >= 4 and re.search(r"\d", expected_compact):
            for item in ocr_items:
                candidate = item.get("text")
                if not candidate:
                    continue
                cleaned = re.sub(
                    r"^\s*(?:INSERT\s+MODEL|UNIT\s+MODEL|MODEL|TYPE|TIPE)\s*[:#.\-\|]*\s*",
                    "",
                    str(candidate),
                    flags=re.IGNORECASE,
                ).strip(" |[]{}")
                if type_ocr_ambiguity(expected_compact, cleaned):
                    ambiguous_candidate = cleaned or normalize_type_candidate(candidate)
                    break
                for tok in re.findall(r"[A-Za-z0-9\-/]+", str(cleaned)):
                    if type_ocr_ambiguity(expected_compact, tok):
                        ambiguous_candidate = tok
                        break
                if ambiguous_candidate:
                    break
        if ambiguous_candidate:
            ambiguous_score = round(
                fuzz.ratio(expected_compact, compact_text(ambiguous_candidate)), 1
            )
            return {
                "status": "REVIEW",
                "expected": expected,
                "components": [
                    {
                        "component": expected,
                        "found": False,
                        "score": ambiguous_score,
                        "evidence": ambiguous_candidate,
                    }
                ],
                "reason": "Kemungkinan ambiguity OCR pada kode tipe/model.",
                **metadata,
            }

        # Partial type match fallback (never awards MATCH 100%). Prioritizes
        # explicit Model/Type labeled rows over unprefixed body logos.
        exp_norm = normalize_text(expected)
        partial_candidates = []
        if len(expected_compact) >= 4:
            exp_has_digit = bool(re.search(r"\d", expected_compact))
            for item in ocr_items:
                raw_cand = item.get("text")
                if not raw_cand:
                    continue
                is_labeled = is_type_labeled_line(raw_cand)
                cleaned = re.sub(
                    r"^\s*(?:INSERT\s+MODEL|UNIT\s+MODEL|MODEL|TYPE|TIPE)\s*[:#.\-\|]*\s*",
                    "",
                    str(raw_cand),
                    flags=re.IGNORECASE,
                ).strip(" |[]{}")
                cand_comp = compact_text(cleaned)
                cand_norm = normalize_text(cleaned)
                if len(cand_comp) < 4:
                    continue
                if exp_has_digit and is_labeled and not re.search(r"\d", cand_comp):
                    continue
                cov_ok = (
                    (expected_compact.startswith(cand_comp) or cand_comp in expected_compact)
                    and len(cand_comp) >= 0.45 * len(expected_compact)
                )
                set_ok = (
                    fuzz.token_set_ratio(exp_norm, cand_norm) >= 85
                    and len(cand_comp) >= 0.45 * len(expected_compact)
                )
                if not (cov_ok or set_ok):
                    continue
                sim = round(
                    min(
                        max(fuzz.ratio(exp_norm, cand_norm), fuzz.token_sort_ratio(exp_norm, cand_norm)),
                        99.9,
                    ),
                    1,
                )
                if sim < 50.0 and not cov_ok:
                    continue
                partial_candidates.append((1 if is_labeled else 0, sim, cleaned, is_labeled))
        if not partial_candidates and len(exp_norm.split()) >= 2:
            # Cross-line multi-word partial coverage (e.g. brand/family printed separately on nameplate).
            exp_tokens = [t for t in exp_norm.split() if len(t) >= 3]
            page_word_set = set()
            for item in ocr_items:
                txt = str(item.get("text") or "")
                page_word_set.update(normalize_text(txt).split())
            matched_tokens = [t for t in exp_tokens if t in page_word_set]
            matched_len = sum(len(t) for t in matched_tokens)
            if len(matched_tokens) >= 2 and matched_len >= 0.35 * len(expected_compact):
                joined_partial = " ".join(matched_tokens)
                sim = round(
                    min(
                        max(fuzz.ratio(exp_norm, normalize_text(joined_partial)), fuzz.token_sort_ratio(exp_norm, normalize_text(joined_partial))),
                        99.9,
                    ),
                    1,
                )
                partial_candidates.append((0, sim, joined_partial, False))
        if partial_candidates:
            partial_candidates.sort(key=lambda t: (t[0], t[1]), reverse=True)
            _, best_sim, best_ev, best_labeled = partial_candidates[0]
            return {
                "status": "REVIEW",
                "expected": expected,
                "components": [
                    {
                        "component": expected,
                        "found": False,
                        "score": best_sim,
                        "evidence": best_ev,
                    }
                ],
                "reason": (
                    "Kecocokan parsial dari baris label Model/Type; perlu verifikasi visual"
                    if best_labeled
                    else "Kecocokan parsial dari label foto; perlu verifikasi visual"
                ),
                **metadata,
            }
        status = "MISMATCH"

    return {
        "status": status,
        "expected": expected,
        "components": component_results,
        **metadata,
    }


def match_serial_field_on_page(
    expected,
    page_data,
    section=None,
):
    metadata = get_source_metadata(page_data)

    if not expected:
        return {
            "status": "MISSING",
            "expected": expected,
            "evidence": None,
            "score": 0.0,
            **metadata,
        }

    expected_compact = compact_text(expected)

    if section == "tabung":
        housing_conflict = _detect_tube_housing_vs_insert_serial(expected, page_data)
        if housing_conflict is not None:
            return housing_conflict

    ocr_items = page_data.get(
        "ocr",
        [],
    )

    # 1. Prioritaskan baris yang memang berlabel serial
    serial_candidates = []
    inline_tokens = []

    for item in ocr_items:
        candidate = item.get("text")

        if not candidate:
            continue

        if is_serial_labeled_line(candidate):
            serial_candidates.append(candidate)

        for tok in extract_inline_serial_tokens(candidate):
            inline_tokens.append((tok, candidate))

    # 2. Exact match pada serial-labeled line atau token serial inline (SN / S/N / (21))
    for candidate in serial_candidates:
        candidate_serial = normalize_serial_candidate(candidate)

        if candidate_serial == expected_compact:
            return {
                "status": "MATCH",
                "expected": expected,
                "evidence": candidate,
                "score": 100.0,
                **metadata,
            }

    for tok, _raw in inline_tokens:
        if compact_text(tok) == expected_compact:
            return {
                "status": "MATCH",
                "expected": expected,
                "evidence": tok,
                "score": 100.0,
                **metadata,
            }

    # Check all exact candidates BEFORE allowing OCR ambiguity to trigger REVIEW.
    # The relevant insert serial can be a separate OCR box on the same label.
    for item in ocr_items:
        raw = str(item.get("text") or "")
        if normalize_serial_candidate(raw) == expected_compact:
            return {
                "status": "MATCH",
                "expected": expected,
                "evidence": raw,
                "score": 100.0,
                **metadata,
            }

    # Whole-token boundary exact match on merged OCR lines (e.g. "S04KC0425475 JAN25").
    if len(expected_compact) >= 5:
        tok_pat = re.compile(r"(?<![A-Z0-9])" + re.escape(expected_compact) + r"(?![A-Z0-9])")
        for item in ocr_items:
            raw = str(item.get("text") or "")
            cleaned_upper = re.sub(r"[^A-Z0-9\s]", " ", unicodedata.normalize("NFKC", raw).upper())
            if tok_pat.search(cleaned_upper):
                return {
                    "status": "MATCH",
                    "expected": expected,
                    "evidence": expected,
                    "score": 100.0,
                    **metadata,
                }

    # 3. OCR ambiguity pada serial-labeled line atau inline serial token
    for candidate in serial_candidates:
        candidate_serial = normalize_serial_candidate(candidate)

        if serial_ocr_ambiguity(
            expected_compact,
            candidate_serial,
        ):
            return {
                "status": "REVIEW",
                "expected": expected,
                "evidence": candidate,
                "score": None,
                "reason": ("Kemungkinan ambiguity OCR pada nomor seri."),
                **metadata,
            }

    for tok, _raw in inline_tokens:
        if serial_ocr_ambiguity(expected_compact, compact_text(tok)):
            return {
                "status": "REVIEW",
                "expected": expected,
                "evidence": tok,
                "score": None,
                "reason": ("Kemungkinan ambiguity OCR pada nomor seri."),
                **metadata,
            }

    # 4. Exact match di baris lain
    for item in ocr_items:
        candidate = item.get("text")

        if not candidate:
            continue

        candidate_serial = normalize_serial_candidate(candidate)

        if candidate_serial == expected_compact:
            return {
                "status": "MATCH",
                "expected": expected,
                "evidence": candidate,
                "score": 100.0,
                **metadata,
            }

    # 5. OCR ambiguity di baris lain
    for item in ocr_items:
        candidate = item.get("text")

        if not candidate:
            continue

        candidate_serial = normalize_serial_candidate(candidate)

        if serial_ocr_ambiguity(
            expected_compact,
            candidate_serial,
        ):
            return {
                "status": "REVIEW",
                "expected": expected,
                "evidence": candidate,
                "score": None,
                "reason": "Kemungkinan ambiguity OCR pada nomor seri.",
                **metadata,
            }

    # 6. Fuzzy fallback
    best_score = 0.0
    best_candidate = None

    for item in ocr_items:
        candidate = item.get("text")

        if not candidate:
            continue

        candidate_serial = normalize_serial_candidate(candidate)

        if not candidate_serial:
            continue

        minimum_length = max(
            3,
            int(len(expected_compact) * 0.7),
        )

        if len(candidate_serial) < minimum_length:
            continue

        score = fuzz.ratio(
            expected_compact,
            candidate_serial,
        )

        # Bonus jika baris memang berlabel serial
        if is_serial_labeled_line(candidate):
            score += 10

        if score > best_score:
            best_score = score
            best_candidate = candidate

    return {
        "status": "MISMATCH",
        "expected": expected,
        "evidence": best_candidate,
        "score": round(min(best_score, 100.0), 2),
        **metadata,
    }


def score_field_status(
    result,
    match_weight,
    review_weight,
):
    status = result.get("status")

    if status == "MATCH":
        return match_weight

    if status == "REVIEW":
        return review_weight

    return 0
