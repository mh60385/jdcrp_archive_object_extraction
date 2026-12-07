#!/usr/bin/env python
"""Score the phase-2 model runs against the manual (Mistral) reading of the
same 10 pages, plus the rules baseline on the same pages.

Usage: python3 score_ab10.py [run-tag ...]
Reads:  derived/manual_reference_10page_2026-12-03.jsonl  (my reading)
        derived/phase2_b323_2026-12-02_<tag>.jsonl        (model runs)
        derived/claims_b323_<run>.jsonl                   (rules, optional)
"""
import json
import os
import sys

ROOT = "/home/deadbod/projects/jdcrp"
REF = os.path.join(ROOT, "derived", "manual_reference_10page_2026-12-03.jsonl")
sys.path.insert(0, ROOT)
from harness.textutil import partial_ratio, norm, load_jsonl  # noqa: E402

RUNS = ["ab10_off", "ab10_on", "gr_off", "l3_off", "sm_off", "sm_on",
        "mi_off", "combo_1bA_g4Bon"]

COUNTRY = {
    "holland": "Netherlands", "niederlande": "Netherlands",
    "netherlands": "Netherlands", "amsterdam": "Netherlands",
    "frankreich": "France", "france": "France",
    "french republic": "France", "deutschland": "Germany", "germany": "Germany",
    "münchen": "Germany", "munich": "Germany", "berlin": "Germany",
    "frankfurt": "Germany", "frankfurt/main": "Germany", "wiesbaden": "Germany",
    "wilzhofen": "Germany", "oberbayern": "Germany", "bad godesberg": "Germany",
    "remagen": "Germany", "nurnberg": "Germany", "nürnberg": "Germany",
    "north bavaria": "Germany", "bayern": "Germany", "bavaria": "Germany",
    "köln": "Germany", "wuppertal": "Germany", "würzburg": "Germany",
    "germering": "Germany", "maulbronn": "Germany", "essen": "Germany",
    "offenbach/main": "Germany", "bonn": "Germany", "bremen": "Germany",
    "mannheim-käfertal": "Germany", "mannheim": "Germany",
    "karlsruhe": "Germany", "ettlingen/baden": "Germany", "darmstadt": "Germany",
    "schloss lauterbach": "Germany", "burgsinn": "Germany",
    "schloss rossbach": "Germany", "hof breitsamet": "Germany",
    "geroldshausen": "Germany", "frankfurt/m.-süd": "Germany",
    "rodenkirchen": "Germany", "oberweser": "Germany",
    "ein zerstörtes haus in remagen": "Germany",
    "strassenheimer hof near mannheim-käfertal": "Germany",
    "mohnen's baden-baden home": "Germany",
    "landesmuseum, rodenkirchen, oberweser": "Germany",
    "munich collecting point": "Germany", "wiesbaden collecting point": "Germany",
    "madrid": "Spain", "herrn miedel, madrid": "Spain", "spanien": "Spain",
    "österreich": "Austria", "austria": "Austria", "vienna": "Austria",
    "wien": "Austria", "holland": "Netherlands", "amsterdam": "Netherlands",
    "niederlande": "Netherlands", "netherlands": "Netherlands",
}


def countries(values):
    return sorted({COUNTRY.get(str(v).lower().strip(), str(v).lower().strip())
                   for v in values if v})


def fuzzy(a, b):
    if a is None or b is None:
        return False
    a, b = norm(str(a)).lower(), norm(str(b)).lower()
    if not a or not b:
        return False
    if COUNTRY.get(a, a) == COUNTRY.get(b, b):
        return True
    return partial_ratio(a, b) >= 0.85 or partial_ratio(b, a) >= 0.85


def load_ref():
    by_seg = {}
    for line in open(REF, encoding="utf-8"):
        r = json.loads(line)
        by_seg.setdefault((r["doc_id"], r["seg"]), []).append(r.get("changes", []))
    return {k: [c for lst in v for c in lst] for k, v in by_seg.items()}


REF_CH = load_ref()


def model_to_name(rec, change):
    to = change.get("to")
    if not isinstance(to, str):
        return change.get("to_text")
    mentions = rec.get("mentions") or {}
    for pool_key in ("places", "parties", "objects"):
        for m in mentions.get(pool_key, []):
            if str(m.get("ref")) == to:
                return m.get("name")
    return change.get("to_text") or (to if len(to) > 4 else None)


def run_path(tag):
    for run in ("2026-12-03", "2026-12-02"):
        p = os.path.join(ROOT, "derived", f"phase2_b323_{run}_{tag}.jsonl")
        if os.path.exists(p):
            return p
    return os.path.join(ROOT, "derived", f"phase2_b323_2026-12-02_{tag}.jsonl")


def score_run(tag):
    """Page-level: union the segments of each page first."""
    rows = [json.loads(l) for l in open(run_path(tag), encoding="utf-8")]
    pages = {}
    for r in rows:
        pages.setdefault(r["doc_id"], []).append(r)
    named_ok = named_n = country_ok = country_n = tp = fp = fn = 0
    ch_n = ch_hit = parked = 0
    for doc_id, recs in pages.items():
        want = [c for (d, _s), lst in REF_CH.items() if d == doc_id for c in lst]
        parked += sum(len(r.get("parked") or []) for r in recs)
        mine = []
        for r in recs:
            for c in r.get("changes") or []:
                mine.append({"kind": c.get("kind"), "to": model_to_name(r, c)})
        want_named = [w for w in want if w.get("to")]
        mine_named = [m for m in mine if m["to"]]
        named_n += 1
        named_ok += bool(mine_named) == bool(want_named)
        country_n += 1
        country_ok += countries(m["to"] for m in mine_named) == countries(
            w["to"] for w in want_named)
        tp += sum(1 for m in mine_named if any(fuzzy(m["to"], w["to"]) for w in want_named))
        fp += sum(1 for m in mine_named if not any(fuzzy(m["to"], w["to"]) for w in want_named))
        fn += sum(1 for w in want_named if not any(fuzzy(m["to"], w["to"]) for m in mine_named))
        for w in want:
            ch_n += 1
            ch_hit += any(m.get("kind") == w["kind"] and fuzzy(m["to"], w["to"])
                          for m in mine)
    p = tp / (tp + fp) if tp + fp else 0.0
    r_ = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r_ / (p + r_) if p + r_ else 0.0
    return {"tag": tag, "named": f"{named_ok}/{named_n}",
            "country": f"{country_ok}/{country_n}", "P": p, "R": r_, "F1": f1,
            "tp": tp, "fp": fp, "fn": fn, "parked": parked, "ch": f"{ch_hit}/{ch_n}"}


def score_rules(claims):
    """Page-level rules vs my page-level reading."""
    named_ok = named_n = country_ok = country_n = tp = fp = fn = 0
    for doc_id, want_list in {d: [c for (d2, _s), lst in REF_CH.items() if d2 == d
                                  for c in lst] for d in {d for d, _ in REF_CH}}.items():
        c = claims.get(doc_id)
        if c is None:
            continue
        mine = {d["value"] for e in c["events"] if e["destination_found"]
                for d in e["destinations"]}
        want = {w["to"] for w in want_list if w.get("to")}
        named_n += 1
        named_ok += bool(mine) == bool(want)
        country_n += 1
        country_ok += countries(mine) == countries(want)
        tp += sum(1 for m in mine if any(fuzzy(m, w) for w in want))
        fp += sum(1 for m in mine if not any(fuzzy(m, w) for w in want))
        fn += sum(1 for w in want if not any(fuzzy(m, w) for m in mine))
    p = tp / (tp + fp) if tp + fp else 0.0
    r_ = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r_ / (p + r_) if p + r_ else 0.0
    return {"named": f"{named_ok}/{named_n}", "P": p, "R": r_, "F1": f1,
            "tp": tp, "fp": fp, "fn": fn, "country": f"{country_ok}/{country_n}"}


def main():
    tags = sys.argv[1:] or RUNS
    print(f"{'run':22} {'dest-named':10} {'P':5} {'R':5} {'F1':5} "
          f"{'tp':4} {'fp':4} {'fn':4} {'parked':6} {'ref-changes':11}")
    for tag in tags:
        s = score_run(tag)
        print(f"{s['tag']:22} {s['named']:10} {s['P']:<5.2f} {s['R']:<5.2f} {s['F1']:<5.2f} "
              f"{s['tp']:<4} {s['fp']:<4} {s['fn']:<4} {s['parked']:<6} {s['ch']}")
    claims_path = os.path.join(ROOT, "derived", "claims_b323_2026-12-03.jsonl")
    if os.path.exists(claims_path):
        claims = {c["doc_id"]: c for c in load_jsonl(claims_path)}
        s = score_rules(claims)
        print(f"\nrules (same 10 pages, my reading): dest-named {s['named']}, "
              f"P {s['P']:.2f} R {s['R']:.2f} F1 {s['F1']:.2f} "
              f"(tp {s['tp']}, fp {s['fp']}, fn {s['fn']})")


if __name__ == "__main__":
    main()
