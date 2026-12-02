"""Deterministic page segmentation.

One page in this archive often holds more than one document: a letter, a second
letter on the same sheet, a list. A page-level record then attaches the wrong
act to the wrong object, so the reader works on segments instead.

Cuts are structural, not archive-specific: a folder marker ("File TAG", "Akte"),
a dateline that opens a short block ("26 May 47", "23.Februar 1953"), or a
letter header ("To:", "Betreff:") after real text. Everything else is body.
Segments shorter than MIN_SEG are merged into a neighbour, so page numbers,
stamps and stray lines do not become documents.

Spans are returned in ORIGINAL page coordinates, so a quote taken from a
segment still points at the archive text.
"""

import re

from .textutil import normalise_ocr, to_original_span

MIN_SEG = 80      # characters of a segment that make it worth reading alone
MIN_STRONG = 100  # accumulated text before a folder marker may cut
MIN_WEAK = 350    # accumulated text before a letter header may cut

# A folder marker or a repeated letterhead opens a new document: safe to cut
# early. A letter header ("To:", "Betreff:") also appears inside a letterhead,
# so it only cuts after a real body has accumulated.
STRONG_RX = re.compile(r"^\s*(File\s+TAG|Akte\b|Akten\b|Aktenzeichen|Abschrift\b"
                       r"|OFFICE\s+OF\b|TAK/)", re.I)
WEAK_RX = re.compile(r"^\s*(Betreff\b|Betr\.|SUBJECT\b|Subject\b|To:|An:"
                     r"|An\s+die\b|Sehr\s+geehrte|Dear\b|Anlage\b)", re.I)

DATE_RX = re.compile(
    r"(\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}"
    r"|\d{1,2}\.\s?[A-Za-zÄÖÜäöüß]{3,9}\.?\s?(?:19)?\d{2,4}"
    r"|[A-Z][a-z]+\s+\d{1,2}\s*,\s*(?:19)?\d{2}"
    r"|\d{1,2}\s+[A-Z][a-z]+\s+(?:19)?\d{2,4})")


def blocks(ntext):
    """Paragraph blocks of the OCR-repaired text (single newlines already
    became spaces; a kept newline is a paragraph break)."""
    out, pos = [], 0
    for m in re.finditer(r"\n", ntext):
        if m.start() > pos:
            out.append((pos, m.start()))
        pos = m.end()
    if pos < len(ntext):
        out.append((pos, len(ntext)))
    return out


def _opens_document(block, accumulated):
    """Does this block start a new document?"""
    b = block.strip()
    if not b:
        return False
    if STRONG_RX.match(b) and accumulated >= MIN_STRONG:
        return True
    if WEAK_RX.match(b) and accumulated >= MIN_WEAK:
        return True
    first_line = b.split("\n")[0].strip()
    if len(b) <= 160 and DATE_RX.search(first_line) and accumulated >= MIN_WEAK:
        return True
    return False


def split(ntext):
    """Segment the repaired text. Returns [(start, end)] in repaired coords."""
    bl = blocks(ntext)
    if not bl:
        return []
    segs, cur_s, cur_e = [], bl[0][0], bl[0][1]
    for s, e in bl[1:]:
        grown = cur_e - cur_s
        if _opens_document(ntext[s:e], grown):
            segs.append((cur_s, cur_e))
            cur_s = s
        cur_e = e
    segs.append((cur_s, cur_e))

    merged = []
    for s, e in segs:
        if merged and (e - s) < MIN_SEG:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    if len(merged) > 1 and (merged[0][1] - merged[0][0]) < MIN_SEG:
        merged[1] = (merged[0][0], merged[1][1])
        merged.pop(0)
    return merged


def page_segments(text):
    """Segments of one page with original-text spans."""
    ntext, idx = normalise_ocr(text)
    out = []
    for i, (s, e) in enumerate(split(ntext)):
        a, b = to_original_span(idx, s, e, len(text))
        seg = text[a:b]
        if len(seg.strip()) < 20:
            continue
        out.append({"seg": len(out), "start": a, "end": b, "text": seg})
    return out
