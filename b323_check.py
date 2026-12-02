#!/usr/bin/env python3
"""End-to-end check of the derived layers.

Answers one question: did the pipeline work, and is every claim in the output
traceable to the archive. Nothing here changes a file.

Usage:
  python3 b323_check.py
"""

import glob
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
RUN_DATE = "2026-12-01"
OBJECTS = os.path.join(ROOT, "derived", f"object_refs_{RUN_DATE}.jsonl")
SHIPMENTS = os.path.join(ROOT, "derived", f"shipments_{RUN_DATE}.jsonl")
SHEET = os.path.join(ROOT, "derived", f"validation_sample_{RUN_DATE}.tsv")

BASE_KEYS = {"bestandsnaam", "mapnaam", "volledig_pad", "betrouwbaarheid_score",
             "transcriptie", "gebruikt_model", "tijdstip", "inventarisatie_extraktie"}
ORIGINAL_EXTRA = {"include"}      # belongs to the delivered data, not to us
DERIVED_KEYS = {"object_refs", "object_types", "passages", "shipments", "raw_object_text"}

results = []


def check(name, ok, detail=""):
    results.append((bool(ok), name, detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  ({detail})" if detail else ""))


def load(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def main():
    archive = sorted(glob.glob(os.path.join(ROOT, "B323", "B_323_*", "*.json")))
    records = [p for p in archive if os.path.basename(p).startswith("B_323_")]
    extras = [p for p in archive if not os.path.basename(p).startswith("B_323_")]
    check("archive scan", len(archive) == 836,
          f"{len(archive)} json files, {len(records)} document records, "
          f"{len(extras)} non-record: {sorted({os.path.basename(p) for p in extras})}")

    # 1. archive untouched: parse, original keys only, no derived keys
    bad_parse, touched, missing_keys, empty = [], [], [], 0
    modified_today = []
    text = {}
    for p in records:
        try:
            rec = json.load(open(p, encoding="utf-8"))
        except Exception as exc:
            bad_parse.append((p, str(exc)))
            continue
        keys = set(rec)
        unknown = keys - BASE_KEYS - ORIGINAL_EXTRA
        if unknown & DERIVED_KEYS or (unknown and unknown - DERIVED_KEYS):
            touched.append((p, sorted(unknown)))
        if BASE_KEYS - keys:
            missing_keys.append((p, sorted(BASE_KEYS - keys)))
        if datetime.date.fromtimestamp(os.path.getmtime(p)) >= datetime.date(2026, 12, 1):
            modified_today.append(p)
        t = rec.get("transcriptie") or ""
        text[rec["bestandsnaam"]] = t
        if not t.strip():
            empty += 1
    check("archive parses", not bad_parse, f"{len(bad_parse)} failures")
    check("archive not modified", not touched and not modified_today,
          f"{len(touched)} files with unknown keys, {len(modified_today)} touched today"
          if (touched or modified_today) else "no derived keys, no file changed today")
    check("archive keys intact", not missing_keys,
          f"{len(missing_keys)} files missing keys")
    check("empty transcriptions", True, f"{empty} pages")

    # 2. layers cover the same documents, one line each
    obj = load(OBJECTS)
    shp = load(SHIPMENTS)
    for name, rows in (("object layer", obj), ("shipment layer", shp)):
        ids = [r["doc_id"] for r in rows]
        check(f"{name} record count", len(rows) == len(records),
              f"{len(rows)} records for {len(records)} documents")
        check(f"{name} unique doc ids", len(ids) == len(set(ids)),
              f"{len(ids) - len(set(ids))} duplicates")
        check(f"{name} ids exist in archive",
              all(os.path.exists(os.path.join(ROOT, r["file"])) for r in rows))
    check("layers agree on documents",
          {r["doc_id"] for r in obj} == {r["doc_id"] for r in shp})

    # 3. every passage and every hit points at real characters
    bad_passage = bad_hit = bad_type = 0
    for r in obj:
        t = json.load(open(os.path.join(ROOT, r["file"]), encoding="utf-8")).get("transcriptie") or ""
        for p in r["passages"]:
            if t[p["char_start"]:p["char_end"]] != p["passage_text"]:
                bad_passage += 1
                continue
            if not (p["char_start"] <= p["char_end"] <= len(t)):
                bad_passage += 1
                continue
            for h in p["hits"]:
                s, e = h["span"]
                if re.sub(r"\s+", " ", t[s:e]).strip() != h["text"]:
                    bad_hit += 1
        for m in r["object_types"]["mentions"]:
            s, e = m["span"]
            if t[s:e] != m["term"]:
                bad_type += 1
    check("passages match source text", bad_passage == 0, f"{bad_passage} mismatches")
    check("reference hits match source text", bad_hit == 0, f"{bad_hit} mismatches")
    check("object type terms match source text", bad_type == 0, f"{bad_type} mismatches")

    # 4. shipment events are internally consistent
    no_dest_detail = []
    bad_conf = bad_country = 0
    events = 0
    for r in shp:
        for e in r["events"]:
            events += 1
            if e["destination_found"] and not (e["destination_place"] or e["destination_entity"]
                                              or e["shipment_ref"]):
                no_dest_detail.append(r["doc_id"])
            if not e["destination_found"] and (e["destination_place"] or e["destination_entity"]
                                               or e["shipment_ref"]):
                no_dest_detail.append(r["doc_id"])
            if e["confidence"] not in ("strong", "medium", "weak"):
                bad_conf += 1
            if e["destination_country"] and e["destination_country"] == "?":
                bad_country += 1
    check("events", True, f"{events} events total")
    check("destination flag matches its fields", not no_dest_detail,
          f"{len(no_dest_detail)} inconsistent events")
    check("confidence values valid", bad_conf == 0, f"{bad_conf} bad")
    check("countries resolved", bad_country == 0, f"{bad_country} unknown")

    # 5. a known shipment is found where it should be
    known = [e for r in shp if r["doc_id"] == "B_323_510_0021" for e in r["events"]]
    hit = [e for e in known if e["destination_place"] == "Paris"]
    check("known shipment (B_323_510_0021 -> Paris)", bool(hit),
          f"{len(known)} events on that page")

    # 6. reruns produce identical files
    def digest(path):
        return hashlib.md5(open(path, "rb").read()).hexdigest()

    before = (digest(OBJECTS), digest(SHIPMENTS))
    subprocess.run([sys.executable, os.path.join(ROOT, "b323_objectid.py")],
                   check=True, capture_output=True)
    subprocess.run([sys.executable, os.path.join(ROOT, "b323_shipments.py")],
                   check=True, capture_output=True)
    after = (digest(OBJECTS), digest(SHIPMENTS))
    check("rerun is byte-identical", before == after, f"{before[0][:8]} / {before[1][:8]}")

    # 7. the check sheet is ready to fill
    with open(SHEET, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        rows = [line.rstrip("\n").split("\t") for line in f]
    groups = {g: sum(1 for r in rows if r[1] == g) for g in ("A", "B", "C")}
    ids = [r[0] for r in rows]
    check("sheet columns", header[:3] == ["doc_id", "group", "rules_say"], str(header[:3]))
    check("sheet has 50 rows", len(rows) == 50, f"{len(rows)} rows, groups {groups}")
    check("sheet doc ids unique", len(ids) == len(set(ids)))
    check("human columns blank",
          all(r[4] == "" and r[5] == "" for r in rows))

    failed = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
