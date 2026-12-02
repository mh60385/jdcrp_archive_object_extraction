#!/usr/bin/env python3
"""Agentic semantic retrieval loop over the B 323 chunks — no reranker.

English question -> LLM seeds multilingual query facets (DE/EN/FR) -> each
round embeds all facets in ONE batched call, takes faiss top-k per facet,
unions by file, shows hits to the agent, which refines facets or emits STOP
with the answer files. The agent itself does the reranking by reading hits.

Usage: python3 b323_sem_loop.py "Which paintings were restituted to France in 1947?"
Env: AGENT_MODEL (default gemma4-e2b-instruct), MAX_ROUNDS (default 3),
     TOP_SHOWN (default 6), EMBED_MODEL (default embeddinggemma-2),
     INDEX_DIR (default b323_index_eg2), LLAMA_SERVER_URL (default :8080),
     CHAT_SERVER_URL (default :8080, can differ from the embedder)
"""
import json
import os
import re
import sys
import time

import faiss

import b323_common as bc
from b323_common import extract_json

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX_DIR = os.path.join(HERE, os.environ.get("INDEX_DIR", "b323_index_eg2"))
LLAMA_SERVER_URL = os.environ.get("LLAMA_SERVER_URL", "http://localhost:8080")
CHAT_SERVER_URL = os.environ.get("CHAT_SERVER_URL", "http://localhost:8080")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "embeddinggemma-2")
QUERY_PREFIX = os.environ.get(
    "QUERY_PREFIX",
    "task: question answering | query: " if "embeddinggemma" in EMBED_MODEL else "",
)
AGENT_MODEL = os.environ.get("AGENT_MODEL", "gemma4-e2b-instruct")
MAX_ROUNDS = int(os.environ.get("MAX_ROUNDS", "3"))
TOP_SHOWN = int(os.environ.get("TOP_SHOWN", "6"))
FACET_K = int(os.environ.get("FACET_K", "8"))  # faiss hits per facet


def chat(prompt, max_tokens=300, model=None):
    """Router chat with 3x retry; module globals read at call time so evals
    can mutate CHAT_SERVER_URL/AGENT_MODEL."""
    return bc.chat(CHAT_SERVER_URL, prompt, max_tokens=max_tokens,
                   model=model or AGENT_MODEL)


def embed_texts(texts):
    """One batched embedding call for all facets, L2-normalized."""
    return bc.embed_texts(LLAMA_SERVER_URL, texts, model=EMBED_MODEL)


def load_index():
    index = faiss.read_index(os.path.join(INDEX_DIR, "library.faiss"))
    meta = {}
    with open(os.path.join(INDEX_DIR, "chunks.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            m = json.loads(line)
            meta[m["id"]] = m
    return index, meta


SEED_PROMPT = """You prepare semantic search for a trilingual (German/English/French) WWII
art-restitution archive. From the researcher's question, output ONLY a JSON object:
{{"facets": ["<short search query>", ...]}}
Rules: 3-5 facets, each a SHORT natural-language query (not keywords), mixing German,
English, French as fits the question. Rephrase the question's angle differently per
facet (e.g. the claim process, the objects, the people, the legal basis). No explanation.

Question: {q}"""

AGENT_PROMPT = """You are the search agent in a self-refining semantic retrieval loop over a
WWII art-restitution archive (German/English/French OCR text). The researcher's question:

{q}

Current facet queries:
{facets}

Round {round_no} retrieval hits (top {top}, "file | dense score | snippet"):
{hits}

Decide: do these hits answer the question? Output ONLY a JSON object, no markdown:
- If NOT yet: {{"action": "refine", "facets": ["<new or adjusted facet query>", ...]}}
  Rephrase toward what the hits lack; use the archive's own vocabulary you spotted.
- If YES (or nothing new can help): {{"action": "stop", "files": ["<file>", ...]}}
  List the files that actually answer the question — copy them EXACTLY from the hit
  list above; never invent file names.
No explanation."""


def seed_facets(question):
    out = chat(SEED_PROMPT.format(q=question), max_tokens=250)
    d = extract_json(out)
    facets = [str(f).strip() for f in (d.get("facets") or []) if str(f).strip()] if d else []
    if not facets:
        facets = [question]
    print(f"[seed facets] {facets}")
    return facets


def search_facets(index, meta, facets):
    q = embed_texts([QUERY_PREFIX + f for f in facets])
    best = {}  # file -> (score, chunk_id, text)
    for qi in range(q.shape[0]):
        dists, ids = index.search(q[qi:qi + 1], FACET_K)
        for d, i in zip(dists[0], ids[0]):
            if i in meta:
                f = meta[i]["file"]
                if f not in best or d > best[f][0]:
                    best[f] = (float(d), meta[i]["id"], meta[i]["text"])
    return best


def format_hits(best, top):
    out = []
    for f, (score, cid, text) in sorted(best.items(), key=lambda x: -x[1][0])[:top]:
        snip = re.sub(r"\s+", " ", text)[:240]
        out.append(f"{f} | {score:.3f} | {snip}")
    return "\n".join(out) if out else "(no hits)"


def run(question, index=None, meta=None):
    if index is None:
        index, meta = load_index()
        print(f"[load] index {INDEX_DIR}: {index.ntotal} vectors")
    facets = seed_facets(question)
    seen_files = {}
    for round_no in range(1, MAX_ROUNDS + 1):
        t0 = time.time()
        best = search_facets(index, meta, facets)
        print(f"\n=== round {round_no} ({time.time()-t0:.1f}s embed+search) facets={facets}")
        print(f"    hits: {len(best)} files, top {min(TOP_SHOWN, len(best))} shown to agent")
        for f, (score, cid, text) in sorted(best.items(), key=lambda x: -x[1][0])[:TOP_SHOWN]:
            print(f"    {f} | {score:.3f}")
            seen_files[f] = max(seen_files.get(f, 0.0), score)
        t0 = time.time()
        out = chat(AGENT_PROMPT.format(
            q=question, facets=json.dumps(facets), round_no=round_no,
            top=TOP_SHOWN, hits=format_hits(best, TOP_SHOWN)), max_tokens=200)
        print(f"    [agent {time.time()-t0:.1f}s] raw: {out[:300]}")
        d = extract_json(out)
        if not d:
            print("    [agent output unparseable -> stop]")
            break
        if d.get("action") == "stop":
            files = [str(f) for f in (d.get("files") or []) if str(f) in seen_files]
            print(f"    [STOP] files: {files or d.get('files')}")
            break
        new_facets = [str(f).strip() for f in (d.get("facets") or []) if str(f).strip()]
        if not new_facets or sorted(set(new_facets)) == sorted(set(facets)):
            print("    [agent converged (facet set unchanged) -> stop]")
            break
        facets = new_facets
    else:
        print(f"\n[cap reached after {MAX_ROUNDS} rounds]")
    print("\n=== final ranked files (max dense score across rounds) ===")
    ranked = sorted(seen_files.items(), key=lambda x: -x[1])
    for f, s in ranked[:15]:
        print(f"  {s:.3f}  {f}")
    return ranked


if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "Which paintings were restituted to France in 1947?"
    print(f"[query] {q}\n[agent] {AGENT_MODEL} [embed] {EMBED_MODEL} max rounds {MAX_ROUNDS}")
    run(q)
