#!/usr/bin/env python3
"""Three-stage harness: rules -> judge -> passage reader.

Stage 1  RULES: recall-first regex candidates per page, straight from the
         shipments layer (place references, entities, owner name runs).
         Deliberately loose: over-capture is fine, pruning is stage 2.
Stage 2  JUDGE: gemma answers one closed question per candidate — is this
         string a destination / an owner on this page? yes / no / not-sure.
         No generation, nothing to hallucinate.
Stage 3  READER: for events with movement but no accepted destination after
         judging, the model reads the passage (then the page) and extracts.

Every stage is evaluated separately against the agent recon layers. Python
verifies every evidence quote; nothing overwrites the rules output.

Usage:
  python3 b323_harness.py --judge --limit 5     # pilot
  python3 b323_harness.py --judge               # stage 2, all sample pages
  python3 b323_harness.py --reader              # stage 3, residue events
  python3 b323_harness.py --evaluate            # per-stage evaluation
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
TEMP = float(os.environ.get("JDCRP_TEMP", "0.3"))
ENDPOINT = os.environ.get("LLAMA_SERVER_URL", "http://localhost:8080") \
    + "/v1/chat/completions"
PREP = os.path.join(ROOT, "derived", f"recon_input_{RUN_DATE}.jsonl")
AGENT = os.path.join(ROOT, "derived", f"recon_agent_{RUN_DATE}.jsonl")
SHIPMENTS = os.path.join(ROOT, "derived", f"shipments_{RUN_DATE}.jsonl")
JUDGE_OUT = os.path.join(ROOT, "derived", f"judge_{MODEL}_{RUN_DATE}.jsonl")
READER_OUT = os.path.join(ROOT, "derived", f"reader_{MODEL}_{RUN_DATE}.jsonl")
THRESHOLD = 0.85
TEXT_CAP = 4000

JUDGE_SYSTEM = """You are an art historian investigating archival text about \
looted art and its restitution (1945-1955). You are given a candidate string \
that a regex pass found on a page. Answer only whether the page text supports \
it. If unsure, say not_sure — never guess."""

JUDGE_USER = """Candidate found on the page: "{candidate}" (kind: {kind}).

Question: {question}

Answer rule: quote the sentence on this page in which objects move to, or are \
held by, this candidate. If you cannot quote such a sentence, the answer is \
"no" — a place merely mentioned, an address, a header, a letter recipient, \
or a historical (pre-1933) mention is NOT support.

Answer as JSON: {{"verdict": "yes"|"no"|"not_sure", "evidence": "<the sentence \
you quote, verbatim, max 200 chars — empty if verdict is no>", \
"cannot_tell": true|false}}

Example. Candidate "Holland", kind destination. Page contains \
"5.8.1948 an Holland (von Goudstikker, Amsterdam)" — that is a movement \
sentence with the candidate after "an", so: \
{{"verdict": "yes", "evidence": "5.8.1948 an Holland (von Goudstikker, \
Amsterdam)", "cannot_tell": false}}. If the page only said \
"Holland, Belgien, Luxemburg 10. 5. 1940" in a list of cutoff dates, the \
verdict would be "no" with empty evidence: the place is merely listed.

{question}

Page:
---
{page}
---

JSON only:"""

KIND_QUESTIONS = {
    "destination": 'Did objects described on this page move TO this candidate? '
                   'Counted only after nach/an/zum/zur/to/into; "von/aus/from" '
                   'is an origin; letter routing and sale locations do not count.',
    "owner": "Is this candidate named on this page as an OWNER, CLAIMANT, "
             "SELLER or BUYER of objects (not merely as an addressee or a "
             "signatory of the letter)?",
}

DEST_PREP_NOTE = "acceptance is mechanical: the quote must contain 'destination-prep + candidate' and no origin-prep before it"


def verify_judgment(candidate, quote):
    """Mechanical acceptance of a judge 'yes': the quoted sentence must show
    the candidate in the judged role. Judge proposes, Python disposes."""
    import re
    q = tu.norm(quote or "")
    c = tu.norm(candidate["value"])
    if not q or c.lower() not in q.lower():
        return False, "candidate not in evidence quote"
    if candidate["kind"] == "destination":
        # candidate must sit after a destination preposition inside the quote,
        # and that preposition must not be an origin
        esc = re.escape(c)
        m = re.search(r"(nach|an|zum|zur|to|into)\s+([^.,;:)\n]{0,40}?)" + esc,
                      q, re.I)
        if not m:
            return False, "no destination preposition before candidate in quote"
        if re.search(r"(?:von|vom|aus|from)\s*$", q[max(0, m.start() - 8):m.start()], re.I):
            return False, "candidate follows an origin preposition"
    return True, None

READER_SYSTEM = JUDGE_SYSTEM
READER_USER = b323_model_pass_user = """From this page, report the movement \
the rules flagged and fill:
{{"destinations": ["<place or receiver objects went TO>", ...], \
"owner": "<owner/claimant/seller/buyer named, or null>", \
"evidence": "<verbatim quote, max 200 chars>", "cannot_tell": true|false}}

Destinations follow nach / an / zum / zur / to / into. A place after von / \
aus / from is the origin — skip it. Letter routing and historical \
(Napoleonic) movements do not count. Empty list is a valid answer.

Page:
---
{page}
---

JSON only:"""


def ask(system, user):
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": TEMP,
        "max_tokens": 250,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw = data["choices"][0]["message"]["content"]
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw), data.get("usage", {})


def load_jsonl(path):
    return tu.load_jsonl(path)


def candidates():
    """Stage 1: recall-first candidate pool per page, from the rules layer."""
    pool = []
    for rec in load_jsonl(SHIPMENTS):
        if not any(r["doc_id"] == rec["doc_id"] for r in load_jsonl(PREP)):
            continue
        entries = []
        for p in rec.get("place_references") or []:
            entries.append({"kind": "destination", "value": p["value"],
                            "span": p["span"]})
        for o in rec.get("owners") or []:
            entries.append({"kind": "owner", "value": o["name"],
                            "span": o["span"]})
        if entries:
            pool.append({"doc_id": rec["doc_id"], "page_class": rec["page_class"],
                         "events": rec["events"], "candidates": entries})
    return pool


def run_judge(limit=0):
    pages = {r["doc_id"]: r["page_text"] for r in load_jsonl(PREP)}
    pool = candidates()
    if limit:
        pool = pool[:limit]
    done = {(r["doc_id"], c["kind"], tuple(c["span"])) for r in load_jsonl(JUDGE_OUT)
            for c in [r["candidate"]]}
    todo = [(p, c) for p in pool for c in p["candidates"]
            if (p["doc_id"], c["kind"], tuple(c["span"])) not in done]
    print(f"stage 2 judge: {len(pool)} pages, {len(todo)} candidates", flush=True)
    t0 = time.time()
    with open(JUDGE_OUT, "a", encoding="utf-8") as out:
        for i, (p, c) in enumerate(todo):
            rec = {"doc_id": p["doc_id"], "model": MODEL,
                   "candidate": c, "answer": None, "error": None,
                   "evidence_score": None, "evidence_verified": False}
            try:
                answer, usage = ask(
                    JUDGE_SYSTEM,
                    JUDGE_USER.format(candidate=c["value"], kind=c["kind"],
                                      question=KIND_QUESTIONS[c["kind"]],
                                      page=pages[p["doc_id"]][:TEXT_CAP]))
                rec["answer"] = answer
                rec["usage"] = usage
                q = tu.norm(str(answer.get("evidence") or ""))[:200]
                rec["evidence_score"] = round(
                    tu.partial_ratio(q, tu.norm(pages[p["doc_id"]])), 3)
                rec["evidence_verified"] = rec["evidence_score"] >= THRESHOLD
                verdict = (answer.get("verdict") or "").lower()
                accepted = (verdict == "yes" and rec["evidence_verified"])
                reason = None
                if verdict == "yes":
                    accepted, reason = verify_judgment(c, answer.get("evidence"))
                rec["accepted"] = accepted
                rec["rejection_reason"] = reason
            except Exception as exc:
                rec["error"] = str(exc)[:300]
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if (i + 1) % 25 == 0 or i + 1 == len(todo):
                print(f"  {i + 1}/{len(todo)}  "
                      f"({(time.time() - t0) / (i + 1):.1f}s/candidate)", flush=True)
    print(f"wrote {JUDGE_OUT}")


def run_reader():
    """Stage 3: movement events with no judged-yes destination."""
    pages = {r["doc_id"]: r["page_text"] for r in load_jsonl(PREP)}
    judged = {}
    for r in load_jsonl(JUDGE_OUT):
        if r.get("error") or not r.get("evidence_verified"):
            continue
        v = (r.get("answer") or {}).get("verdict")
        key = r["doc_id"]
        judged.setdefault(key, {"destination": set(), "owner": set()})
        if v == "yes":
            judged[key][r["candidate"]["kind"]].add(
                tu.norm(r["candidate"]["value"]).lower())
    todo = []
    for rec in load_jsonl(SHIPMENTS):
        if rec["doc_id"] not in pages:
            continue
        acc = judged.get(rec["doc_id"], {"destination": set(), "owner": set()})
        for i, ev in enumerate(rec["events"]):
            if ev["destination_place"] or ev["destination_entity"]:
                continue  # rules already resolved this event
            if ev.get("destination_place") in acc["destination"]:
                continue
            if ev.get("destination_entity") and \
                    tu.norm(ev["destination_entity"]).lower() in acc["destination"]:
                continue
            todo.append((rec["doc_id"], i, ev))
    done = {(r["doc_id"], r["event_index"]) for r in load_jsonl(READER_OUT)}
    todo = [(d, i, e) for d, i, e in todo if (d, i) not in done]
    print(f"stage 3 reader: {len(todo)} events need extra pickup", flush=True)
    t0 = time.time()
    with open(READER_OUT, "a", encoding="utf-8") as out:
        for i, (doc_id, idx, ev) in enumerate(todo):
            rec = {"doc_id": doc_id, "event_index": idx, "model": MODEL,
                   "passage": ev["sentence"], "answer": None, "error": None,
                   "evidence_score": None, "evidence_verified": False,
                   "fallback_used": False}
            try:
                answer, _ = ask(READER_SYSTEM,
                                READER_USER.format(page=ev["sentence"]))
                rec["answer"] = answer
            except Exception as exc:
                rec["error"] = str(exc)[:300]
            if (not rec["answer"] or not (rec["answer"].get("destinations")
                                          or rec["answer"].get("owner"))):
                try:
                    answer, _ = ask(READER_SYSTEM,
                                    READER_USER.format(page=pages[doc_id][:TEXT_CAP]))
                    rec["answer"] = answer
                    rec["fallback_used"] = True
                except Exception as exc:
                    rec["error"] = str(exc)[:300]
            if rec["answer"]:
                q = tu.norm(str(rec["answer"].get("evidence") or ""))[:200]
                rec["evidence_score"] = round(
                    tu.partial_ratio(q, tu.norm(pages[doc_id])), 3)
                rec["evidence_verified"] = rec["evidence_score"] >= THRESHOLD
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if (i + 1) % 10 == 0 or i + 1 == len(todo):
                print(f"  {i + 1}/{len(todo)}  "
                      f"({(time.time() - t0) / (i + 1):.1f}s/event)", flush=True)
    print(f"wrote {READER_OUT}")


def evaluate():
    """Per-stage evaluation against the agent recon layers."""
    agent = {r["doc_id"]: r for r in load_jsonl(AGENT)}
    agent_ev = {r["doc_id"]: r for r in load_jsonl(
        os.path.join(ROOT, "derived", f"recon_agent_events_{RUN_DATE}.jsonl"))}

    def f1(p, r):
        return 2 * p * r / (p + r) if p + r else 0.0

    # --- stage 1: candidate pool recall ---
    ref_d = ref_o = hit_d = hit_o = 0
    pool_d = pool_o = 0
    for doc_id, a in agent.items():
        page = tu.norm(pages_text(doc_id)).lower()
        refs_d = [tu.norm(d).lower() for d in a["judgment"].get("destinations") or []]
        for r in load_jsonl(JUDGE_OUT):
            if r["doc_id"] != doc_id:
                continue
            c = r["candidate"]
            if c["kind"] == "destination":
                pool_d += 1
            else:
                pool_o += 1
    pool_by_doc = {}
    for r in load_jsonl(JUDGE_OUT):
        pool_by_doc.setdefault(r["doc_id"], []).append(r["candidate"])
    for doc_id, a in agent.items():
        cands = pool_by_doc.get(doc_id, [])
        page = tu.norm(pages_text(doc_id)).lower()
        for d in a["judgment"].get("destinations") or []:
            ref_d += 1
            dl = tu.norm(d).lower()
            if any(tu.partial_ratio(dl, tu.norm(c["value"]).lower()) >= 0.85
                   or tu.partial_ratio(tu.norm(c["value"]).lower(), dl) >= 0.85
                   for c in cands if c["kind"] == "destination"):
                hit_d += 1
        if a["judgment"].get("owner_mentioned"):
            names = [tu.norm(o["name"]).lower()
                     for o in load_jsonl(SHIPMENTS) if False]  # placeholder
    print("stage 1 RULES candidate pool:")
    print(f"  destination candidates: {pool_d}, reference destinations: {ref_d}, "
          f"found in pool: {hit_d} (recall {hit_d / ref_d:.0%})" if ref_d else "  n/a")
    # --- stage 2: judge precision ---
    yes_d = wrong_d = 0
    for r in load_jsonl(JUDGE_OUT):
        if r.get("error") or not r.get("evidence_verified"):
            continue
        if (r.get("answer") or {}).get("verdict") != "yes":
            continue
        if r["candidate"]["kind"] != "destination":
            continue
        ref = agent[r["doc_id"]]["judgment"].get("destinations") or []
        if ref and any(tu.partial_ratio(tu.norm(r["candidate"]["value"]).lower(),
                                        tu.norm(d).lower()) >= 0.85
                       or tu.partial_ratio(tu.norm(d).lower(),
                                           tu.norm(r["candidate"]["value"]).lower()) >= 0.85
                       for d in ref):
            yes_d += 1
        else:
            wrong_d += 1
    print("stage 2 JUDGE (destinations, evidence-verified yes verdicts):")
    print(f"  judged yes: {yes_d + wrong_d}, matching reference: {yes_d}, "
          f"not matching: {wrong_d} (precision "
          f"{yes_d / (yes_d + wrong_d):.0%})" if yes_d + wrong_d else "  none judged yes")
    # --- stage 3: reader ---
    n = d_ok = ev_ok = 0
    for r in load_jsonl(READER_OUT):
        if r.get("error"):
            continue
        n += 1
        a = r.get("answer") or {}
        ref_ev = agent_ev.get(r["doc_id"])
        d_ok += bool(a.get("destinations")) == bool(ref_ev and
                any(x["answer"].get("destination") for x in [ref_ev]))
        ev_ok += r.get("evidence_verified", False)
    print(f"stage 3 READER: {n} events, destinations stated on "
          f"{sum(1 for r in load_jsonl(READER_OUT) if (r.get('answer') or {}).get('destinations'))}, "
          f"evidence verified {ev_ok}/{n}")


def pages_text(doc_id):
    pages = pages_text.cache if hasattr(pages_text, "cache") else None
    if pages is None:
        pages_text.cache = {r["doc_id"]: r["page_text"]
                            for r in load_jsonl(PREP)}
    return pages_text.cache[doc_id]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--reader", action="store_true")
    ap.add_argument("--evaluate", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    if args.judge:
        run_judge(args.limit)
    elif args.reader:
        run_reader()
    elif args.evaluate:
        evaluate()


if __name__ == "__main__":
    main()
