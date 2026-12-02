#!/usr/bin/env python3
"""Extract normalized object IDs from chunks.jsonl (or raw text files).

Usage:  python3 id_extraction.py            # reads chunks.jsonl -> ids_extracted.jsonl
        python3 id_extraction.py some.txt   # extracts from a single text
"""
import json, re, sys

PATTERNS = [
    # (family, regex, normalise_func)
    ("ccp_platzkarte", re.compile(r"\b[A-Z]\s+(?:[IVX]+|\d{1,3})\s+\d{1,4}\b"), lambda v: re.sub(r"\s+", " ", v.upper())),
    ("tvk_mit_præfix", re.compile(r"\b\d{2,3}-\d{2}-\d{2}\s*E?\s*TVK\s*\d{1,4}/\d{2}\b"), lambda v: re.sub(r"\s+", " ", v.upper())),
    ("tvk_fallnr",     re.compile(r"\bTVK\s*\d{1,4}/\d{2}(?:\s*[A-Z]\b)?"), lambda v: re.sub(r"\s+", " ", v.upper())),
    ("vi_fallnr",      re.compile(r"\b(?:[IVX]{1,4})\s*/\s*(\d{2,6})\s*/\s*(49|5[0-5])\b"), lambda v: re.sub(r"\s+", "", v.upper())),
    ("ag_nummer",      re.compile(r"\bAG-\d{3}-[A-Z]{3,6}(?:/[A-Z])?\b"), lambda v: v.upper()),
    ("fallnr_nackt",   re.compile(r"(?<![\w/])(\d{3,6})/(49|5[0-5])\b"), None),   # only if not part of above
]


def extract_ids(text):
    found = []          # (family, normalised, raw, span)
    for fam, rx, norm in PATTERNS:
        for m in rx.finditer(text):
            v = re.sub(r"\s+", " ", m.group(0)).strip().upper()
            found.append((fam, v, m.group(0), m.span()))
    # drop naked indices covered by VI-TVK
    def covered(span, by_fam):
        return any(f2 in ("vi_fallnr", "tvk_mit_præfix") and s2 <= span[0] and e2 >= span[1]
                   for f2, _v, _r, (s2, e2) in found if f2 in ("vi_fallnr", "tvk_mit_præfix"))
    keep = {}
    for fam, v, raw, span in found:
        if fam == "fallnr_nackt" and covered(span, None):
            continue
        # prefer specific family for same span
        keep.setdefault((span, fam), (fam, v))
    return {(fam, v) for (s, fam), (f, v) in keep.items()}


def main():
    if len(sys.argv) > 1:
        print(sorted(extract_ids(open(sys.argv[1], encoding="utf-8").read())))
        return
    with open("chunks.jsonl", encoding="utf-8") as src, \
         open("ids_extracted.jsonl", "w", encoding="utf-8") as out:
        for line in src:
            rec = json.loads(line)
            ids = sorted(extract_ids(rec["text"]))
            if ids:
                rec["extracted_ids"] = [{"family": f, "id": v} for f, v in ids]
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
