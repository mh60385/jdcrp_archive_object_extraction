#!/usr/bin/env python3
"""Passage-level model extraction, checked by Python.

Feed: the sentence of each movement event the rules layer found on the
50-page recon sample (~260 chars, not the whole page).
Model: extracts destination and owner from the passage, strict JSON.
Python: coerces types, verifies the evidence quote against the source
passage (fuzzy 0.85), scores against the agent recon layer.

One model call per event; answers stored beside the rules, never overwriting.

Usage:
  python3 b323_model_pass.py --limit 5      # pilot on 5 events
  python3 b323_model_pass.py                # all events on the sample
  python3 b323_model_pass.py --compare      # score vs agent recon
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
AGENT = os.path.join(ROOT, "derived", f"recon_agent_{RUN_DATE}.jsonl")
PREP = os.path.join(ROOT, "derived", f"recon_input_{RUN_DATE}.jsonl")
OUT = os.path.join(ROOT, "derived", f"model_pass_{MODEL}_{RUN_DATE}.jsonl")
FALLBACK = os.path.join(ROOT, "derived",
                        f"model_pass_fallback_{MODEL}_{RUN_DATE}.jsonl")
THRESHOLD = 0.85
TEXT_CAP = 4000      # page text cap for the fallback pass

SYSTEM = """You are an art historian investigating archival text about looted art \
and its restitution (1945-1955). You read each passage and report the \
destination and owner it names. Answer only from the passage. If unsure, \
say cannot_tell: true — never guess."""

USER = """From this passage, report as JSON:
{{"destination": "<place or receiver, or null>", "owner": "<owner, claimant, \
seller or buyer named, or null>", "evidence": "<verbatim quote, max 200 chars>", \
"cannot_tell": true|false}}

A destination follows nach / an / zum / zur / to / into — "nach Frankreich", \
"an Holland", "zum Handler". A place after von / aus / from is the origin — \
skip it. Examples: "die Bilder nach Frankreich restitutiert" -> destination \
"Frankreich"; "an den Käufer Herrn Schenk" -> destination "Deutschland", \
owner "Herr Schenk".

Passage:
---
{passage}
---

JSON only:"""


def ask_model(passage):
    body = json.dumps({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": USER.format(passage=passage)},
        ],
        "temperature": TEMP,
        "max_tokens": 200,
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


def coerce(answer):
    out = dict(answer)
    out["cannot_tell"] = (answer.get("cannot_tell") is True
                          or str(answer.get("cannot_tell", "")).lower() in ("true", "yes"))
    for k in ("destination", "owner"):
        v = out.get(k)
        out[k] = str(v).strip() if v not in (None, "", "null") else None
        if out[k] and out[k].lower() in ("none", "n/a", "unknown", "not mentioned"):
            out[k] = None
    q = out.get("evidence")
    out["evidence"] = tu.norm(str(q))[:200] if q else None
    return out


def dest_match(mdest, refdests):
    """A model destination counts when it fuzzy-matches a reference one."""
    t = tu.norm(mdest or "").lower()
    if not t:
        return False
    for d in refdests:
        dl = tu.norm(d).lower()
        if tu.partial_ratio(t, dl) >= 0.85 or (len(t) >= 4 and t in dl) \
                or (len(dl) >= 4 and dl in t):
            return True
    return False


def events_on_sample():
    """(doc_id, group, event) for every event on the 50-page sample."""
    sample = {r["doc_id"]: r["group"] for r in tu.load_jsonl(PREP)}
    out = []
    for rec in tu.load_jsonl(os.path.join(
            ROOT, "derived", f"shipments_{RUN_DATE}.jsonl")):
        if rec["doc_id"] not in sample:
            continue
        for i, ev in enumerate(rec["events"]):
            out.append((rec["doc_id"], sample[rec["doc_id"]], i, ev))
    return out


def page_by_id():
    return {r["doc_id"]: r["page_text"] for r in tu.load_jsonl(PREP)}


def run_fallback():
    """Second pass with ample context: for every event the passage-level run
    left without a destination, re-ask with the full page as context."""
    pages = page_by_id()
    rows = [r for r in tu.load_jsonl(OUT) if not r.get("error")]
    todo = [r for r in rows if not (r["answer"] or {}).get("destination")]
    done = {(r["doc_id"], r["event_index"]) for r in tu.load_jsonl(FALLBACK)}
    todo = [r for r in todo if (r["doc_id"], r["event_index"]) not in done]
    print(f"fallback: {len(rows)} passage results, "
          f"{len(todo)} without destination to re-ask on full page", flush=True)
    t0 = time.time()
    with open(FALLBACK, "a", encoding="utf-8") as out:
        for i, r in enumerate(todo):
            page = pages.get(r["doc_id"], "")
            rec = {"doc_id": r["doc_id"], "group": r["group"],
                   "event_index": r["event_index"], "model": MODEL,
                   "answer": None, "error": None,
                   "evidence_score": None, "evidence_verified": False}
            try:
                answer, usage = ask_model_page(page)
                rec["answer"] = coerce_page(answer)
                rec["usage"] = usage
                quote = rec["answer"].get("evidence") or ""
                rec["evidence_score"] = round(
                    tu.partial_ratio(quote, tu.norm(page)), 3)
                rec["evidence_verified"] = rec["evidence_score"] >= THRESHOLD
            except Exception as exc:
                rec["error"] = str(exc)[:300]
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if (i + 1) % 10 == 0 or i + 1 == len(todo):
                print(f"  {i + 1}/{len(todo)}  "
                      f"({(time.time() - t0) / (i + 1):.1f}s/page)", flush=True)
    print(f"wrote {FALLBACK}")


FALLBACK_SYSTEM = SYSTEM + " The whole page is given, so an owner or a \
destination named in a different sentence than the movement word still counts. \
You are precise: name only destinations you are sure of, and prefer omitting \
one to guessing one."

FALLBACK_USER = """On this page, objects are moved, restituted, sold or handed \
over. Report as JSON:
{{"destinations": ["<place or receiver the objects went TO>", ...], \
"owner": "<owner, claimant, seller or buyer named, or null>", \
"evidence": "<verbatim quote, max 200 chars>", "cannot_tell": true|false}}

Count as destination only:
- a place after nach / an / zum / zur / to / into — "nach Frankreich", \
"an Holland", "zum Handler";
- a receiving body so transferred to — "the Art Collecting Point, Munich".
Do NOT count:
- origins — "von Holland", "aus Frankreich", "from Paris" is where they \
came FROM;
- letter or document routing — "an den Herrn Minister", "weitergeleitet";
- where a sale or auction took place — "in Paris verkauft", "im Dorotheum \
veräussert";
- historical movements — anything under Napoleon or before 1933.
Examples: "die Bilder nach Frankreich restitutiert" -> ["Frankreich"]; \
"5.8.1948 an Holland" -> ["Holland"]; "sent to Hans W. Lange, BERLIN" -> \
["Berlin"]; "Rückgabe nach Deutschland an den Käufer" -> ["Deutschland"]; \
"ob sie ... nach Frankreich verbracht worden waren (napoleonische Kriege)" \
-> [].

If the page names no destination, return an empty list — that is a valid and \
common answer.

Page:
---
{page}
---

JSON only:"""


def ask_model_page(page_text):
    body = json.dumps({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": FALLBACK_SYSTEM},
            {"role": "user", "content": FALLBACK_USER.format(page=page_text[:TEXT_CAP])},
        ],
        "temperature": TEMP,
        "max_tokens": 300,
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


def coerce_page(answer):
    """Fallback answers carry a destinations LIST; keep them all."""
    out = coerce(answer)
    dests = out.get("destination")
    if isinstance(dests, list):
        out["destinations"] = [str(d).strip() for d in dests if str(d).strip()]
        out["destination"] = out["destinations"][0] if out["destinations"] else None
    elif out.get("destination"):
        out["destinations"] = [out["destination"]]
    return out


def _compare():
    agent = {r["doc_id"]: r for r in tu.load_jsonl(AGENT)}
    rows = tu.load_jsonl(OUT)
    n = d_ok = o_ok = ev_ok = 0
    for r in rows:
        if r["doc_id"] not in agent or r.get("error"):
            continue
        n += 1
        a = r["answer"]
        ref = agent[r["doc_id"]]["judgment"]
        d_ok += (a.get("destination") is None) == (not ref.get("destinations"))
        o_ok += (a.get("owner") is not None) == bool(ref.get("owner_mentioned"))
        ev_ok += r.get("evidence_verified", False)
    print(f"passage-level model vs agent recon on {n} events:")
    print(f"  destination stated/not   agree {d_ok}/{n}  ({d_ok / n:.0%})")
    print(f"  owner stated/not         agree {o_ok}/{n}  ({o_ok / n:.0%})")
    print(f"  evidence quotes verified {ev_ok}/{n}  (threshold {THRESHOLD})")


def compare_combined():
    """Final: passage answer, else fallback; destinations scored as sets,
    string-level (a stated destination counts only if it matches)."""
    agent = {r["doc_id"]: r for r in tu.load_jsonl(AGENT)}
    rows = [r for r in tu.load_jsonl(OUT) if not r.get("error")]
    fb = {(r["doc_id"], r["event_index"]): r
          for r in tu.load_jsonl(FALLBACK) if not r.get("error")}
    n = filled = ev_ok = 0
    tp = fp = fn = 0
    for r in rows:
        if r["doc_id"] not in agent:
            continue
        n += 1
        a = r["answer"]
        src = r
        if not a.get("destination") and (r["doc_id"], r["event_index"]) in fb:
            src = fb[(r["doc_id"], r["event_index"])]
            a = src["answer"]
            filled += 1
        ref = agent[r["doc_id"]]["judgment"].get("destinations") or []
        mdests = a.get("destinations") or ([a["destination"]] if a.get("destination") else [])
        mdests = [d for d in mdests if d]
        ev_ok += src.get("evidence_verified", False)
        matched_ref = set()
        for md in mdests:
            hit = None
            for rd in ref:
                if rd in matched_ref:
                    continue
                if dest_match(md, [rd]):
                    hit = rd
                    break
            if hit:
                matched_ref.add(hit)
            else:
                fp += 1
        tp += len(matched_ref)
        fn += len([d for d in ref if d not in matched_ref])
    p = tp / (tp + fp) if tp + fp else 0
    r = tp / (tp + fn) if tp + fn else 0
    print(f"combined (passage + fallback) on {n} events, "
          f"{filled} filled by fallback:")
    print(f"  destination string-level: P={p:.2f} R={r:.2f} "
          f"F1={2 * p * r / (p + r) if p + r else 0:.2f}  (TP {tp}, wrong {fp}, missed {fn})")
    print(f"  evidence quotes verified {ev_ok}/{n}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--fallback", action="store_true",
                    help="second pass with full page for events without destination")
    ap.add_argument("--compare-combined", action="store_true")
    args = ap.parse_args()

    if args.compare:
        _compare()
        return
    if args.fallback:
        run_fallback()
        return
    if args.compare_combined:
        compare_combined()
        return

    events = events_on_sample()
    if args.limit:
        events = events[:args.limit]
    done = {(r["doc_id"], r["event_index"]) for r in tu.load_jsonl(OUT)}
    todo = [e for e in events if (e[0], e[2]) not in done]
    print(f"{len(events)} events on sample, {len(todo)} to run", flush=True)

    t0 = time.time()
    with open(OUT, "a", encoding="utf-8") as out:
        for i, (doc_id, group, idx, ev) in enumerate(todo):
            passage = ev["sentence"]
            rec = {"doc_id": doc_id, "group": group, "event_index": idx,
                   "model": MODEL, "rule_event": {
                       "movement_family": ev["movement_family"],
                       "signal_kind": ev["signal_kind"],
                       "destination_place": ev["destination_place"],
                       "destination_entity": ev["destination_entity"]},
                   "answer": None, "error": None,
                   "evidence_score": None, "evidence_verified": False}
            try:
                answer, usage = ask_model(passage)
                rec["answer"] = coerce(answer)
                rec["usage"] = usage
                quote = rec["answer"].get("evidence") or ""
                rec["evidence_score"] = round(
                    tu.partial_ratio(quote, tu.norm(passage)), 3)
                rec["evidence_verified"] = rec["evidence_score"] >= THRESHOLD
            except Exception as exc:
                rec["error"] = str(exc)[:300]
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            if (i + 1) % 25 == 0 or i + 1 == len(todo):
                rate = (time.time() - t0) / (i + 1)
                print(f"  {i + 1}/{len(todo)}  ({rate:.1f}s/event)", flush=True)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
