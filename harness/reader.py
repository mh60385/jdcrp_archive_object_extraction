"""Phase-2 reader: the model reads, the code checks.

No lists. The prompts contain no place table, no verb list, no entity table
and no object nouns from config/. The model finds, in one document at a time:

  pass A  what objects and parties and places the document names
          (objects O1.., parties P1.., places L1.., each with a quote)
  pass B  what changed for each object, referencing those numbers only
          (kind: ownership | custody | location | claim)

The gate (deterministic, no judgement):
  - every quote must exist in the page text (fuzzy >= threshold)
  - every reference in pass B must resolve to a mention from pass A
  - every kind/role must be from the closed schema lists
  - a change with no quote, an unresolvable reference or an unknown kind is
    parked with its reason, never silently dropped

Output is a sidecar file, one line per segment:
  derived/phase2_<archive>_<run>_<tag>.jsonl

Usage:
  python3 -m harness read --archive b323 --run 2026-12-03 --temp 0.2 \
      [--sample 12] [--limit N] [--think]
Env:  LLAMA_SERVER_URL (default http://localhost:8080), JDCRP_MODEL,
      JDCRP_TEMP (default 0.2)
"""

import argparse
import datetime
import glob
import json
import os
import re
import statistics
import sys
import time
import urllib.request

from .config import Config
from .segment import page_segments
from .textutil import norm, partial_ratio

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_SEG_CHARS = 6000
MAX_TOKENS = 2048
THINK_TOKENS = 2600
TIMEOUT = 300

ROLES = {"owner", "dealer", "buyer", "seller", "institution", "attorney",
         "claimant", "author", "other"}
KINDS = {"ownership", "custody", "location", "claim"}
REF_RX = re.compile(r"^[OPL]\d+$")

SYSTEM = ("You read archival pages about looted art and its restitution "
          "(1945-1955, German or English). You answer only from the given "
          "text. You never invent. You answer with JSON only.")

PASS_A = """List what this one document mentions.

Reply as JSON only:
{"objects": [{"ref": "O1", "label": "...", "ids": ["..."], "quote": "..."}],
 "parties": [{"ref": "P1", "name": "...", "role": "owner|dealer|buyer|seller|institution|attorney|claimant|author|other", "quote": "..."}],
 "places":  [{"ref": "L1", "name": "...", "quote": "..."}]}

Rules:
- objects: artworks or items this document is about. A case-file number or
  an inventory of a whole collection is not an object on its own.
- ids: only object numbers printed in the text, else [].
- parties: any person, firm, bank, authority or office the text names -
  sender, addressee, owner, buyer, seller, dealer, heir. A role is
  optional; leave "other" if unclear. Places are not parties.
- places: any place or country name printed in the text.
- quote: a few consecutive words copied EXACTLY from the text, containing the
  name or label. Never paraphrase, never shorten inside words.
- Keep to what the text says. Use [] when there is none.

Document:
---
{SEG}
---

JSON only:"""

PASS_B = """Below are the mentions found in this document.

OBJECTS: {OBJS}
PARTIES: {PARTIES}
PLACES:  {PLACES}

For each object, what does the text state happened to it? Use only the
reference numbers above.

Reply as JSON only:
{"changes": [{"kind": "ownership|custody|location|claim", "object": "O1",
   "from": "P3", "to": "L2", "from_text": "...", "to_text": "...",
   "when": "date as printed or null", "quote": "..."}]}

Rules:
- kind: ownership = who owns it (sold, bought, confiscated, inherited,
  restituted); custody = who physically holds or held it; location = where it
  is or was; claim = someone asserts a right to it.
- from/to: reference numbers from the lists above, or null.
- from_text/to_text: the exact words in the document that name that from/to
  target - copy them verbatim (the place words or the person words as printed).
  Use null when the target is not named in words.
- quote: a few consecutive words copied EXACTLY from the text that state this.
  Never paraphrase.
- watch for transfer wording even without a fancy verb: bought, sold, auctioned,
  confiscated, seized, taken into custody, sent, shipped, transferred,
  evacuated, delivered, handed over, restituted, stored at, found in.
  Destination prepositions: nach / an / zum / zur / to / into = "to X".
  Origin prepositions: von / vom / aus / from = "from X". A date line like
  "5.8.1948 an Holland" is also a transfer to Holland.
- Report only what the text states. If nothing is stated, use [].

Document:
---
{SEG}
---

JSON only:"""


def chat(endpoint, model, temp, system, user, think):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": temp,
        "max_tokens": THINK_TOKENS if think else MAX_TOKENS,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": bool(think)},
    }).encode("utf-8")
    req = urllib.request.Request(endpoint.rstrip("/") + "/v1/chat/completions",
                                 data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    msg = data["choices"][0]["message"]
    raw = msg.get("content") or ""
    if not raw.strip() and msg.get("reasoning_content"):
        raw = msg["reasoning_content"]
    usage = data.get("usage") or {}
    return raw, usage.get("completion_tokens"), usage.get("prompt_tokens")


def parse_json(raw):
    """Extract the JSON object from a model answer (fences, prose, thinking)."""
    t = raw.strip()
    if "```" in t:
        parts = t.split("```")
        for p in parts:
            p = p.strip()
            if p.startswith("json"):
                p = p[4:]
            if p.startswith("{"):
                t = p
                break
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object")
    return json.loads(t[a:b + 1])


def verify_quote(quote, page_norm, seg_norm, threshold=0.85):
    q = norm(str(quote or ""))
    if len(q) < 8:
        return 0.0, False
    on_page = partial_ratio(q, page_norm) >= threshold
    in_seg = partial_ratio(q, seg_norm) >= threshold
    return (partial_ratio(q, page_norm)), on_page and in_seg


def gate_pass_a(ans, page_norm, seg_norm):
    """Returns (mentions, stats). Bad mentions are dropped with a reason."""
    objs, parties, places, dropped = [], [], [], []
    for kind, lst, out in (("object", ans.get("objects") or [], objs),
                           ("party", ans.get("parties") or [], parties),
                           ("place", ans.get("places") or [], places)):
        seen = set()
        for m in lst:
            if not isinstance(m, dict):
                dropped.append((kind, "not an object"))
                continue
            name = norm(str(m.get("label") or m.get("name") or ""))
            quote = m.get("quote") or ""
            score, ok = verify_quote(quote, page_norm, seg_norm)
            evidence = "quote"
            if not ok:
                # a mention may skip its quote; then the NAME itself must be
                # found on the page - still deterministic evidence
                score, ok = verify_quote(name, page_norm, seg_norm)
                evidence = "name"
            if not ok or not name:
                dropped.append((kind, "name and quote not on page"))
                continue
            key = (name.lower(), kind)
            if key in seen:
                continue
            seen.add(key)
            rec = {"ref": m.get("ref"), "name": name, "quote": norm(quote),
                   "evidence": evidence, "quote_score": round(score, 3)}
            if kind == "party":
                role = str(m.get("role") or "other").strip().lower()
                rec["role"] = role if role in ROLES else "other"
            if kind == "object":
                ids = m.get("ids") or []
                rec["ids"] = [str(i) for i in ids][:4] if isinstance(ids, list) else []
            out.append(rec)
    return {"objects": objs, "parties": parties, "places": places}, dropped


def resolve_ref(ref, mentions):
    """A reference must match an existing mention of the right kind."""
    if not isinstance(ref, str) or not REF_RX.match(ref.strip()):
        return None
    r = ref.strip()
    pool = (mentions["objects"] if r[0] == "O"
            else mentions["parties"] if r[0] == "P"
            else mentions["places"])
    for m in pool:
        if str(m.get("ref")) == r:
            return r
    return None


def gate_pass_b(ans, mentions, page_norm, seg_norm):
    """Returns (changes, parked). A change needs kind, object, quote."""
    changes, parked = [], []
    for c in ans.get("changes") or []:
        if not isinstance(c, dict):
            continue
        kind = str(c.get("kind") or "").strip().lower()
        obj = resolve_ref(c.get("object"), mentions)
        score, ok = verify_quote(c.get("quote"), page_norm, seg_norm)
        frm, to = resolve_ref(c.get("from"), mentions), resolve_ref(c.get("to"), mentions)
        reason = None
        if kind not in KINDS:
            reason = "unknown kind"
        elif not obj:
            reason = "object reference does not resolve"
        elif not ok:
            reason = "quote not on page"
        elif frm is not None and to is not None and frm == to:
            reason = "from equals to"
        elif frm is None and to is None:
            reason = "no from and no to"
        else:
            # verbatim surface form (from_text/to_text copied from the page)
            # is the primary evidence and is checked on the page; the old
            # name-must-be-in-quote check is only the fallback when the model
            # gave no verbatim text
            texts = {k: norm(str(c.get(k) or "")) for k in ("from_text", "to_text")}
            if any(len(t) >= 3 for t in texts.values()):
                for ref, t in ((frm, texts["from_text"]), (to, texts["to_text"])):
                    if ref is None or len(t) < 3:
                        continue
                    _s, ok_t = verify_quote(t, page_norm, seg_norm)
                    if not ok_t:
                        reason = "from/to text not on page"
                        break
                    # the verbatim text must actually NAME the referenced
                    # target (kills verb-fragment / address-line false accepts)
                    pool = mentions["parties"] if ref[0] == "P" else mentions["places"]
                    nm = next((m["name"] for m in pool if str(m.get("ref")) == ref), "")
                    if nm and partial_ratio(norm(nm), t) < 0.6 and \
                       not any(tok in t for tok in norm(nm).split() if len(tok) >= 4):
                        reason = f"{ref} text does not name the target"
                        break
            else:
                for ref in (frm, to):
                    if ref is None:
                        continue
                    pool = mentions["parties"] if ref[0] == "P" else mentions["places"]
                    nm = next((m["name"] for m in pool if str(m.get("ref")) == ref), "")
                    if nm and partial_ratio(nm, norm(str(c.get("quote") or ""))) < 0.85:
                        reason = f"{ref} ({nm}) not in quote"
                        break
        if reason:
            parked.append({"change": c, "reason": reason})
            continue
        changes.append({"kind": kind, "object": obj, "from": frm, "to": to,
                        "from_text": norm(str(c.get("from_text") or "")) or None,
                        "to_text": norm(str(c.get("to_text") or "")) or None,
                        "when": c.get("when"), "quote": norm(c["quote"]),
                        "quote_score": round(score, 3)})
    return changes, parked


def mention_line(mentions):
    def fmt(pool, tag):
        return "; ".join(
            f"{m['ref']}={m['name']}" + (f" ({m.get('role')})" if m.get("role") not in (None, "other") else "")
            for m in pool[:24]) or "-"
    return (fmt(mentions["objects"], "O"), fmt(mentions["parties"], "P"),
            fmt(mentions["places"], "L"))


def read_segment(seg, page_text, cfg_g, model, temp, endpoint, think,
                 save_raw=False, model_b=None):
    """One segment through pass A (model) and pass B (model_b or model)."""
    page_norm = norm(page_text)
    seg_norm = norm(seg["text"])
    out = {"seg": seg["seg"], "start": seg["start"], "end": seg["end"],
           "chars": len(seg["text"]), "mentions": None, "changes": [],
           "parked": [], "pass_a": {"error": None}, "pass_b": {"error": None}}
    try:
        t0 = time.time()
        raw, ct, pt = chat(endpoint, model, temp, SYSTEM,
                           PASS_A.replace("{SEG}", seg["text"][:MAX_SEG_CHARS]), think)
        if save_raw:
            out["pass_a"]["raw"] = raw[:3000]
        out["pass_a"]["secs"] = round(time.time() - t0, 1)
        ans = parse_json(raw)
        mentions, dropped = gate_pass_a(ans, page_norm, seg_norm)
        out["mentions"], out["pass_a"]["dropped"] = mentions, dropped
        out["pass_a"]["usage"] = {"completion_tokens": ct, "prompt_tokens": pt}
    except Exception as e:                                   # noqa: BLE001
        out["pass_a"]["error"] = f"{type(e).__name__}: {e}"[:200]
        return out
    if not (mentions["objects"] or mentions["parties"]):
        return out                                            # nothing to ask about
    model_b = model_b or model
    out["pass_b"]["model"] = model_b
    try:
        objs, parts, plc = mention_line(mentions)
        user = PASS_B.replace("{OBJS}", objs).replace("{PARTIES}", parts) \
                     .replace("{PLACES}", plc).replace("{SEG}", seg["text"][:MAX_SEG_CHARS])
        t0 = time.time()
        raw, ct, pt = chat(endpoint, model_b, temp, SYSTEM, user, think)
        if save_raw:
            out["pass_b"]["raw"] = raw[:3000]
        out["pass_b"]["secs"] = round(time.time() - t0, 1)
        ans = parse_json(raw)
        changes, parked = gate_pass_b(ans, mentions, page_norm, seg_norm)
        out["changes"], out["parked"] = changes, parked
        out["pass_b"]["usage"] = {"completion_tokens": ct, "prompt_tokens": pt}
    except Exception as e:                                   # noqa: BLE001
        out["pass_b"]["error"] = f"{type(e).__name__}: {e}"[:200]
    return out


def pick_sample(claims, n, extra):
    """Deterministic stratified sample: content pages only, stride across
    sorted doc_ids, plus the named diagnostic pages."""
    pool = [c["doc_id"] for c in claims
            if c["page_class"] == "content" and c["doc_id"] not in extra]
    step = max(1, len(pool) // max(1, n - len(extra)))
    picks = [pool[i * step] for i in range(n - len(extra)) if i * step < len(pool)]
    return sorted(set(picks) | set(extra))


def summarize(records):
    segs = [r for r in records if r.get("mentions")]
    n_seg = len(records)
    a_ok = sum(1 for r in records if not r["pass_a"].get("error"))
    b_ok = sum(1 for r in records if r.get("pass_b") and not r["pass_b"].get("error"))
    m_all = [m for r in segs for m in
             [(o, "object") for o in r["mentions"]["objects"]]
             + [(p, "party") for p in r["mentions"]["parties"]]
             + [(l, "place") for l in r["mentions"]["places"]]]
    q_ok = sum(1 for m, _ in m_all if m["quote_score"] >= 0.85)
    ch = [c for r in records for c in r["changes"]]
    pk = [p for r in records for p in r["parked"]]
    kinds = {}
    for c in ch:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    secs = [r["pass_a"]["secs"] for r in records if r["pass_a"].get("secs")]
    secs += [r["pass_b"]["secs"] for r in records if r["pass_b"].get("secs")]
    return {
        "segments": n_seg, "read": len(segs),
        "passA_json_ok": f"{a_ok}/{n_seg}",
        "passB_attempted": b_ok,
        "mentions": len(m_all),
        "quote_ok": f"{q_ok}/{len(m_all)}"
                    + (f" ({q_ok / len(m_all):.0%})" if m_all else ""),
        "objects": sum(len(r["mentions"]["objects"]) for r in segs),
        "parties": sum(len(r["mentions"]["parties"]) for r in segs),
        "places": sum(len(r["mentions"]["places"]) for r in segs),
        "changes_accepted": len(ch), "changes_kinds": kinds,
        "changes_parked": len(pk),
        "parked_reasons": dict(sorted(
            __import__("collections").Counter(p["reason"] for p in pk).items(),
            key=lambda x: -x[1])),
        "median_secs_per_call": round(statistics.median(secs), 1) if secs else None,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(prog="harness read")
    ap.add_argument("--archive", required=True)
    ap.add_argument("--run", default=datetime.date.today().isoformat())
    ap.add_argument("--temp", type=float,
                    default=float(os.environ.get("JDCRP_TEMP", 0.2)))
    ap.add_argument("--model", default=os.environ.get("JDCRP_MODEL",
                                                      "gemma4-e2b-instruct"))
    ap.add_argument("--model-b", default=None,
                    help="model for pass B only (default: same as --model)")
    ap.add_argument("--sample", type=int, default=0,
                    help="N-page deterministic sample (plus diagnostics)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--docs", default="", help="comma-separated doc_ids")
    ap.add_argument("--trigger-only", action="store_true",
                    help="read only pages with an object ID + movement but no "
                         "rules destination (the model's unique value)")
    ap.add_argument("--tag", default=f"t{os.environ.get('JDCRP_TEMP', 0.2)}")
    ap.add_argument("--think", action="store_true")
    ap.add_argument("--save-raw", action="store_true", dest="save_raw")
    args = ap.parse_args(argv)

    cfg = Config(ROOT, args.archive)
    endpoint = os.environ.get("LLAMA_SERVER_URL", "http://localhost:8080")
    files = sorted(glob.glob(os.path.join(ROOT, cfg.layout["glob"])))
    by_doc = {}
    for path in files:
        rec = json.load(open(path, encoding="utf-8"))
        doc_id = os.path.basename(path)[:-5]
        by_doc[doc_id] = (path, rec.get(cfg.layout["text_field"]) or "")
    claims_path = os.path.join(ROOT, "derived",
                               f"claims_{args.archive}_{args.run}.jsonl")
    claims = [json.loads(l) for l in open(claims_path, encoding="utf-8")] \
        if os.path.exists(claims_path) else []
    claim_by = {c["doc_id"]: c for c in claims}

    if args.docs:
        docs = [d for d in args.docs.split(",") if d in by_doc]
    elif args.trigger_only:
        docs = sorted(c["doc_id"] for c in claims
                      if c["ids"] and c["movement_mentioned"]
                      and not c["shipments_found"])
    elif args.sample:
        diag = [d for d in ("B_323_509_0043", "B_323_510_0194", "B_323_511_0082")
                if d in by_doc]
        docs = pick_sample(claims, args.sample, diag)
    else:
        docs = sorted(by_doc)
    if args.limit:
        docs = docs[:args.limit]

    out_path = os.path.join(ROOT, "derived",
                            f"phase2_{args.archive}_{args.run}_{args.tag}.jsonl")
    records = []
    with open(out_path, "w", encoding="utf-8", buffering=1) as out:
        for doc_id in docs:
            path, text = by_doc[doc_id]
            if not text.strip():
                continue
            segs = page_segments(text)
            for seg in segs:
                r = read_segment(seg, text, cfg.grammar, args.model, args.temp,
                                 endpoint, args.think, save_raw=args.save_raw,
                                 model_b=args.model_b)
                rec = {"doc_id": doc_id, "akte": "_".join(doc_id.split("_")[:3]),
                       "model": args.model, "temp": args.temp, "think": args.think,
                       **r}
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                records.append(rec)

    s = summarize(records)
    print(f"{len(docs)} pages -> {out_path}")
    for k, v in s.items():
        print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
