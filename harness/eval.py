"""Evaluation: a deterministic sample for a human to fill in, and two numbers.

sample  writes sheet_<archive>_<run>.tsv: 50 pages in three groups
        (A: a destination is claimed, B: movement but no destination,
        C: no movement at all), with blank human columns.
score   reads the filled sheet and prints exactly two numbers:
        1. did we name a destination on the page        (yes/no agreement)
        2. did we name the right country                 (set agreement)
        plus the list of mismatches, each with both sides' evidence.
"""

import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLUMNS = ["doc_id", "group", "page_text", "rules_claim",
           "human_movement", "human_destination", "human_owner", "human_notes"]


def load_places(cfg_dir):
    places = {}
    with open(os.path.join(cfg_dir, "places.tsv"), encoding="utf-8") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            a, c, co, k = line.rstrip("\n").split("\t")[:4]
            places[a.lower()] = co
    return places


def countries_of(values, places):
    return sorted({places.get(v.lower(), v) for v in values if v})


def pick(rows, n):
    if len(rows) <= n:
        return rows
    step = len(rows) / n
    return [rows[int(i * step)] for i in range(n)]


def rules_claim(c):
    if not c["events"]:
        return "no movement found"
    parts = []
    for e in c["events"]:
        dest = ", ".join(d["value"] for d in e["destinations"]) or e.get("batch") or "-"
        parts.append(f"{e['movement_text']} -> {dest}")
    return " ; ".join(parts)


def sample(archive, run, derived, cfg_dir, layout):
    claims = [json.loads(l) for l in open(
        os.path.join(derived, f"claims_{archive}_{run}.jsonl"), encoding="utf-8")]
    texts = {}
    import glob
    for path in sorted(glob.glob(os.path.join(ROOT, layout["glob"]))):
        rec = json.load(open(path, encoding="utf-8"))
        texts[os.path.basename(path)[:-5]] = rec.get(layout["text_field"]) or ""
    groups = layout.get("sample_groups", {"A": 20, "B": 15, "C": 15})
    buckets = {"A": [], "B": [], "C": []}
    for c in claims:
        if any(e["destination_found"] for e in c["events"]):
            buckets["A"].append(c)
        elif c["events"]:
            buckets["B"].append(c)
        else:
            buckets["C"].append(c)
    out_path = os.path.join(derived, f"sheet_{archive}_{run}.tsv")
    n = 0
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(COLUMNS)
        for g in ("A", "B", "C"):
            for c in pick(buckets[g], groups.get(g, 15)):
                w.writerow([c["doc_id"], g, texts.get(c["doc_id"], ""),
                            rules_claim(c), "", "", "", ""])
                n += 1
    print(f"wrote {out_path} ({n} pages: "
          + ", ".join(f"{g}={min(groups.get(g,15), len(buckets[g]))}" for g in "ABC")
          + ") — fill the human_* columns by reading page_text")
    return out_path


def score(archive, run, derived, cfg_dir):
    places = load_places(cfg_dir)
    sheet = os.path.join(derived, f"sheet_{archive}_{run}.tsv")
    claims = {r["doc_id"]: r for r in (json.loads(l) for l in open(
        os.path.join(derived, f"claims_{archive}_{run}.jsonl"), encoding="utf-8"))}
    with open(sheet, encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    filled = [r for r in rows if r["human_destination"].strip()]
    if not filled:
        print(f"{len(rows)} sampled pages, none filled in yet — "
              "read page_text and fill human_movement / human_destination / human_owner")
        return 1
    l1 = l2 = 0
    mism = []
    for r in filled:
        c = claims[r["doc_id"]]
        human_d = [d.strip() for d in r["human_destination"].split(";") if d.strip()]
        mine_d = sorted({d["value"] for e in c["events"] if e["destination_found"]
                         for d in e["destinations"]})
        ok1 = bool(human_d) == bool(mine_d)
        ok2 = countries_of(human_d, places) == countries_of(mine_d, places)
        l1 += ok1
        l2 += ok2
        if not (ok1 and ok2):
            mism.append((r["doc_id"], r["group"], mine_d, human_d))
    n = len(filled)
    print(f"scored {n} hand-checked pages")
    print(f"  1. destination named on the page:      {l1}/{n} ({l1/n:.0%})")
    print(f"  2. right country named:                {l2}/{n} ({l2/n:.0%})")
    for doc, g, mine, human in mism:
        print(f"  {doc} ({g}): rules={mine} human={human}")
    return 0


if __name__ == "__main__":
    sys.exit(0)
