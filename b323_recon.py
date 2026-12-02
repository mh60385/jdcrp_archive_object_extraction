#!/usr/bin/env python3
"""Agent recon pass over the 50-page validation sample.

Two modes:
  --prep     build derived/recon_input_<date>.jsonl: the 50 sampled pages with
             the rules' current claims and the page text, ready for an agent
             to read and judge.
  --compare  read the agent's judgments (derived/recon_agent_<date>.jsonl) and
             the rules layer, then report agreement per field and list every
             disagreement with both sides' evidence.

The agent's judgments are a separate layer; nothing here overwrites the rule
output. Usage:
  python3 b323_recon.py --prep
  python3 b323_recon.py --compare
"""

import argparse
import csv
import json
import os

import b323_textutil as tu

ROOT = os.path.dirname(os.path.abspath(__file__))
RUN_DATE = "2026-12-01"
SHEET = os.path.join(ROOT, "derived", f"validation_sample_{RUN_DATE}.tsv")
SHIPMENTS = os.path.join(ROOT, "derived", f"shipments_{RUN_DATE}.jsonl")
PREP = os.path.join(ROOT, "derived", f"recon_input_{RUN_DATE}.jsonl")
AGENT = os.path.join(ROOT, "derived", f"recon_agent_{RUN_DATE}.jsonl")
COMPARE = os.path.join(ROOT, "derived", f"recon_compare_{RUN_DATE}.jsonl")
TEXT_CAP = 4000      # chars of page text shown to the reading agent


def sample_ids():
    with open(SHEET, encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    return [(r["doc_id"], r["group"], r["rules_say"]) for r in rows]


def rules_claims(shipments_by_id, doc_id):
    rec = shipments_by_id[doc_id]
    dests = sorted({(e["destination_place"] or e["destination_entity"])
                    for e in rec["events"] if e["destination_found"]})
    owners = sorted({o["name"] for o in rec["owners"]})
    return {
        "movement_mentioned": rec["movement_mentioned"],
        "destinations": dests,
        "place_mentioned": rec["place_mentioned"],
        "owner_mentioned": rec["owner_mentioned"],
        "owners": owners,
        "ownership_chain_beta": rec["ownership_chain_beta"],
    }


def prep():
    shipments = {r["doc_id"]: r for r in tu.load_jsonl(SHIPMENTS)}
    with open(PREP, "w", encoding="utf-8") as out:
        for doc_id, group, rules_say in sample_ids():
            path = os.path.join(ROOT, shipments[doc_id]["file"])
            text = json.load(open(path, encoding="utf-8")).get("transcriptie") or ""
            out.write(json.dumps({
                "doc_id": doc_id,
                "group": group,
                "rules_say": rules_say,
                "rules_claims": rules_claims(shipments, doc_id),
                "page_text": text[:TEXT_CAP],
            }, ensure_ascii=False) + "\n")
    print(f"wrote {PREP} ({len(sample_ids())} pages)")


def compare():
    shipments = {r["doc_id"]: r for r in tu.load_jsonl(SHIPMENTS)}
    agent = {r["doc_id"]: r for r in tu.load_jsonl(AGENT)}
    # the recon set is frozen in the prep file; the sheet may have been
    # rebuilt with newer rules and would drop pages
    ids = [r["doc_id"] for r in tu.load_jsonl(PREP)]
    missing = [d for d in ids if d not in agent]
    if missing:
        print(f"agent judgments missing for {len(missing)} pages: {missing[:5]}...")
        return 1

    agree = {"movement": 0, "destination": 0, "place": 0, "owner": 0}
    disagree = []
    with open(COMPARE, "w", encoding="utf-8") as out:
        for doc_id in ids:
            rules = rules_claims(shipments, doc_id)
            mine = agent[doc_id]["judgment"]
            row = {"doc_id": doc_id, "group": agent[doc_id]["group"],
                   "fields": {}, "evidence": agent[doc_id].get("evidence", {})}
            # movement
            m_ok = bool(mine.get("movement")) == rules["movement_mentioned"]
            agree["movement"] += m_ok
            row["fields"]["movement"] = {
                "rules": rules["movement_mentioned"], "agent": bool(mine.get("movement")),
                "agree": m_ok}
            # destination: compare the set of destinations
            d_agent = sorted({d for d in (mine.get("destinations") or []) if d})
            d_ok = d_agent == rules["destinations"]
            agree["destination"] += d_ok
            row["fields"]["destination"] = {
                "rules": rules["destinations"], "agent": d_agent, "agree": d_ok}
            # place mentioned
            p_ok = bool(mine.get("place_mentioned")) == rules["place_mentioned"]
            agree["place"] += p_ok
            row["fields"]["place"] = {
                "rules": rules["place_mentioned"], "agent": bool(mine.get("place_mentioned")),
                "agree": p_ok}
            # owner mentioned
            o_ok = bool(mine.get("owner_mentioned")) == rules["owner_mentioned"]
            agree["owner"] += o_ok
            row["fields"]["owner"] = {
                "rules": rules["owner_mentioned"], "agent": bool(mine.get("owner_mentioned")),
                "agree": o_ok}
            if not (m_ok and d_ok and p_ok and o_ok):
                disagree.append(row)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")

    n = len(ids)
    print(f"compared {n} pages")
    for k, v in agree.items():
        print(f"  {k:12s} agree {v}/{n}  ({v / n:.0%})")
    print(f"  pages with any disagreement: {len(disagree)} -> {COMPARE}")
    for row in disagree:
        f = row["fields"]
        parts = [f"{k}: rules={v['rules']} agent={v['agent']}"
                 for k, v in f.items() if not v["agree"]]
        print(f"  {row['doc_id']} ({row['group']}): " + "; ".join(parts))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prep", action="store_true")
    ap.add_argument("--compare", action="store_true")
    args = ap.parse_args()
    if args.prep:
        prep()
    elif args.compare:
        raise SystemExit(compare())
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
