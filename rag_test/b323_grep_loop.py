#!/usr/bin/env python3
"""Agentic self-refining grep loop over the B 323 chunks.

English query -> one LLM call seeds multilingual regex terms (DE/EN/FR) ->
grep rounds where the model sees the hits and either refines the patterns or
emits STOP. No embeddings, no reranker: grep retrieves, the small model ranks
(via what it keeps/expands) and self-stops.

Usage: python3 b323_grep_loop.py "Which paintings were restituted to France in 1947?"
Env: AGENT_MODEL (default qwen3.5-2b-instruct), MAX_ROUNDS (default 4),
     CHAT_SERVER_URL (default http://localhost:8080)
"""
import json
import os
import re
import sys
import time

import b323_common as bc
from b323_common import extract_json, normalize_text

HERE = os.path.dirname(os.path.abspath(__file__))
CHUNKS_PATH = os.path.join(HERE, "chunks.jsonl")
CHAT_SERVER_URL = os.environ.get("CHAT_SERVER_URL", "http://localhost:8080")
AGENT_MODEL = os.environ.get("AGENT_MODEL", "qwen3.5-2b-instruct")
MAX_ROUNDS = int(os.environ.get("MAX_ROUNDS", "4"))
TOP_SHOWN = int(os.environ.get("TOP_SHOWN", "4"))  # hits shown to the model per round


def chat(prompt, max_tokens=300, model=None):
    """Router chat with 3x retry (b323_common.chat); reads module globals
    CHAT_SERVER_URL/AGENT_MODEL at call time so evals can mutate them."""
    return bc.chat(CHAT_SERVER_URL, prompt, max_tokens=max_tokens,
                   model=model or AGENT_MODEL)


def load_chunks():
    chunks = []
    with open(CHUNKS_PATH, encoding="utf-8") as f:
        for line in f:
            m = json.loads(line)
            norm = normalize_text(m["text"])
            chunks.append({
                "chunk_id": m["chunk_id"],
                "file": m.get("aktenzeichen") or m.get("source_file"),
                "norm": norm,
                "squash": re.sub(r"\s+", "", norm),  # survives OCR line-break splits
                "lines": [normalize_text(l) for l in m["text"].splitlines()],
                "raw_lines": m["text"].splitlines(),
            })
    return chunks


SEED_PROMPT = """You prepare keyword search for a trilingual (German/English/French) WWII
art-restitution archive of OCR'd records. From the researcher's question, output ONLY
a JSON object, no markdown:
{{"de": ["<german term>", ...], "en": [...], "fr": [...]}}
Rules: 4-8 terms per language, SINGLE WORDS or at most 2-word fragments (no long
phrases — grep matches literally). Use the archive's own vocabulary (e.g. Gemälde,
restituiert, Rückgabe, painting, restituted, tableau, restitué). Only use terms from
the question — do NOT invent identifiers or archive numbers that are not in it. If the
question contains a literal identifier, keep it exactly as typed.
Terms may be regex fragments. No explanation.

Question: {q}"""

AGENT_PROMPT = """You are the search agent in a self-refining grep loop over a WWII
art-restitution archive (German/English/French OCR text). The researcher's question:

{q}

Current regex patterns (matched case-insensitively on accent-stripped text):
{patterns}

Round {round_no} grep hits (top {top}, "file | matched lines"):
{hits}

Decide: do these hits answer the question? Output ONLY a JSON object, no markdown:
- If NOT yet: {{"action": "refine", "patterns": ["<new or adjusted regex>", ...]}}
  Add terms you spotted in the hits (archive IDs, names, years), drop patterns that
  matched nothing useful, and keep the languages relevant to the question.
- If YES (or nothing new can help): {{"action": "stop", "files": ["<aktenzeichen>", ...]}}
  List the files that actually answer the question — copy them EXACTLY from the hit
  list above; never invent file names.
- If the hit list has fewer than 3 entries, you MUST refine (unless a literal
  identifier like Mü. 32323 already matched): split multi-word patterns into single
  words, add archive synonyms per language, add related names/years seen in the hits.
No explanation."""


def grep(chunks, patterns):
    """Return ranked hits: {chunk: {"patterns": set, "lines": [(raw_line)]}}.
    A pattern matches a chunk if it hits the normalized text or the squashed
    text (pattern whitespace removed) to tolerate OCR line breaks."""
    compiled = []
    for p in patterns:
        try:
            compiled.append((p, re.compile(p, re.I), re.compile(re.sub(r"\s+", "", p), re.I)))
        except re.error:
            continue
    hits = {}
    for c in chunks:
        matched = set()
        snippets = []
        for p, rx, rx_sq in compiled:
            if rx.search(c["norm"]) or rx_sq.search(c["squash"]):
                matched.add(p)
        if not matched:
            continue
        for raw, norm in zip(c["raw_lines"], c["lines"]):
            for p, rx, rx_sq in compiled:
                if rx.search(norm) or rx_sq.search(re.sub(r"\s+", "", norm)):
                    snippets.append(raw.strip())
                    break
            if len(snippets) >= 3:
                break
        hits[c["chunk_id"]] = {"chunk": c, "patterns": matched, "lines": snippets[:3]}
    ranked = sorted(hits.values(), key=lambda h: -len(h["patterns"]))
    return ranked


def format_hits(ranked, top):
    out = []
    for h in ranked[:top]:
        c = h["chunk"]
        lines = " ; ".join(h["lines"])[:240]
        out.append(f"{c['file']} | {len(h['patterns'])} patterns | {lines}")
    return "\n".join(out) if out else "(no hits)"


def seed_patterns(question):
    out = chat(SEED_PROMPT.format(q=question), max_tokens=300)
    d = extract_json(out)
    pats = []
    if d:
        for lang in ("de", "en", "fr"):
            for t in d.get(lang) or []:
                t = str(t).strip()
                if t:
                    pats.append(t)
    if not pats:  # fallback: content words of the question itself
        pats = [t for t in re.split(r"[^\w.]+", question.lower()) if len(t) >= 4][:8]
    # grep matches literally: a multi-word phrase rarely survives OCR, so also add
    # each of its words as its own pattern
    extra = []
    for p in pats:
        for w in re.split(r"[^\w.]+", p):
            if len(w) >= 4 and w not in pats and w not in extra:
                extra.append(w)
    pats = pats + extra
    print(f"[seed] {pats}")
    return pats


def run(question):
    chunks = load_chunks()
    print(f"[load] {len(chunks)} chunks from {os.path.basename(CHUNKS_PATH)}")
    patterns = seed_patterns(question)
    seen_files = {}
    for round_no in range(1, MAX_ROUNDS + 1):
        t0 = time.time()
        ranked = grep(chunks, patterns)
        print(f"\n=== round {round_no} ({time.time()-t0:.1f}s grep) patterns={patterns}")
        print(f"    hits: {len(ranked)} chunks, top {min(TOP_SHOWN, len(ranked))} shown to agent")
        for h in ranked[:TOP_SHOWN]:
            print(f"    {h['chunk']['file']} | {sorted(h['patterns'])}")
        for h in ranked:
            seen_files[h["chunk"]["file"]] = seen_files.get(h["chunk"]["file"], 0) + len(h["patterns"])
        if not ranked:
            print("    [no hits; asking agent]")
        t0 = time.time()
        out = chat(AGENT_PROMPT.format(
            q=question, patterns=json.dumps(patterns), round_no=round_no,
            top=TOP_SHOWN, hits=format_hits(ranked, TOP_SHOWN)), max_tokens=150)
        print(f"    [agent {time.time()-t0:.1f}s] raw: {out[:300]}")
        d = extract_json(out)
        if not d:
            print("    [agent output unparseable -> stop]")
            break
        if d.get("action") == "stop":
            files = [str(f) for f in (d.get("files") or []) if str(f) in seen_files or any(str(f) in k for k in seen_files)]
            print(f"    [STOP] files: {files or d.get('files')}")
            break
        new_patterns = [str(p).strip() for p in (d.get("patterns") or []) if str(p).strip()]
        if not new_patterns or sorted(set(new_patterns)) == sorted(set(patterns)):
            print("    [agent converged (pattern set unchanged) -> stop]")
            break
        patterns = new_patterns
    else:
        print(f"\n[cap reached after {MAX_ROUNDS} rounds]")
    print("\n=== final ranked files (pattern-hit counts across rounds) ===")
    ranked = sorted(seen_files.items(), key=lambda x: -x[1])
    for f, n in ranked[:15]:
        print(f"  {n:3d}  {f}")
    return ranked


if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "Which paintings were restituted to France in 1947?"
    print(f"[query] {q}\n[agent model] {AGENT_MODEL}, max rounds {MAX_ROUNDS}")
    run(q)
