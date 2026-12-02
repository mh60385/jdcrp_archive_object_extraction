#!/usr/bin/env python3
"""RRF (reciprocal rank fusion) instead of cross-encoder rerank.

Per query: dense top-20 + stemmed-BM25/gazetteer top-20 -> RRF merge -> top 5.
Compares against the reranked scores from earlier runs (qwen3 96, eg2 95).
"""
import json
import os
import sys
from pathlib import Path

import faiss
import numpy as np

sys.path.insert(0, ".")
os.environ.setdefault("EMBED_MODEL", "qwen3")

import b323_rag
from b323_rag import embed_texts, keyword_search, RECALL_K
from b323_eval_hybrid import QUERIES

ROOT = Path(__file__).parent
MODELS = {
    "qwen3": ("b323_index_qwen", "Instruct: Given a question, retrieve archive documents that answer it\nQuery: ", "http://127.0.0.1:8085"),
    "embeddinggemma-2": ("b323_index_eg2", "task: question answering | query: ", "http://127.0.0.1:8085"),
}


def rrf(dense_files, kw_files, k=60):
    scores = {}
    for rank, f in enumerate(dense_files, 1):
        scores[f] = scores.get(f, 0) + 1 / (k + rank)
    for rank, f in enumerate(kw_files, 1):
        scores[f] = scores.get(f, 0) + 1 / (k + rank)
    return [f for f, _ in sorted(scores.items(), key=lambda x: -x[1])]


def main():
    for model, (index_dir, prefix, url) in MODELS.items():
        b323_rag.EMBED_MODEL = model
        b323_rag.EMBED_DIM = None
        b323_rag.LLAMA_SERVER_URL = url
        b323_rag.INDEX_DIR = ROOT / index_dir
        b323_rag.INDEX_PATH = b323_rag.INDEX_DIR / "library.faiss"
        b323_rag.META_PATH = b323_rag.INDEX_DIR / "chunks.jsonl"
        index = faiss.read_index(str(b323_rag.INDEX_PATH))
        meta = {m["id"]: m for m in (json.loads(l) for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines())}
        vecs = embed_texts([prefix + q for q in QUERIES])
        faiss.normalize_L2(vecs)
        for qi, q in enumerate(QUERIES):
            dists, ids = index.search(vecs[qi:qi + 1], RECALL_K)
            dense = [meta[i]["file"] for i in ids[0] if i in meta]
            kw = [h["file"] for h in keyword_search(q, top_k=RECALL_K)]
            top = rrf(dense, kw)[:5]
            print(f"[{model}] Q{qi + 1}: {q}", flush=True)
            print("  rrf: " + " | ".join(f.replace(".json", "") for f in top), flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
