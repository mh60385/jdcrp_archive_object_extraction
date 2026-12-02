#!/usr/bin/env python3
"""Verify: does the reranker's multitrack top-5 ever come from deeper than the
RRF (fusion-only) top-10? If not, dropping the reranker and showing top-10 RRF
loses no candidates — researchers scan the same set.

Uses cached granite expansions from mtrack_expansions.json (no chat calls).
"""
import json
from pathlib import Path

import faiss

import b323_rag
from b323_rag import embed_texts, keyword_search, rrf_merge, rerank, QUERY_PREFIX, RECALL_K
from b323_eval_hybrid import QUERIES

ROOT = Path(__file__).parent
cache = json.loads((ROOT / "mtrack_expansions.json").read_text(encoding="utf-8"))
index = faiss.read_index(str(b323_rag.INDEX_PATH))
meta = {m["id"]: m for m in (json.loads(l) for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines())}

violations, changed, n = 0, 0, 0
for q in QUERIES[:15]:
    exp = cache.get(f"granite-4.1-3b-instruct||{q}")
    if not exp:
        continue
    n += 1
    langs = list(exp)
    vecs = embed_texts([QUERY_PREFIX + exp[l]["query"] for l in langs])
    pool, track_lists = {}, []
    for li, lang in enumerate(langs):
        dists, ids = index.search(vecs[li:li + 1], RECALL_K)
        dense = [meta[i]["file"] for i in ids[0] if i in meta]
        kwq = exp[lang]["query"] + " " + " ".join(exp[lang]["keywords"])
        kw = [h["file"] for h in keyword_search(kwq, top_k=RECALL_K)]
        fused, _ = rrf_merge([dense, kw])
        track_lists.append(fused[:10])
    fused, _ = rrf_merge(track_lists)
    rrf_order = fused
    cands = [{"file": f, "text": next(m["text"] for m in meta.values() if m["file"] == f)} for f in rrf_order]
    ranked = rerank(q, cands) or []
    rer_top5 = [c["file"] for c in ranked[:5]]
    rrf_top10 = rrf_order[:10]
    outside = [f for f in rer_top5 if f not in rrf_top10]
    if outside:
        violations += 1
        print(f"VIOLATION {q[:45]}: rerank-top5 {outside} outside RRF top-10")
    if set(rer_top5) != set(rrf_top10[:3]) and False:
        pass
    same_head = set(rer_top5) == set(rrf_order[:5])
    if not same_head:
        changed += 1
    print(f"{q[:45]:45s} rerank-top5 in RRF-top10: {'OK' if not outside else 'NO'}  "
          f"head-order same: {same_head}")
print(f"\n{n} queries: rerank picks escaped RRF top-10 in {violations}/{n} queries")
print(f"rerank reordered the head vs RRF-only top-5 on {changed}/{n} queries")
