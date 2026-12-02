"""Independent audit of the claims layer.

Deliberately shares no code with the engine: its own normaliser and fuzzy
matcher, its own span math. It re-reads the archive and re-checks every claim
in claims_<archive>_<run>.jsonl (and the llm sidecar if present):

  - every ID / object / owner span is in bounds and matches the source text
  - every event's movement word sits inside its span
  - every quoted sentence exists in the source page (fuzzy threshold)
  - every destination value appears near its event span in the source
  - every llm answer's evidence quote exists in the page and passes the same
    preposition gate the engine uses
"""

import difflib
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def norm(t):
    return re.sub(r"\s+", " ", t or "").strip()


def partial_ratio(needle, hay):
    if not needle:
        return 1.0
    if needle in hay:
        return 1.0
    m = difflib.SequenceMatcher(None, needle, hay, autojunk=False)
    return sum(b.size for b in m.get_matching_blocks()) / len(needle)


def load_tsv_pairs(path):
    """Read places.tsv -> alias->country, and verbs.tsv -> verb regex, without
    importing the engine (config is data, the matching code here is ours)."""
    places = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            a, c, co, k = line.rstrip("\n").split("\t")[:4]
            places[a.lower()] = co
    return places


def load_verbs(path):
    pats = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            fam, pat = line.rstrip("\n").split("\t")[:2]
            pats.append(re.compile(pat, re.I))
    return pats


def gate_ok(evidence, dest, verb_rx, dest_prep, origin_prep, thresh):
    """The preposition gate: quoted sentence must contain a movement word and
    the destination after a destination preposition with no origin preposition
    in front of it."""
    q = norm(evidence)
    if not q or not any(v.search(q) for v in verb_rx):
        return False, "no movement word in evidence"
    if not dest or dest.lower() not in q.lower():
        return False, "destination not in evidence"
    m = re.search(r"(?:" + dest_prep + r")\s+[^.,;:()\n]{0,40}?"
                  + re.escape(dest), q, re.I)
    if not m:
        return False, "no destination preposition before the destination"
    if re.search(r"(?:" + origin_prep + r")\s*$", q[max(0, m.start() - 10):m.start()], re.I):
        return False, "origin preposition governs the slot"
    return True, None


def audit_claim(text, c, places, verbs, grammar, thresh):
    fails = []

    def chk(name, ok, detail=""):
        if not ok:
            fails.append({"check": name, "detail": detail})

    for h in c.get("ids", []) + c.get("objects", []):
        s, e = h["span"]
        if not (0 <= s <= e <= len(text)):
            chk("span in bounds", False, h.get("text") or h.get("term"))
        else:
            score = partial_ratio(norm(h.get("text") or h.get("term")), norm(text[s:e]))
            chk("id/object matches source", score >= 0.9, f"{score:.2f}")
    for o in c.get("owners", []):
        s, e = o["span"]
        if 0 <= s <= e <= len(text):
            score = partial_ratio(norm(o["name"]), norm(text[s:e]))
            chk("owner name matches source", score >= 0.9, f"{score:.2f}")
            chk("owner snippet exists", partial_ratio(norm(o.get("snippet", "")), norm(text)) >= thresh)
        else:
            chk("owner span in bounds", False, o["name"])
    for ev in c.get("events", []):
        s, e = ev["span"]
        if not (0 <= s <= e <= len(text)):
            chk("event span in bounds", False, ev["movement_text"])
            continue
        if ev.get("position") == "dated":
            chk("dated handover pattern in span",
                bool(re.search(r"\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}", text[s:e]))
                and bool(re.search(r"\b(?:an|nach|to)\b", text[s:e], re.I)),
                text[s:e][:40])
        else:
            chk("movement word in span",
                partial_ratio(norm(ev["movement_text"]), norm(text[s:e])) >= 0.9,
                ev["movement_text"])
        chk("sentence exists in page",
            partial_ratio(norm(ev.get("sentence", "")), norm(text)) >= thresh)
        chk("destination flag consistent",
            ev["destination_found"] == bool(ev["destinations"] or ev.get("batch")))
        for d in ev.get("destinations", []):
            near = text[max(0, s - 300):min(len(text), e + 300)]
            cands = [d["value"], d.get("raw") or ""]
            chk("destination near event",
                any(partial_ratio(norm(x), norm(near)) >= thresh for x in cands if x),
                f'{d["value"]} / {d.get("raw")}')
    return fails


def main(archive, run, derived):
    cfg_dir = os.path.join(ROOT, "config", archive)
    layout = json.load(open(os.path.join(cfg_dir, "layout.json"), encoding="utf-8"))
    grammar = json.load(open(os.path.join(cfg_dir, "grammar.json"), encoding="utf-8"))
    places = load_tsv_pairs(os.path.join(cfg_dir, "places.tsv"))
    verbs = load_verbs(os.path.join(cfg_dir, "verbs.tsv"))
    thresh = grammar.get("fuzzy_threshold", 0.85)
    dest_prep = "|".join(grammar["dest_preps"])
    origin_prep = "|".join(grammar["origin_preps"])

    texts = {}
    for path in sorted(glob.glob(os.path.join(ROOT, layout["glob"]))):
        rec = json.load(open(path, encoding="utf-8"))
        texts[os.path.basename(path)[:-5]] = rec.get(layout["text_field"]) or ""

    claims_path = os.path.join(derived, f"claims_{archive}_{run}.jsonl")
    claims = [json.loads(l) for l in open(claims_path, encoding="utf-8")]
    llm_path = os.path.join(derived, f"claims_{archive}_{run}_llm.jsonl")
    llm = {r["doc_id"]: r for r in
           ([json.loads(l) for l in open(llm_path, encoding="utf-8")]
            if os.path.exists(llm_path) else [])}

    out_path = os.path.join(derived, f"audit_{archive}_{run}.jsonl")
    n_pass = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for c in claims:
            text = texts.get(c["doc_id"], "")
            fails = audit_claim(text, c, places, verbs, grammar, thresh)
            lr = llm.get(c["doc_id"])
            if lr and lr.get("answer") and not lr.get("error"):
                ev = lr["answer"].get("evidence") or ""
                score = partial_ratio(norm(ev), norm(text))
                if score < thresh:
                    fails.append({"check": "llm evidence exists in page",
                                  "detail": f"{score:.2f}"})
                else:
                    for d in lr.get("accepted_destinations", []):
                        ok, why = gate_ok(ev, d, verbs, dest_prep, origin_prep, thresh)
                        if not ok:
                            fails.append({"check": "llm gate", "detail": why})
            if not fails:
                n_pass += 1
            out.write(json.dumps({"doc_id": c["doc_id"], "passed": not fails,
                                  "failures": fails}, ensure_ascii=False) + "\n")
    print(f"audited {len(claims)} pages at threshold {thresh}: "
          f"{n_pass} clean, {len(claims) - n_pass} with findings -> {out_path}")
    return 0 if n_pass == len(claims) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3]))
