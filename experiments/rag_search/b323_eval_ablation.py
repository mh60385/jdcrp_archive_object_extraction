#!/usr/bin/env python3
"""Full component ablation over the 30-query bank: translation x keywords x
rerank (8 variants), all against the same cached granite expansions (no chat
calls at run time). For each variant: top-5 printout + keyword evidence rate.
Plus cross-lingual stability per variant on the xling question set.

Variants: tKkKrR (t=translation, k=keywords, r=rerank, 1/0).

    EMBED_MODEL=qwen3 INDEX_DIR=b323_index_qwen LLAMA_SERVER_URL=http://127.0.0.1:8085 \
    RERANK_SERVER_URL=http://127.0.0.1:8080 QUERY_PREFIX=... python3 b323_eval_ablation.py
"""
import json
import time
from pathlib import Path

import faiss
import numpy as np

import b323_rag
from b323_rag import embed_texts, keyword_search, rrf_merge, rerank
from b323_eval_hybrid import QUERIES
from b323_eval_mtrack import XLING

ROOT = Path(__file__).parent
VARIANTS = [(t, k, r) for t in (1, 0) for k in (1, 0) for r in (1, 0)]
OUT = ROOT / "ablation_results.json"


def build_pool(index, meta, expansion, keywords):
    """3 tracks (translation) or 1 track (raw query); dense + optional keyword lists."""
    langs = list(expansion.keys())
    texts = [b323_rag.QUERY_PREFIX + expansion[l]["query"] for l in langs]
    vecs = embed_texts(texts)
    track_lists, pool = [], {}
    for li, lang in enumerate(langs):
        dists, ids = index.search(vecs[li:li + 1], b323_rag.RECALL_K)
        dense = [meta[i]["file"] for i in ids[0] if i in meta]
        kw = []
        if keywords:
            kwq = expansion[lang]["query"] + " " + " ".join(expansion[lang]["keywords"])
            kw = [h["file"] for h in keyword_search(kwq, top_k=b323_rag.RECALL_K)]
        fused, _ = rrf_merge([dense, kw] if keywords else [dense])
        track_lists.append(fused[:10])
    fused, scores = rrf_merge(track_lists)
    return fused, scores


def run_variant(name, t, k, r, query, expansion, index, meta, by_file):
    exp = expansion if t else {
        "en": {"query": query, "keywords": expansion.get("en", {}).get("keywords", [])}}
    fused, scores = build_pool(index, meta, exp, k)
    pool_k = 20 if r else 5
    if r:
        cands = [{"file": f, "text": by_file[f]} for f in fused[:20]]
        ranked = rerank(query, cands) or [{"file": f} for f in fused[:5]]
        top5 = [c["file"] for c in ranked[:5]]
    else:
        top5 = [f for f in sorted(fused, key=lambda f: -scores.get(f, 0))[:5]]
    # keyword evidence rate (meaningful only when keywords generated)
    all_kw = [kw for e in exp.values() for kw in e["keywords"]] if k else []
    ev = sum(1 for f in top5 if all_kw and b323_rag.matched_terms(all_kw, by_file[f])) if all_kw else None
    return top5, ev


def mean_overlap(result_sets):
    """Mean pairwise Jaccard over language-variant result lists."""
    import itertools
    ovs = []
    for rl in result_sets:
        lists = [v for v in rl.values() if v]
        for a, b in itertools.combinations(range(len(lists)), 2):
            A, B = set(lists[a]), set(lists[b])
            ovs.append(len(A & B) / max(len(A | B), 1))
    return round(sum(ovs) / max(len(ovs), 1), 2)


def main():
    cache = json.loads((ROOT / "mtrack_expansions.json").read_text(encoding="utf-8"))
    index = faiss.read_index(str(b323_rag.INDEX_PATH))
    meta = {m["id"]: m for m in (json.loads(l) for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines())}
    by_file = {}
    for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines():
        m = json.loads(l)
        by_file[m["file"]] = m["text"]

    results = {}
    t0 = time.time()
    # ---- 30-query bank per variant
    for (t, k, r) in VARIANTS:
        name = f"t{t}k{k}r{r}"
        evs, rows = [], []
        for q in QUERIES:
            exp = cache.get(f"granite-4.1-3b-instruct||{q}")
            if not exp:
                print("MISSING expansion:", q[:40], flush=True)
                continue
            top5, ev = run_variant(name, t, k, r, q, exp, index, meta, by_file)
            if ev is not None:
                evs.append(ev)
            rows.append({"query": q, "top5": top5})
            print(f"[{name}] {q[:52]}\n    {' | '.join(f.replace('.json','') for f in top5)}"
                  + (f"  ev={ev}/5" if ev is not None else ""), flush=True)
        results[name] = {"bank": rows,
                         "evidence": f"{sum(evs)}/{len(evs)*5}" if evs else "n/a",
                         "mean_evidence": round(sum(evs) / max(len(evs), 1), 2) if evs else None}
        print(f"### {name} evidence: {results[name]['evidence']}", flush=True)
    # ---- xling stability per variant
    print("\n### cross-lingual stability per variant", flush=True)
    for (t, k, r) in VARIANTS:
        name = f"t{t}k{k}r{r}"
        sets = []
        for qid, variants in XLING.items():
            per_q = {}
            for lang, q in variants.items():
                exp = cache.get(f"granite-4.1-3b-instruct||{q}")
                if not exp:
                    continue
                top5, _ = run_variant(name, t, k, r, q, exp, index, meta, by_file)
                per_q[lang] = top5
            if len(per_q) > 1:
                sets.append(per_q)
        st = mean_overlap(sets)
        results[name]["xling_stability"] = st
        print(f"  {name}: mean top-5 Jaccard across language inputs = {st}", flush=True)
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n===== summary ({time.time()-t0:.0f}s total)")
    print(f"{'variant':10s} {'bank evidence':14s} {'xling stability':16s}")
    for (t, k, r) in VARIANTS:
        name = f"t{t}k{k}r{r}"
        print(f"{name:10s} {str(results[name]['evidence']):14s} {str(results[name].get('xling_stability','-')):16s}")
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
