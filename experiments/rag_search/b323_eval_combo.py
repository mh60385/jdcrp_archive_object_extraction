#!/usr/bin/env python3
"""Combo eval: (a) LLM-keywords+FTS union dense+rerank, (b) redrafted-query dense+rerank."""
import json
import os
import re
import sys
from pathlib import Path

import faiss
import numpy as np

sys.path.insert(0, ".")
os.environ.setdefault("EMBED_MODEL", "embeddinggemma-300m-v1")
os.environ.setdefault("INDEX_DIR", "b323_index_eg")

import b323_rag
from b323_rag import chat, embed_texts, rerank, gazetteer_terms, tokenize, normalize_text, RECALL_K
from b323_fts import fts_search
from b323_eval_hybrid import QUERIES

ROOT = Path(__file__).parent
KW_MODEL = "granite-4.1-3b-instruct"
REDRAFT_PROMPT = """Rewrite this research question about a WWII art-restitution archive as 3
short alternative search queries: one in German, one in French, one in English keyword style.
Output a JSON array of 3 strings only, no explanation.

Question: {q}"""


def llm_keywords(q):
    out = chat(
        "Output a JSON array of search keywords (names, places, file/catalog numbers, content words in German, French, English) for this question about a WWII art-restitution archive. Only the JSON array.\n\nQuestion: " + q,
        max_tokens=300, model=KW_MODEL,
    )
    m = re.search(r"\[.*\]", out, re.S)
    if m:
        try:
            kws = json.loads(m.group(0))
            if isinstance(kws, list) and kws:
                return [str(k) for k in kws]
        except Exception:
            pass
    return tokenize(normalize_text(q))


def redraft(q):
    out = chat(REDRAFT_PROMPT.format(q=q), max_tokens=300, model=KW_MODEL)
    m = re.search(r"\[.*\]", out, re.S)
    if m:
        try:
            qs = json.loads(m.group(0))
            if isinstance(qs, list) and qs:
                return [str(x) for x in qs]
        except Exception:
            pass
    return [q]


def main():
    b323_rag.INDEX_DIR = ROOT / "b323_index_eg"
    b323_rag.INDEX_PATH = b323_rag.INDEX_DIR / "library.faiss"
    b323_rag.META_PATH = b323_rag.INDEX_DIR / "chunks.jsonl"
    index = faiss.read_index(str(b323_rag.INDEX_PATH))
    meta = {m["id"]: m for m in (json.loads(l) for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines())}
    prefix = b323_rag.QUERY_PREFIX

    for qi, q in enumerate(QUERIES):
        # (a) combo: FTS(LLM keywords) union dense, then rerank
        kws = llm_keywords(q)
        terms = list(dict.fromkeys(gazetteer_terms(kws + tokenize(normalize_text(q)))))
        fts_hits = fts_search(terms, top_k=RECALL_K)
        qv = embed_texts([prefix + q])
        dists, ids = index.search(qv, RECALL_K)
        dense = [
            {"file": meta[i]["file"], "text": meta[i]["text"], "dense_score": round(float(d), 4)}
            for d, i in zip(dists[0], ids[0]) if i in meta
        ]
        merged, by_file = [], {}
        for c in dense + [{"file": h["file"], "text": h["text"], "bm25_score": h["fts_score"]} for h in fts_hits]:
            if c["file"] not in by_file:
                by_file[c["file"]] = c
                merged.append(c)
        combo = rerank(q, merged) or merged

        # (b) redraft: 3 alternative phrasings, dense search each, union, rerank
        alts = redraft(q)
        avecs = embed_texts([prefix + a for a in alts])
        cand2, by_file2 = [], {}
        for av in avecs:
            d2, i2 = index.search(av[None, :], RECALL_K)
            for d, i in zip(d2[0], i2[0]):
                if i in meta and meta[i]["file"] not in by_file2:
                    by_file2[meta[i]["file"]] = {"file": meta[i]["file"], "text": meta[i]["text"], "dense_score": round(float(d), 4)}
        red = rerank(q, list(by_file2.values())) or list(by_file2.values())

        fmt = lambda hits: " | ".join(h["file"].replace(".json", "") for h in hits[:5])
        print(f"Q{qi + 1}: {q}", flush=True)
        print(f"  combo: {fmt(combo)}", flush=True)
        print(f"  redraft ({len(alts)} alts): {fmt(red)}", flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
