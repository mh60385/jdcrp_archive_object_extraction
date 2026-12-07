"""The single LLM call point.

Trigger (both must be true, both decided by regex):
  - the page has an object ID            (the question is well-posed)
  - the page has a movement word and no destination was found

Prompt: anchored on the object ID and the page text; the model must answer
with a sentence from the page, or "not stated".

Acceptance gate (decided by regex, not by the model): the quoted sentence must
exist in the page (fuzzy), contain a movement word, and contain the
destination after a destination preposition with no origin preposition in
front of it. Anything else is rejected and the field stays blank.

The model's answer is written to a SIDECAR file (claims_..._llm.jsonl), next
to the regex answer — never over it.

Usage:
  python3 -m harness llm --archive b323 --run 2026-12-03 --dry-run --limit 3
  python3 -m harness llm --archive b323 --run 2026-12-03            # real calls
Env:  LLAMA_SERVER_URL (default http://localhost:8080), JDCRP_MODEL, JDCRP_TEMP
"""

import argparse
import json
import os
import re
import sys
import urllib.request

from .config import Config
from .textutil import norm, partial_ratio, load_jsonl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEXT_CAP = 4000

SYSTEM = ("You are an art historian reading archival pages about looted art "
          "and its restitution (1945-1955). You answer only from the page "
          "given to you. If the page does not say, you say 'not stated'. "
          "Never guess.")

USER = """On this page the object reference "{ids}" is mentioned (context: "{ctx}").

Question: did this object move, and if so where to (place or receiving body) or to whom?

Answer ONLY as JSON:
{{"moved": true|false, "destination": "<place or receiver, or null>",
  "owner": "<owner/claimant/seller/buyer named, or null>",
  "evidence": "<one sentence copied verbatim from the page, max 200 chars>",
  "cannot_tell": true|false}}

Rules: a destination follows nach / an / zum / zur / to / into; a place after
von / aus / from is the origin, not the destination. If no such sentence exists,
answer {{"moved": false, "destination": null, "owner": null, "evidence": "",
"cannot_tell": true}}.

Page:
---
{page}
---

JSON only:"""


def triggers(claims):
    out = []
    for c in claims:
        if not c["ids"] or not c["events"]:
            continue
        if any(e["destination_found"] for e in c["events"]):
            continue
        if all(e["excluded"] for e in c["events"]):
            continue
        out.append(c)
    return out


def build_prompt(c, page_text, cfg):
    ids = ", ".join(i["text"] for i in c["ids"][:3])
    ctx = ""
    if c["events"]:
        ctx = c["events"][0]["sentence"][:160]
    return USER.format(ids=ids, ctx=ctx, page=page_text[:TEXT_CAP])


def ask(model, temp, endpoint, system, user):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": temp,
        "max_tokens": 400,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")
    req = urllib.request.Request(endpoint.rstrip("/") + "/v1/chat/completions",
                                 data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    msg = data["choices"][0]["message"]
    raw = msg.get("content") or ""
    if not raw.strip() and msg.get("reasoning_content"):
        # some models emit reasoning instead of content when thinking is on
        raw = msg["reasoning_content"]
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw)


def gate(answer, page_text, cfg):
    """Regex decides. Returns (accepted_destinations, reason)."""
    ev = norm(str(answer.get("evidence") or ""))[:200]
    dest = norm(str(answer.get("destination") or ""))
    if not ev or not dest:
        return [], "no evidence or no destination"
    if partial_ratio(ev, norm(page_text)) < cfg.grammar.get("fuzzy_threshold", 0.85):
        return [], "evidence quote not found in page"
    if not any(rx.search(ev) for _, rx in cfg.verbs) and not re.search(
            r"\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}\s+(?:an|nach|to)\b", ev, re.I):
        return [], "no movement word in evidence"
    if dest.lower() not in ev.lower():
        return [], "destination not in evidence"
    m = None
    for pm in cfg.dest_prep_rx.finditer(ev):
        rest = ev[pm.end():pm.end() + 60]
        if re.match(r"[^.,;:()]*?" + re.escape(dest), rest, re.I):
            m = pm
            break
    if not m:
        return [], "no destination preposition before the destination in evidence"
    if cfg.origin_prep_rx.search(ev[max(0, m.start() - 10):m.start()]):
        return [], "origin preposition governs the slot"
    if not (cfg.places.get(dest.lower()) or cfg.receiver_rx.search(dest)
            or cfg.entities.get(dest.lower())):
        return [], "destination is not a known place/receiver/entity"
    p = cfg.place(dest)
    return [{"value": p["canonical"] if p else dest,
             "kind": p["kind"] if p else "receiver",
             "country": p["country"] if p else None}], None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    cfg = Config(ROOT, args.archive)
    derived = os.path.join(ROOT, "derived")
    claims = load_jsonl(os.path.join(derived, f"claims_{args.archive}_{args.run}.jsonl"))
    texts = {}
    import glob
    for path in sorted(glob.glob(os.path.join(ROOT, cfg.layout["glob"]))):
        rec = json.load(open(path, encoding="utf-8"))
        texts[os.path.basename(path)[:-5]] = rec.get(cfg.layout["text_field"]) or ""

    todo = triggers(claims)
    if args.limit:
        todo = todo[:args.limit]
    print(f"llm slot: {len(todo)} pages of {len(claims)} have an object ID + a "
          f"movement with no destination (trigger pages)")

    model = os.environ.get("JDCRP_MODEL", "gemma4-e2b-instruct")
    temp = float(os.environ.get("JDCRP_TEMP", "0.3"))
    endpoint = os.environ.get("LLAMA_SERVER_URL", "http://localhost:8080")

    out_path = os.path.join(derived, f"claims_{args.archive}_{args.run}_llm.jsonl")
    if args.dry_run:
        for c in todo:
            print("=" * 60)
            print(c["doc_id"], "ids:", [i["text"] for i in c["ids"][:3]])
            print(build_prompt(c, texts.get(c["doc_id"], ""), cfg)[:1200])
        print(f"dry run: {len(todo)} prompts, no calls made")
        return 0

    n_ok = n_rej = n_err = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for i, c in enumerate(todo):
            page = texts.get(c["doc_id"], "")
            rec = {"doc_id": c["doc_id"], "ids": [x["text"] for x in c["ids"]],
                   "model": model, "answer": None, "evidence_score": None,
                   "accepted_destinations": [], "rejection_reason": None, "error": None}
            try:
                ans = ask(model, temp, endpoint, SYSTEM, build_prompt(c, page, cfg))
                rec["answer"] = ans
                rec["evidence_score"] = round(
                    partial_ratio(norm(str(ans.get("evidence") or ""))[:200], norm(page)), 3)
                dests, why = gate(ans, page, cfg)
                rec["accepted_destinations"] = dests
                rec["rejection_reason"] = why
                if dests:
                    n_ok += 1
                else:
                    n_rej += 1
            except Exception as exc:
                rec["error"] = str(exc)[:300]
                n_err += 1
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if (i + 1) % 10 == 0:
                print(f"  {i + 1}/{len(todo)} (accepted {n_ok}, rejected {n_rej}, "
                      f"errors {n_err})", flush=True)
    print(f"wrote {out_path}: {n_ok} accepted, {n_rej} rejected, {n_err} errors "
          f"of {len(todo)} trigger pages")
    return 0


if __name__ == "__main__":
    sys.exit(main())
