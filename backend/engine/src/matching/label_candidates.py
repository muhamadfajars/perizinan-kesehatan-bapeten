import re
from rapidfuzz import fuzz
from .label_normalization import compact_text, normalize_text


def get_source_metadata(
    page_data,
):
    return {
        "source_id": page_data.get("source_id"),
        "source_name": page_data.get("source_name"),
        "page": page_data.get("page"),
    }


def find_exact_line(
    expected,
    page_data,
):
    expected_normalized = normalize_text(expected)

    expected_compact = compact_text(expected)

    if not expected_normalized:
        return None

    for item in page_data.get("ocr", []):
        candidate = item.get("text")

        if not candidate:
            continue

        candidate_normalized = normalize_text(candidate)

        candidate_compact = compact_text(candidate)

        if candidate_normalized == expected_normalized:
            return candidate

        if candidate_compact == expected_compact:
            return candidate

    return None


def find_contained_line(
    expected,
    page_data,
):
    expected_normalized = normalize_text(expected)

    expected_compact = compact_text(expected)

    if not expected_normalized:
        return None

    pattern = r"(?:^|\s)" + re.escape(expected_normalized) + r"(?:\s|$)"

    for item in page_data.get("ocr", []):
        candidate = item.get("text")

        if not candidate:
            continue

        candidate_normalized = normalize_text(candidate)

        candidate_compact = compact_text(candidate)

        if re.search(
            pattern,
            candidate_normalized,
        ):
            return candidate

        if len(expected_compact) >= 4 and expected_compact in candidate_compact:
            return candidate

    return None


def find_best_fuzzy_line(
    expected,
    page_data,
):
    expected_normalized = normalize_text(expected)

    if not expected_normalized:
        return {
            "score": 0.0,
            "text": None,
        }

    expected_compact = compact_text(expected)
    expected_words = expected_normalized.split()
    best_score = 0.0
    best_tie = 0.0
    best_text = None

    minimum_length = max(
        3,
        int(len(expected_normalized) * 0.4),
    )
    min_piece_len = max(3, int(len(expected_compact) * 0.7)) if expected_compact else 3

    for item in page_data.get("ocr", []):
        candidate = item.get("text")

        if not candidate:
            continue

        candidate_normalized = normalize_text(candidate)

        if not candidate_normalized:
            continue

        if len(candidate_normalized) < minimum_length:
            continue

        ratio_score = fuzz.ratio(
            expected_normalized,
            candidate_normalized,
        )
        score = max(
            ratio_score,
            fuzz.token_set_ratio(
                expected_normalized,
                candidate_normalized,
            ),
        )

        if (score, ratio_score) > (best_score, best_tie):
            best_score = score
            best_tie = ratio_score
            best_text = candidate

        # Token/window fuzzy check catches single-character OCR typos inside long lines
        # (e.g. "BRAND:KALONG" vs "Kailong", or glued "CANGNELECTRONTUBES" vs "Canon").
        if len(expected_compact) >= 4:
            cand_tokens = candidate_normalized.split()
            n_win = max(1, len(expected_words))
            pieces = []
            for win_len in {1, n_win}:
                if win_len <= len(cand_tokens):
                    for i in range(len(cand_tokens) - win_len + 1):
                        pieces.append((" ".join(cand_tokens[i : i + win_len]), False))
            for tok in cand_tokens:
                if len(tok) >= len(expected_compact) + 4:
                    pieces.append((tok[: len(expected_compact)], True))
            for piece, is_glued in pieces:
                piece_comp = compact_text(piece)
                if len(piece_comp) < min_piece_len:
                    continue
                piece_score = fuzz.ratio(expected_compact, piece_comp)
                if is_glued and piece_score < 80.0:
                    continue
                if piece_score >= 75.0 and (piece_score, piece_score) > (best_score, best_tie):
                    best_score = piece_score
                    best_tie = piece_score
                    best_text = piece

    return {
        "score": round(
            best_score,
            2,
        ),
        "text": best_text,
    }
