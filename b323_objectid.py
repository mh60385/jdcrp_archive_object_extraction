#!/usr/bin/env python3
"""Build a derived object-reference layer for the B 323 archive.

Reads B323/B_323_*/B_323_*.json (the archive, never written to) and emits one
record per document into derived/object_refs_<date>.jsonl:
  - page class (front_page / stub / empty / content),
  - object-reference hits with the full passage they sit in,
  - object type keywords (painting, furniture, ceramics, ...).

The archive JSONs stay read-only; this layer can be rebuilt at any time.

Usage:
  python3 b323_objectid.py            # rebuild the layer
  python3 b323_objectid.py --report   # rebuild + summary table
"""

import argparse
import glob
import json
import os
import re
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
RUN_DATE = "2026-12-01"
RULES_VERSION = "2026-12-01.a"    # bump whenever FAMILIES/Object types change
SCHEMA_VERSION = 1

# --- object reference families -------------------------------------------------
# Each family: (name, regex, normalise)  -- tuned for OCR output (spaces inside
# codes are common, character substitution is not).
FAMILIES = [
    ("ccp_platzkarte", re.compile(r"\b[A-Z]\s{1,3}(?:[IVX]{1,4}|\d{1,3})\s{1,3}\d{1,4}\b")),
    ("aktenzeichen", re.compile(r"\b\d{2,3}[-/]\d{2}[-/]\d{1,2}(?:-\d{1,3})?\b")),
    ("tvk_fallnr", re.compile(r"\bTVK\s*\d{1,4}\s*/\s*\d{2}\b")),
    ("vi_fallnr", re.compile(r"\b(?:[IVX]{1,4})\s*/\s*\d{2,6}\s*/\s*\d{2}\b")),
    ("ag_nummer", re.compile(r"\bAG-\d{3}-[A-Z]{3,6}(?:/[A-Z])?\b")),
    ("ccp_muenchen", re.compile(r"\bM[üu]n\.?\s*Nr\.?\s*\d{4,6}\b")),
    ("hessen_quittung", re.compile(r"\bHesse\s+\d{4}\s*/\s*\d{2,3}\b")),
    ("deklaration", re.compile(r"\bDeclaration\s+\d{4,6}\b")),
    ("objekt_nr", re.compile(r"\b(?:Nr\.?|No\.)\s*\d{3,6}\b")),
]

# --- object type keywords ------------------------------------------------------
# German object words, case-insensitive, compound-friendly: a term matches as a
# stem inside a compound (Gobelinstühle -> Stuhl) but not inside an unrelated
# word (Bildhauer excluded via the explicit alternation).
# Each family lists its German nouns; a term matches only as a whole word
# (letter boundaries) with common plural endings, and only when capitalised as
# German nouns are -- that rejects verb forms ("bilden") and OCR noise.
OBJECT_TYPES = {
    "painting": ["Gemälde", "Ölgemälde", "Ölbild", "Aquarell", "Tafelbild",
                 "Leinwand", "Bild", "Gouache", "Pastell", "Ölskizze"],
    "graphic": ["Zeichnung", "Kupferstich", "Radierung", "Lithographie",
                "Holzschnitt", "Graphik", "Grafik", "Druck"],
    "furniture": ["Sessel", "Fauteuil", "Sitzmöbel", "Gobelinstuhl",
                  "Gobelinstühl", "Stuhl", "Tisch", "Schrank", "Kommode",
                  "Sofa", "Kanapee", "Chaiselongue", "Liege"],
    "textile": ["Gobelin", "Teppich", "Tapisserie", "Wandbehang",
                "Stickerei", "Spitze"],
    "sculpture": ["Skulptur", "Plastik", "Statue", "Büste", "Bronzefigur",
                  "Bronze", "Figur", "Relief"],
    "book_archive": ["Buch", "Bibliothek", "Manuskript", "Inkunabel",
                     "Handschrift", "Urkunde", "Archivalie"],
    "container": ["Kiste", "Kasten", "Schachtel", "Truhe"],
    "ceramics": ["Porzellan", "Fayence", "Majolika", "Vase", "Keramik",
                 "Teller", "Steingut"],
    "metalwork": ["Silber", "Goldschmied", "Uhr", "Leuchter", "Besteck"],
    "jewelry": ["Schmuck", "Juwel", "Collier", "Brosche"],
    "musical": ["Musikinstrument", "Geige", "Violine", "Klavier", "Cembalo"],
}

PLURAL = r"(?:s|e|es|en|n|er|ern)?"          # German plural endings
WORD_L = r"(?<![A-Za-zÄÖÜäöüß])"             # no letter before the term
WORD_R = r"(?![A-Za-zÄÖÜäöüß])"              # no letter after the ending

OBJECT_TYPE_RX = [
    (fam, re.compile(WORD_L + r"(?:" + "|".join(re.escape(t) for t in terms)
                     + r")" + PLURAL + WORD_R))
    for fam, terms in OBJECT_TYPES.items()
]

# --- page classifier -----------------------------------------------------------
COVER_WORDS = ("Bundesarchiv", "Blattzahl", "Aktenzeichen", "Findbuch")
COVER_MAX = 350
STUB_MAX = 120


def norm(text):
    return re.sub(r"\s+", " ", text).strip()


def page_class(text):
    t = text.strip()
    if not t:
        return "empty"
    if len(t) <= COVER_MAX and any(w in t for w in COVER_WORDS):
        return "front_page"
    if len(t) <= STUB_MAX:
        return "stub"
    return "content"


def passages(text):
    """Split on blank lines, keeping each block's absolute offsets."""
    out = []
    for m in re.finditer(r"[^\n](?:(?!\n[ \t]*\n).)*", text, re.S):
        block = m.group(0)
        if block.strip():
            out.append({"char_start": m.start(), "char_end": m.end(), "text": block})
    return out


def find_refs(text):
    hits = []
    for fam, rx in FAMILIES:
        for m in rx.finditer(text):
            s, e = m.span()
            hits.append({"family": fam, "text": norm(m.group(0)), "span": [s, e]})
    # drop a hit fully covered by a longer hit from another family
    hits.sort(key=lambda h: (h["span"][0], -(h["span"][1] - h["span"][0])))
    kept = []
    for h in hits:
        if any(k["span"][0] <= h["span"][0] and k["span"][1] >= h["span"][1]
               and (k["span"][1] - k["span"][0]) > (h["span"][1] - h["span"][0])
               for k in kept):
            continue
        kept.append(h)
    return kept


def find_object_types(text):
    out = []
    for fam, rx in OBJECT_TYPE_RX:
        for m in rx.finditer(text):
            term = m.group(0)
            # German nouns are capitalised; a lowercase hit is a verb or noise
            if not (term[0].isupper() or term.isupper()):
                continue
            # "12 Uhr" is a clock time, not a clock
            if term.startswith("Uhr") and re.search(r"\d", text[max(0, m.start() - 5):m.start()]):
                continue
            out.append({"family": fam, "term": term, "span": list(m.span())})
    out.sort(key=lambda h: h["span"][0])
    return out


def classify(rec):
    text = rec.get("transcriptie") or ""
    hits = find_refs(text)
    blocks = passages(text)
    hit_passages = []
    for i, block in enumerate(blocks):
        inside = [h for h in hits
                  if h["span"][0] >= block["char_start"] and h["span"][1] <= block["char_end"]]
        if inside:
            hit_passages.append({
                "passage_index": i,
                "char_start": block["char_start"],
                "char_end": block["char_end"],
                "passage_text": block["text"],
                "hits": inside,
            })
    otypes = find_object_types(text)
    return {
        "page_class": page_class(text),
        "pattern_found": bool(hits),
        "raw_object_text": sorted({h["text"] for h in hits}),
        "passages": hit_passages,
        "object_types": {
            "families": sorted({h["family"] for h in otypes}),
            "mentions": otypes,
        },
        "ocr": {
            "confidence": rec.get("betrouwbaarheid_score"),
            "model": rec.get("gebruikt_model"),
            "timestamp": rec.get("tijdstip"),
        },
        "source": {
            "bestandsnaam": rec.get("bestandsnaam"),
            "volledig_pad": rec.get("volledig_pad"),
        },
        "schema_version": SCHEMA_VERSION,
        "rules_version": RULES_VERSION,
        "date_run": RUN_DATE,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true", help="print summary table")
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(ROOT, "B323", "B_323_*", "B_323_*.json")))
    out_dir = os.path.join(ROOT, "derived")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"object_refs_{RUN_DATE}.jsonl")

    classes = Counter()
    fam_counts = Counter()
    per_doc = defaultdict(set)
    type_counts = Counter()
    type_docs = defaultdict(set)
    no_hits = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for path in files:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
            result = classify(rec)
            classes[result["page_class"]] += 1
            if not result["pattern_found"]:
                no_hits += 1
            for p in result["passages"]:
                for h in p["hits"]:
                    fam_counts[h["family"]] += 1
                    per_doc[h["family"]].add(path)
            for h in result["object_types"]["mentions"]:
                type_counts[h["family"]] += 1
                type_docs[h["family"]].add(path)

            row = {
                "doc_id": os.path.basename(path)[:-5],
                "file": os.path.relpath(path, ROOT),
                **result,
            }
            out.write(json.dumps(row, ensure_ascii=False) + "\n")

    if args.report:
        print(f"documents: {len(files)}")
        print("page classes:", dict(classes))
        print(f"docs without object refs: {no_hits}")
        print("matches per family (docs):")
        for fam, n in fam_counts.most_common():
            print(f"  {fam:16s} {n:6d} hits in {len(per_doc[fam])} docs")
        print("object type keywords (docs):")
        for fam, n in type_counts.most_common():
            print(f"  {fam:14s} {n:6d} mentions in {len(type_docs[fam])} docs")
    print(f"wrote {out_path} ({len(files)} records, rules {RULES_VERSION})")


if __name__ == "__main__":
    main()
