#!/usr/bin/env python3
"""Candidate simplification test: gemma4 translation, NO keyword channel,
per-language rerank (t1k0r1 @ gemma4). Simulates keyword-free multitrack by
emptying keyword_search; reuses cached gemma4 expansions (no chat calls).

Prints 30-query bank top-5s + mean top-1 rerank score + xling stability, and
compares against the granite runs (t1k1r1 evidence 139/145, stability 0.42;
t1k0r0 stability 0.61).
"""
import json
import time
from pathlib import Path

import b323_rag
from b323_eval_hybrid import QUERIES
from b323_eval_mtrack import XLING

ROOT = Path(__file__).parent
cache = json.loads((ROOT / "mtrack_expansions.json").read_text(encoding="utf-8"))

# simulate k=0: keyword channel returns nothing
b323_rag.keyword_search = lambda *a, **k: []

MODEL = "gemma4-e2b-instruct"

# phase 1: rebuild missing gemma4 expansions while the chat model stays hot
from b323_rag import expand_multilingual
missing = [q for q in QUERIES + [x for d in XLING.values() for x in d.values()]
           if f"{MODEL}||{q}" not in cache]
if missing:
    print(f"expanding {len(missing)} missing {MODEL} queries first (no rerank in between)...", flush=True)
    for mi, q in enumerate(missing):
        t0 = time.time()
        cache[f"{MODEL}||{q}"] = expand_multilingual(q, model=MODEL)
        (ROOT / "mtrack_expansions.json").write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  expanded {mi+1}/{len(missing)} ({time.time()-t0:.1f}s): {q[:45]}", flush=True)

t_first = time.time()
hits = b323_rag.search_multitrack(QUERIES[0], top_k=5, gen_model=MODEL,
                                  expansion=cache[f"{MODEL}||{QUERIES[0]}"])
print(f"(first search incl. model loads: {time.time()-t_first:.1f}s)", flush=True)

scores, n, ev_skip = [], 0, 0
t0 = time.time()
for qi, q in enumerate(QUERIES):
    exp = cache.get(f"{MODEL}||{q}")
    if not exp:
        ev_skip += 1
        continue
    n += 1
    t1 = time.time()
    hits = b323_rag.search_multitrack(q, top_k=5, gen_model=MODEL, expansion=exp)
    dt = time.time() - t1
    best = [h for h in hits if h.get("rerank_score") is not None]
    top1 = hits[0].get("rerank_score") if hits else None
    if top1 is not None:
        scores.append(top1)
    print(f"Q{qi+1} ({dt:.1f}s): {q[:50]}")
    print("    " + " | ".join(h["file"].replace(".json", "") for h in hits), flush=True)
print(f"\nbank: {n} queries, mean top-1 rerank score {sum(scores)/max(len(scores),1):.3f}, {time.time()-t0:.0f}s total", flush=True)

# xling stability
def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / max(len(a | b), 1)

import itertools
ovs = []
for qid, variants in XLING.items():
    per = {}
    for lang, q in variants.items():
        exp = cache.get(f"{MODEL}||{q}")
        if exp:
            hits = b323_rag.search_multitrack(q, top_k=5, gen_model=MODEL, expansion=exp)
            per[lang] = [h["file"] for h in hits]
    if len(per) > 1:
        ovs += [jaccard(per[l1], per[l2]) for l1, l2 in itertools.combinations(per, 2)]
        for (l1, l2) in itertools.combinations(per, 2):
            print(f"  {qid} {l1}/{l2}: {round(jaccard(per[l1], per[l2]), 2)}")
print(f"\nxling stability (gemma4, no keywords): {round(sum(ovs)/max(len(ovs),1), 2)}", flush=True)
print("DONE", flush=True)
