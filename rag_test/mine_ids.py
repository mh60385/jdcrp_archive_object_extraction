#!/usr/bin/env python3
"""Mine candidate inventory/document IDs from chunks.jsonl and cluster
them into regex families. Output: id_pattern_report.json (in scratchpad
via stdout summary) + id_hits.jsonl with every hit anchored to its chunk.
"""
import json, re, collections, sys

# Candidate families, each with a compiled regex and a normaliser
FAMILIES = [
    ("tvk_fallnr",      re.compile(r"\b\d{2,3}-\d{2}-\d{2}\s*E?\s*TVK\s*\d{1,4}/\d{2}\b")),
    ("tvk_only",        re.compile(r"\bTVK\s*\d{1,4}/\d{2}(?:\s*\(?[A-Z]{1,3}\)?)?")),
    ("vi_fallnr",       re.compile(r"\bVI\s*/\s*\d{2,6}\s*/\s*\d{2}\b")),
    ("ag_nummer",       re.compile(r"\bAG-\d{3}-[A-Z]{1,6}(?:/[A-Z])?\b")),
    ("ccp_platzkarte",  re.compile(r"\b[A-Z](?:\s+|\s*\.)\s*(?:[IVX]+|\d{1,3})\s+(?:\d{1,4}|[IVX]+)(?:\s*/\s*\d+)?\b(?:\s+\d{1,4})?")),
    ("ccp_strict",      re.compile(r"\b(?:[A-Z]\s+(?:[IVX]+|\d{1,3}))\s+\d{1,4}\b")),
    ("vorgang_slash",   re.compile(r"\b\d+/\d{2}\b")),
    ("roem_fallnr",     re.compile(r"\b(?:I{1,3}|IV|V|VI{0,3}|IX|X)\s*/\s*\d{2,6}/\d{2}\b")),
    ("einnahmebuch",    re.compile(r"\bEB\s*\d+|--\s*[A-Z]+/\d+")),
    ("nr_nummer",       re.compile(r"\bNr\.?\s*\d{3,6}\b")),
    ("datum_stempel",   re.compile(r"\b\d{1,2}\.\d{1,2}\.(19|20)\d{2}\b")),
]

def main():
    hits = []
    per_family = collections.defaultdict(list)
    with open("chunks.jsonl", encoding="utf-8") as f:
        for line in f:
            rec = json.loads(line)
            t = rec["text"]
            uniq = {}
            for fam, rx in FAMILIES:
                # try strict family first to avoid double counting when both match
                for m in rx.finditer(t):
                    v = re.sub(r"\s+", " ", m.group(0)).strip()
                    ctx_start, ctx_end = max(0, m.start()-40), min(len(t), m.end()+40)
                    hit = {"family": fam, "value": v,
                           "chunk_id": rec["chunk_id"], "aktenzeichen": rec["aktenzeichen"],
                           "context": "..." + t[ctx_start:ctx_end].replace("\n", " ") + "..."}
                    hits.append(hit)
                    uniq.setdefault((fam, v), hit)
    with open("id_hits.jsonl", "w", encoding="utf-8") as out:
        for h in hits:
            out.write(json.dumps(h, ensure_ascii=False) + "\n")

    summary = collections.Counter(h["family"] for h in hits)
    print("PAGE-HIT totals (raw, with duplicates across context/community):")
    for fam, n in summary.most_common():
        vals = collections.Counter(h["value"] for h in hits if h["family"] == fam)
        print(f"\n== {fam}: {n} hits, {len(vals)} unique values, top 10:")
        for v, c in vals.most_common(10):
            print(f"   {c:4d}  {v}")
    pages_per_family = collections.defaultdict(set)
    for h in hits:
        pages_per_family[h["family"]].add(h["chunk_id"].split("#")[0])
    print("\n== chunks touched per family:")
    for fam, s in sorted(pages_per_family.items(), key=lambda x: -len(x[1])):
        print(f"   {fam}: {len(s)} chunks")
    samples = {fam: sorted({h["value"] for h in hits if h["family"] == fam})[:40]
               for fam in per_family}
    json.dump({fam: len([h for h in hits if h["family"] == fam]) for fam in summary},
              open("family_totals.json", "w"))

if __name__ == "__main__":
    main()
