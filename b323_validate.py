#!/usr/bin/env python3
"""Build and score the hand-check sample for the out-shipment rules.

The sample is 50 pages in three groups, picked deterministically so the same
pages come up every time:

  A  up to 20 pages where the rules claim a movement with a destination
  B  15 pages where the rules see a movement word but no destination
  C  15 pages where the rules see nothing at all (content pages)

Fill the three human columns in the TSV by reading the page text, then run
with --score. The point is that a person, not the model that drafted the
patterns, decides what counts.

Usage:
  python3 b323_validate.py           # build derived/validation_sample_<date>.tsv
  python3 b323_validate.py --score   # score the filled sheet
"""

import argparse
import csv
import json
import os
from collections import Counter

ROOT = os.path.dirname(os.path.abspath(__file__))
RUN_DATE = "2026-12-01"
SHEET = os.path.join(ROOT, "derived", f"validation_sample_{RUN_DATE}.tsv")

COLUMNS = ["doc_id", "group", "rules_say", "page_text",
           "human_movement", "human_destination", "human_notes"]


def load_layer(name):
    path = os.path.join(ROOT, "derived", f"{name}_{RUN_DATE}.jsonl")
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def pick(rows, n):
    """Even spread through the list, deterministic."""
    if len(rows) <= n:
        return rows
    step = len(rows) / n
    return [rows[int(i * step)] for i in range(n)]


def rules_say_for(page, events):
    parts = []
    for e in events:
        dest = e["destination_place"] or e["destination_entity"] or e["shipment_ref"] or "-"
        objs = ",".join(sorted({o["term"] for o in e["objects"]})) or "-"
        parts.append(f"{e['movement_text']} -> {dest} [{objs}] ({e['confidence']})")
    return " ; ".join(parts) if parts else "no movement found"


def build():
    pages = load_layer("shipments")
    strong, no_dest, nothing = [], [], []
    for p in pages:
        if any(e["destination_found"] for e in p["events"]):
            strong.append(p)
        elif p["events"]:
            no_dest.append(p)
        elif p["page_class"] == "content":
            nothing.append(p)

    sheet = []
    for group, rows, n in (("A", strong, 20), ("B", no_dest, 15), ("C", nothing, 15)):
        for p in pick(rows, n):
            text = json.load(open(os.path.join(ROOT, p["file"]), encoding="utf-8")).get("transcriptie") or ""
            flat = " / ".join(line.strip() for line in text.splitlines() if line.strip())
            sheet.append({
                "doc_id": p["doc_id"],
                "group": group,
                "rules_say": rules_say_for(p, p["events"]),
                "page_text": flat[:1800],
                "human_movement": "",
                "human_destination": "",
                "human_notes": "",
            })
    sheet.sort(key=lambda r: (r["group"], r["doc_id"]))
    with open(SHEET, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(sheet)
    print(f"wrote {SHEET}: {len(sheet)} pages "
          f"(A={sum(1 for r in sheet if r['group']=='A')}, "
          f"B={sum(1 for r in sheet if r['group']=='B')}, "
          f"C={sum(1 for r in sheet if r['group']=='C')})")
    print("fill human_movement with y/n, human_destination with y/n/na, then run --score")


def score():
    with open(SHEET, encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    filled = [r for r in rows if r["human_movement"].strip().lower() in ("y", "n")]
    if not filled:
        print("sheet has no human marks yet; fill human_movement (y/n) first")
        return
    by_group = Counter()
    good = Counter()
    for r in filled:
        g = r["group"]
        human = r["human_movement"].strip().lower() == "y"
        by_group[g] += 1
        if g == "A" and human:
            good["rules right to flag"] += 1
        elif g == "A" and not human:
            good["false alarm"] += 1
        elif g == "B" and human:
            good["movement the rules saw but could not place"] += 1
        elif g == "C" and human:
            good["movement the rules missed"] += 1
    print(f"completed pages: {len(filled)}  groups: {dict(by_group)}")
    for k, v in good.most_common():
        print(f"  {k}: {v}")
    if by_group["A"]:
        right = good["rules right to flag"]
        print(f"\ngroup A in plain words: {right} of {by_group['A']} flagged pages are real movements "
              f"({round(100 * right / by_group['A'])}%)")
    if by_group["C"]:
        print(f"group C in plain words: {good['movement the rules missed']} of {by_group['C']} "
              f"unflagged pages did contain a movement")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--score", action="store_true")
    args = ap.parse_args()
    if args.score:
        score()
    else:
        build()


if __name__ == "__main__":
    main()
