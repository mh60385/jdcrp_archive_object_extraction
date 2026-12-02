"""Shared text helpers: normalisation, fuzzy matching, OCR repair.

The one non-obvious function is normalise_ocr: it repairs line-wrap damage
(hyphenated line breaks, single newlines inside a sentence) while keeping an
index map, so every span found in the repaired text can be mapped back to the
original page. Nothing is ever written back to the archive.
"""

import difflib
import json
import os
import re


def norm(text):
    """Collapse whitespace, strip."""
    return re.sub(r"\s+", " ", text or "").strip()


def partial_ratio(needle, haystack):
    """Share of needle's characters covered by a matching block in haystack."""
    if not needle:
        return 1.0
    if needle in haystack:
        return 1.0
    m = difflib.SequenceMatcher(None, needle, haystack, autojunk=False)
    matched = sum(b.size for b in m.get_matching_blocks())
    return matched / len(needle)


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def normalise_ocr(text):
    """Repair OCR line-wrap damage.

    - "Wies-\\nbaden" becomes "Wiesbaden" (hyphen + line break removed)
    - a single line break becomes a space (a sentence is not cut there)
    - a paragraph break (2+ newlines) stays a break

    Returns (repaired_text, index_map) with index_map[i] = offset of
    repaired_text[i] in the original text.
    """
    out, idx = [], []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "-" and i + 1 < n and text[i + 1] in "\r\n":
            j = i + 1
            while j < n and text[j] in "\r\n \t":
                j += 1
            i = j
            continue
        if c in "\r\n":
            j = i
            while j < n and text[j] in "\r\n":
                j += 1
            out.append("\n" if (j - i) >= 2 else " ")
            idx.append(i)
            i = j
            continue
        out.append(c)
        idx.append(i)
        i += 1
    return "".join(out), idx


def to_original_span(idx, s, e, text_len):
    """Map a span in the repaired text back to the original text."""
    if e <= s:
        p = idx[s] if s < len(idx) else text_len
        return [p, p]
    s2 = idx[s] if s < len(idx) else text_len
    e2 = idx[e - 1] + 1 if e - 1 < len(idx) else text_len
    return [s2, min(e2, text_len)]
