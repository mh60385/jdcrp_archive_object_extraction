#!/usr/bin/env python3
"""LLM keyword-gen -> LIKE/FTS candidates + qwen3 dense -> rerank. 30-query bank."""
import json
import re
import sys
from pathlib import Path

import faiss
import numpy as np

sys.path.insert(0, ".")
import b323_rag
from b323_rag import chat, embed_texts, rerank, keyword_search, gazetteer_terms, tokenize, normalize_text, RECALL_K
from b323_kwdb import like_search
from b323_eval_hybrid import QUERIES

ROOT = Path(__file__).parent
KW_MODEL = "granite-4.1-3b-instruct"
PREFIX = "Instruct: Given a question, retrieve archive documents that answer it\nQuery: "

KW_PROMPT = """You are a search assistant for a WWII art-restitution archive (Bundesarchiv B 323).
Documents are noisy OCR in German, French and English, full of names, file numbers
(like 457-09-22), catalog numbers (like Mü. 32323) and dealers.

Given the question, output a JSON array of search terms ONLY: exact names, places,
file/catalog numbers, and content words in ALL THREE languages (German, French,
English). Prefer short stems over full words (e.g. "restitu", "gemald", "judisch",
"besitz", "samml", "collect", "tableau"). No explanation, just the JSON array.

Question: {q}"""


def llm_keywords(q):
    try:
        out = chat(KW_PROMPT.format(q=q), max_tokens=400, model=KW_MODEL)
        m = re.search(r"\[.*\]", out, re.S)
        if m:
            kws = json.loads(m.group(0))
            if isinstance(kws, list) and kws:
                return [normalize_text(str(k)) for k in kws]
    except Exception:
        pass
    return []


def main():
    b323_rag.EMBED_MODEL = "qwen3"
    b323_rag.EMBED_DIM = None
    b323_rag.LLAMA_SERVER_URL = "http://127.0.0.1:8085"
    b323_rag.RERANK_SERVER_URL = "http://localhost:8080"
    b323_rag.CHAT_SERVER_URL = "http://localhost:8080"
    b323_rag.INDEX_DIR = ROOT / "b323_index_qwen"
    b323_rag.INDEX_PATH = b323_rag.INDEX_DIR / "library.faiss"
    b323_rag.META_PATH = b323_rag.INDEX_DIR / "chunks.jsonl"
    index = faiss.read_index(str(b323_rag.INDEX_PATH))
    meta = {m["id"]: m for m in (json.loads(l) for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines())}
    vecs = embed_texts([PREFIX + q for q in QUERIES])
    faiss.normalize_L2(vecs)
    for qi, q in enumerate(QUERIES):
        kws = llm_keywords(q)
        raw = [normalize_text(t) for t in tokenize(normalize_text(q))]
        terms = list(dict.fromkeys(kws + gazetteer_terms(raw) + raw))
        cand = {}
        dists, ids = index.search(vecs[qi:qi + 1], RECALL_K)
        for d, i in zip(dists[0], ids[0]):
            if i in meta:
                cand[meta[i]["file"]] = {"file": meta[i]["file"], "text": meta[i]["text"]}
        for h in like_search(terms, top_k=RECALL_K) + keyword_search(q, top_k=RECALL_K):
            if h["file"] not in cand:
                cand[h["file"]] = {"file": h["file"], "text": h["text"]}
        ranked = rerank(q, list(cand.values())) or list(cand.values())
        top = [h["file"].replace(".json", "") for h in ranked[:5]]
        print(f"Q{qi + 1}: {q}", flush=True)
        print(f"  kws: {kws[:10]}", flush=True)
        print("  rr: " + " | ".join(top), flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
