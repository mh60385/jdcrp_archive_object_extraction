#!/usr/bin/env python3
"""Small-model pass over the 50-page recon sample, via the local llama.cpp
server (OpenAI-compatible). No text leaves the machine.

Agreed design:
  - model gemma4-e2b-instruct, temperature 0, thinking off,
  - one fixed question per page, fixed JSON output, cannot_tell allowed,
  - answers stored BESIDE the rules and the agent recon, never overwriting,
  - every evidence quote re-checked against the page text (fuzzy threshold),
  - scored against the agent recon layer afterwards (--compare).

Usage:
  python3 b323_model_pass.py --limit 5     # pilot
  python3 b323_model_pass.py               # all 50 sample pages
  python3 b323_model_pass.py --compare     # score vs agent recon
"""

import argparse
import json
import os
import time
import urllib.request

import b323_textutil as tu

ROOT = os.path.dirname(os.path.abspath(__file__))
RUN_DATE = "2026-12-01"
MODEL = os.environ.get("JDCRP_MODEL", "gemma4-e2b-instruct")
ENDPOINT = os.environ.get("LLAMA_SERVER_URL", "http://localhost:8080") \
    + "/v1/chat/completions"
PREP = os.path.join(ROOT, "derived", f"recon_input_{RUN_DATE}.jsonl")
AGENT = os.path.join(ROOT, "derived", f"recon_agent_{RUN_DATE}.jsonl")
OUT = os.path.join(ROOT, "derived",
                   f"model_pass_{MODEL}_{RUN_DATE}.jsonl")
TEXT_CAP = 4000
QUOTE_MAX = 300
THRESHOLD = 0.85

SYSTEM = """You read OCR pages from Bundesarchiv Bestand B 323 (Treuhandverwaltung \
für Kulturgut, Munich: post-war restitution of cultural property, 1945-1955). \
Answer only from the page text given. If unsure, say cannot_tell: true — never guess."""

USER = """Decide from this page:
1. movement_of_objects: does the text note a physical movement of objects \
(artworks, furniture, crates) or a change of their ownership — shipped, \
transferred, handed over, restituted, sold, confiscated? Movement of people \
or letters does not count.
2. destinations: list of places or receiving bodies the objects went or were \
to go. Empty list if none.
3. owner_mentioned: does the text name a person or body as owner, claimant, \
seller or buyer of objects?
4. owner_name: that name, or null.
5. evidence: one verbatim quote (at most 300 characters) from the page that \
supports your answer, copied exactly.
6. cannot_tell: true when the page is too damaged or vague.

Answer as JSON with exactly these keys: movement_of_objects, destinations, \
owner_mentioned, owner_name, evidence, cannot_tell. The three boolean keys \
must be true or false, nothing else. Example of a correct answer: \
{{"movement_of_objects": true, "destinations": ["Holland"], \
"owner_mentioned": true, "owner_name": "Herr Schenk", "evidence": "...", \
"cannot_tell": false}}.

Page text:
---
{page}
---"""


def ask_model(page_text):
    body = json.dumps({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": USER.format(page=page_text[:TEXT_CAP])},
        ],
        "temperature": 0,
        "max_tokens": 500,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = data["choices"][0]["message"]["content"]
    # tolerate markdown fences around the JSON
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw), data.get("usage", {})


def coerce(answer):
    """Small models drift on types; normalise to the agreed schema."""
    def as_bool(v):
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("true", "yes", "1")
        return bool(v)
    out = dict(answer)
    out["movement_of_objects"] = as_bool(answer.get("movement_of_objects"))
    out["owner_mentioned"] = as_bool(answer.get("owner_mentioned"))
    out["cannot_tell"] = as_bool(answer.get("cannot_tell"))
    dests = answer.get("destinations")
    if not isinstance(dests, list):
        dests = [dests] if isinstance(dests, str) and dests else []
    out["destinations"] = [str(d) for d in dests]
    if not isinstance(out.get("owner_name"), (str, type(None))):
        out["owner_name"] = str(out.get("owner_name"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--compare", action="store_true")
    args = ap.parse_args()

    if args.compare:
        agent = {r["doc_id"]: r for r in tu.load_jsonl(AGENT)}
        rows = tu.load_jsonl(OUT)
        agree = {"movement": 0, "destination": 0, "owner": 0}
        verified = 0
        n = 0
        for r in rows:
            if r["doc_id"] not in agent or r.get("error"):
                continue
            n += 1
            a = r["answer"]
            ref = agent[r["doc_id"]]["judgment"]
            m_ok = bool(a.get("movement_of_objects")) == bool(ref.get("movement"))
            d_ok = sorted(a.get("destinations") or []) == sorted(ref.get("destinations") or [])
            o_ok = bool(a.get("owner_mentioned")) == bool(ref.get("owner_mentioned"))
            agree["movement"] += m_ok
            agree["destination"] += d_ok
            agree["owner"] += o_ok
            verified += r.get("evidence_verified", False)
        print(f"model vs agent recon on {n} pages:")
        for k, v in agree.items():
            print(f"  {k:12s} agree {v}/{n}  ({v / n:.0%})")
        print(f"  evidence quotes verified: {verified}/{n} (threshold {THRESHOLD})")
        return

    pages = tu.load_jsonl(PREP)
    if args.limit:
        pages = pages[:args.limit]
    done_ids = {r["doc_id"] for r in tu.load_jsonl(OUT)}
    todo = [p for p in pages if p["doc_id"] not in done_ids]
    print(f"{len(pages)} sample pages, {len(todo)} to run", flush=True)

    t0 = time.time()
    with open(OUT, "a", encoding="utf-8") as out:
        for i, p in enumerate(todo):
            rec = {"doc_id": p["doc_id"], "group": p["group"], "model": MODEL,
                   "answer": None, "error": None,
                   "evidence_score": None, "evidence_verified": False}
            try:
                answer, usage = ask_model(p["page_text"])
                rec["raw_answer"] = answer
                rec["answer"] = coerce(answer)
                rec["usage"] = usage
                quote = tu.norm(answer.get("evidence") or "")[:QUOTE_MAX]
                score = tu.partial_ratio(quote, tu.norm(p["page_text"]))
                rec["evidence_score"] = round(score, 3)
                rec["evidence_verified"] = score >= THRESHOLD
            except Exception as exc:
                rec["error"] = str(exc)[:300]
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if (i + 1) % 10 == 0 or i + 1 == len(todo):
                rate = (time.time() - t0) / (i + 1)
                print(f"  {i + 1}/{len(todo)}  ({rate:.1f}s/page)", flush=True)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
