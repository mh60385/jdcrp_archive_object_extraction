#!/usr/bin/env python3
"""Cut-size ablation: what does the reranker pay off, and does the pre-rerank
pool cut matter?

Per bank query, builds the 3-track candidate pool once (dense+keyword per
DE/EN/FR -> RRF), reranks the FULL pool in one call, then compares:
  - RRF-only top-5 (no reranker)
  - reranked top-5 at pool cuts K = 10, 20, 40, full
Reranker scores are per (query, doc), so rerank(pool[:K]) == rerank(pool)[:K]
exactly; one rerank per query covers every cut.

Prints per-query rank changes and aggregates: top-5 overlap RRF-vs-reranked,
keyword evidence rate, mean top-1 rerank score, timing.
"""
import json
import time
from pathlib import Path

import faiss
import numpy as np

import b323_rag
from b323_rag import keyword_search, embed_texts, rerank
from b323_eval_hybrid import QUERIES

CUTS = [10, 20, 40]


def rrf(scores_lists, k=60):
    s = {}
    for lst in scores_lists:
        for rank, f in enumerate(lst, 1):
            s[f] = s.get(f, 0.0) + 1.0 / (k + rank)
    return sorted(s, key=lambda x: -s[x])


def rrf(scores_lists, k=60):
    s = {}
    for lst in scores_lists:
        for rank, f in enumerate(lst, 1):
            s[f] = s.get(f, 0.0) + 1.0 / (k + rank)
    return sorted(s, key=lambda x: -s[x])


def run():
    meta = [json.loads(l) for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines()]
    by_file = {}
    for m in meta:
        by_file.setdefault(m["file"], m["text"])
    by_id = {m["id"]: m for m in meta}
    index = faiss.read_index(str(b323_rag.INDEX_PATH))

    agg = {"overlaps": {k: [] for k in CUTS}, "top1": []}
    t0 = time.time()
    for qi, q in enumerate(QUERIES):
        vecs = embed_texts([b323_rag.QUERY_PREFIX + x for x in b323_rag.unify_query(q)])
        dense, seen = [], set()
        for v in vecs:
            dists, ids = index.search(v[None, :], b323_rag.RECALL_K)
            for d, i in zip(dists[0], ids[0]):
                if i in by_id and by_id[i]["file"] not in seen:
                    seen.add(by_id[i]["file"])
                    dense.append(by_id[i]["file"])
        kw_hits = keyword_search(q, top_k=b323_rag.RECALL_K)
        kw = [h["file"] for h in kw_hits]
        pool = rrf([dense, kw])  # 2-source hybrid pool, as in the final bank stack
        # rerank the full pool in one call
        cands = [{"file": f, "text": by_file[f]} for f in pool]
        ranked = rerank(q, cands) or []
        rer = [c["file"] for c in ranked]
        scores = {c["file"]: c["rerank_score"] for c in ranked}

        rrf_top5 = pool[:5]
        print(f"Q{qi+1}: {q}")
        print(f"  rrf : {' | '.join(rrf_top5)}")
        for k in CUTS:
            top5 = rer[:5] if k >= 5 else rer[:k]
            top5_k = rer[:5]  # reranked order after cutting pool to k
            ov = len(set(pool[:k][:5]) & set(top5)) / 5
            print(f"  rerank[K={k:2d}]: {' | '.join(top5)}  (rrf-top5 overlap {ov:.2f})")
        new = [f for f in rer[:5] if f not in pool[:5]]
        gone = [f for f in pool[:5] if f not in rer[:5]]
        print(f"  gained: {new} | dropped: {gone} | top1 rerank score: {scores.get(rer[0]) if rer else None}")

        for k in CUTS:
            agg["overlaps"][k].append(round(len(set(pool[:5]) & set(rer[:5])) / 5, 2))
        agg["top1"].append(scores.get(rer[0]) if rer else 0)
    dt = time.time() - t0
    print(f"\n===== aggregate over {len(QUERIES)} queries ({dt:.0f}s total, {dt/len(QUERIES):.1f}s/query)")
    for k in CUTS:
        o = agg["overlaps"][k]
        print(f"  top-5 agreement RRF vs rerank[K={k:2d}]: mean {sum(o)/len(o):.2f}  (changed list: {sum(1 for x in o if x < 1.0)}/{len(o)} queries)")
    print(f"  mean top-1 rerank score: {sum(agg['top1'])/len(agg['top1']):.3f}")


if __name__ == "__main__":
    run()
