"""Score the pipeline against a labelled reference ("the benchmark we know").

  python3 -m harness benchmark --archive b323 --run 2026-12-02 \
      --reference experiments/model_passes/derived_2026-12-01/recon_agent_2026-12-01.jsonl

Prints, for the reference pages only:
  regex only            vs    regex + gated llm answers (if the sidecar exists)

Metrics (destinations):
  - named   : page-level yes/no agreement ("a destination is named")
  - country : set agreement at country level (place table canonicalises)
  - P / R / F1 : string level, a stated destination counts as correct only if
    it fuzzy-matches (>=0.85) a reference destination
"""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from harness.config import Config          # noqa: E402
from harness.textutil import load_jsonl, norm, partial_ratio  # noqa: E402


def match(a, b):
    a, b = norm(a).lower(), norm(b).lower()
    return partial_ratio(a, b) >= 0.85 or partial_ratio(b, a) >= 0.85


def page_dests(c, llm=None):
    ds = {d["value"] for e in c["events"] if e["destination_found"]
          for d in e["destinations"]}
    if llm and llm.get("accepted_destinations"):
        for d in llm["accepted_destinations"]:
            ds.add(d["value"])
    return ds


def score(claims, llm_by_doc, ref, cfg, use_llm):
    n = named = country = tp = fp = fn = 0
    for doc_id, r in ref.items():
        c = claims.get(doc_id)
        if not c:
            continue
        n += 1
        mine = page_dests(c, llm_by_doc.get(doc_id) if use_llm else None)
        want = {norm(d) for d in (r["judgment"].get("destinations") or []) if d}
        named += bool(mine) == bool(want)
        country += cfg.countries(mine) == cfg.countries(want)
        for m in mine:
            if any(match(m, w) for w in want):
                tp += 1
            else:
                fp += 1
        for w in want:
            if not any(match(m, w) for m in mine):
                fn += 1
    p = tp / (tp + fp) if tp + fp else 0.0
    r_ = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r_ / (p + r_) if p + r_ else 0.0
    return {"n": n, "named": named, "country": country, "P": p, "R": r_, "F1": f1,
            "tp": tp, "fp": fp, "fn": fn}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--reference", required=True,
                    help="jsonl with {doc_id, judgment:{destinations:[...]}}")
    ap.add_argument("--llm", default=None, help="llm sidecar jsonl (default: the run's sidecar)")
    args = ap.parse_args(argv)

    cfg = Config(ROOT, args.archive)
    derived = os.path.join(ROOT, "derived")
    claims = {c["doc_id"]: c for c in load_jsonl(
        os.path.join(derived, f"claims_{args.archive}_{args.run}.jsonl"))}
    llm_path = args.llm or os.path.join(derived, f"claims_{args.archive}_{args.run}_llm.jsonl")
    llm = {r["doc_id"]: r for r in load_jsonl(llm_path)}
    ref = {r["doc_id"]: r for r in load_jsonl(args.reference)}

    print(f"benchmark: {len(ref)} reference pages; llm sidecar: "
          f"{len(llm)} pages ({sum(1 for r in llm.values() if r.get('accepted_destinations'))} "
          f"with accepted destinations)")
    for label, use_llm in (("regex only", False), ("regex + gated llm", True)):
        s = score(claims, llm, ref, cfg, use_llm)
        print(f"\n{label}:")
        print(f"  destination named : {s['named']}/{s['n']} ({s['named']/s['n']:.0%})")
        print(f"  right country     : {s['country']}/{s['n']} ({s['country']/s['n']:.0%})")
        print(f"  string P/R/F1     : {s['P']:.2f} / {s['R']:.2f} / {s['F1']:.2f} "
              f"(tp {s['tp']}, wrong {s['fp']}, missed {s['fn']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
