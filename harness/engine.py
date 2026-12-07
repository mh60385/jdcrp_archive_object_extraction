"""The extraction engine.

One pass per page: repair OCR line-wrap, find object IDs and object words,
find movement events and their destinations, find owners. Every claim keeps a
span in the ORIGINAL page text plus the verbatim sentence it came from.

Destination grammar (the rule that decides "where did it go"):
  - a place/receiver after a destination preposition (nach/an/zum/to/into/...)
    in the same clause as the movement word is a destination
  - German also puts it before the verb: "nach Holland zurückgegeben"
  - "von/aus/from" marks the origin and is never a destination
  - conjunction lists ("nach Frankreich und Holland") expand
  - a receiver followed by ", City" also captures the city
  - exclusion patterns (sale location, archive location, dateline, person,
    documents, historical, time spent) cancel the event
"""

import os
import re

from .textutil import norm, normalise_ocr, to_original_span

SENT_STOP = re.compile(r"[.!?;:\n]")
NAME_PART = r"(?:von|van|de|der|den|zu|zum|zur|la|le|du|an|am)"
NAME_RX = re.compile(
    r"\b(?:" + NAME_PART + r"\s+)?[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-']{1,}"
    r"(?:(?:\s+" + NAME_PART + r")?\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-']{1,}){0,3}\b")
ORG_RX = re.compile(
    r"\b[A-ZÄÖÜ][\wäöüß.&-]*(?:\s+[A-ZÄÖÜ][\wäöüß.&-]*)*\s+"
    r"(?:GmbH|AG|KG|OHG|Bankverein|Bankhaus|Bank|Gesellschaft|Verband|Kasse"
    r"|Aktiengesellschaft|Kommanditgesellschaft)\b", re.I)


def page_class(text, layout):
    t = text.strip()
    if not t:
        return "empty"
    if len(t) <= layout.get("cover_max", 350) and any(
            w in t for w in layout.get("cover_words", [])):
        return "front_page"
    if len(t) <= layout.get("stub_max", 120):
        return "stub"
    return "content"


def clauses(text):
    """Split on sentence stops; paragraph breaks count, single line breaks do
    not (they were already turned into spaces by normalise_ocr)."""
    out, start = [], 0
    for m in SENT_STOP.finditer(text):
        if m.start() > start:
            out.append((start, m.start()))
        start = m.end()
    if start < len(text):
        out.append((start, len(text)))
    return out


def clause_of(cl_list, pos):
    for s, e in cl_list:
        if s <= pos < e:
            return s, e
    return (cl_list[-1] if cl_list else (0, 0))


def find_ids(ntext, cfg):
    hits = []
    for fam, rx in cfg.ids:
        for m in rx.finditer(ntext):
            hits.append({"family": fam, "text": norm(m.group(0)), "span": list(m.span())})
    hits.sort(key=lambda h: (h["span"][0], -(h["span"][1] - h["span"][0])))
    kept = []
    for h in hits:
        if any(k["span"][0] <= h["span"][0] and k["span"][1] >= h["span"][1]
               and (k["span"][1] - k["span"][0]) > (h["span"][1] - h["span"][0])
               for k in kept):
            continue
        kept.append(h)
    return sorted(kept, key=lambda h: h["span"][0])


def find_objects(ntext, cfg):
    out = []
    for fam, term, rx in cfg.object_rx:
        for m in rx.finditer(ntext):
            t = m.group(0)
            # German nouns are capitalised; an all-lowercase hit is a verb/noise
            if not any(c.isupper() for c in t):
                continue
            if t.startswith("Uhr") and re.search(r"\d", ntext[max(0, m.start() - 5):m.start()]):
                continue
            out.append({"family": fam, "term": t, "span": list(m.span())})
    return sorted(out, key=lambda h: h["span"][0])


ARTICLES = r"(?:the|der|den|die|das|dem|des|a|an|of)?"
ORIGIN_WORD = re.compile(r"\b(?:von|vom|aus|from)\b", re.I)


def _gap_ok(gap, cfg):
    """Is the text between two candidates just glue? Allowed: empty,
    conjunction (und/and), articles (the/der/die), or a comma apposition
    ("Collecting Point, Munich"). Never allowed: an origin word (von/aus/from)."""
    if ORIGIN_WORD.search(gap):
        return False
    g = gap.strip()
    if not g:
        return True
    if cfg.conj_rx.match(gap):
        return True
    if re.fullmatch(ARTICLES + r"[\s,]*", gap, re.I):
        return True
    if g.endswith(","):
        return True
    return False


def _phrase_candidates(seg, cfg):
    """Places / receivers / institutions inside one prepositional phrase."""
    found = []
    for m in cfg.place_rx.finditer(seg):
        p = cfg.place(m.group(1))
        found.append((m.start(), m.end(), {"value": p["canonical"], "raw": m.group(1),
                                            "kind": p["kind"], "country": p["country"]}))
    for m in cfg.receiver_rx.finditer(seg):
        found.append((m.start(), m.end(), {"value": norm(m.group(1)), "raw": m.group(1),
                                            "kind": "receiver", "country": None}))
    for m in cfg.entity_rx.finditer(seg):
        found.append((m.start(), m.end(), {"value": cfg.entities[m.group(1).lower()],
                                            "raw": m.group(1), "kind": "entity",
                                            "country": None}))
    found.sort(key=lambda x: x[0])
    res, prev_end = [], 0
    for st, en, cand in found:
        if not _gap_ok(seg[prev_end:st], cfg):
            continue
        res.append(cand)
        prev_end = en
    return res


def _dest_after(after, cfg, verb_ends_prep=False):
    """Destination phrase right after the movement word. If the verb itself
    ends in a destination preposition ("sent to ..."), the phrase starts
    immediately after the verb."""
    g = cfg.grammar
    if verb_ends_prep:
        cands = _phrase_candidates(after[:g["phrase_chars"]], cfg)
        if cands:
            return cands, "after_verb"
    for pm in cfg.dest_prep_rx.finditer(after):
        lead = after[max(0, pm.start() - 10):pm.start()]
        if cfg.origin_prep_rx.search(lead):
            continue  # "von X nach Y": the prep right after von is not ours
        seg = after[pm.end():pm.end() + g["phrase_chars"]]
        if pm.group(1).lower() == "in" and not (
                cfg.receiver_rx.search(seg) or cfg.entity_rx.search(seg)):
            continue  # "bought in Paris" is a purchase location, not a shipment
        bridge = re.match(
            r"(?:[A-ZÄÖÜ][\wäöüß.\-]*(?:\s+|,\s*)){0,%d}?" % g["name_bridge_tokens"], seg)
        if bridge:
            seg = seg[bridge.end():]
        cands = _phrase_candidates(seg, cfg)
        if cands:
            return cands, "after_verb"
    return [], None


def _dest_before(before, cfg):
    """German pre-verbal destination: "nach Holland zurückgegeben"."""
    g = cfg.grammar
    best = []
    for pm in cfg.dest_prep_rx.finditer(before):
        lead = before[max(0, pm.start() - 10):pm.start()]
        if cfg.origin_prep_rx.search(lead):
            continue
        seg = before[pm.end():pm.end() + g["phrase_chars"]]
        cands = _phrase_candidates(seg, cfg)
        if cands:
            best = cands  # keep the one nearest the verb
    return (best, "before_verb") if best else ([], None)


def find_events(ntext, cfg, cl_list):
    g = cfg.grammar
    events = []

    # dated handover without a verb: "5.8.1948 an Holland"
    dated_rx = re.compile(
        r"\b\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}\s+(?:an|nach|to)\s+"
        r"(?:der\s+|den\s+|die\s+|das\s+)?("
        + "|".join(sorted((re.escape(a) for a in cfg.places), key=len, reverse=True))
        + r")\b", re.I)
    for dm in dated_rx.finditer(ntext):
        p = cfg.place(dm.group(1))
        events.append({
            "family": "transfer", "movement_text": "dated handover",
            "span": list(dm.span()), "position": "dated",
            "destinations": [{"value": p["canonical"], "raw": dm.group(1),
                              "kind": p["kind"], "country": p["country"]}],
            "destination_found": True, "excluded": None, "batch": None,
        })

    for fam, rx in cfg.verbs:
        for m in rx.finditer(ntext):
            s, e = m.span()
            cl_s, cl_e = clause_of(cl_list, s)
            clause = ntext[cl_s:cl_e]
            after = ntext[e:e + g["after_verb_chars"]]
            before = ntext[cl_s:s]
            near = ntext[max(0, s - 40):e + 40]

            excluded = None
            for name, erx in cfg.exclusions:
                target = clause if name == "dateline" else near
                if erx.search(target):
                    excluded = name
                    break

            verb_ends_prep = bool(cfg.dest_prep_rx.search(ntext[max(s, e - 12):e]))
            dests, pos = _dest_after(after, cfg, verb_ends_prep)
            if not dests:
                dests, pos = _dest_before(before, cfg)
            batch = cfg.batch_rx.search(clause)
            if excluded:
                dests, pos, batch = [], None, None
            events.append({
                "family": fam, "movement_text": norm(m.group(0)),
                "span": [s, e], "position": pos,
                "destinations": dests,
                "destination_found": bool(dests or batch),
                "excluded": excluded,
                "batch": norm(batch.group(0)) if batch else None,
            })

    # merge repeated identical events (list pages repeat the same line)
    merged = {}
    for ev in events:
        key = (ev["family"], ev["movement_text"], tuple(
            (d["value"], d["kind"]) for d in ev["destinations"]))
        if key in merged:
            merged[key]["occurrences"] += 1
            continue
        ev["occurrences"] = 1
        merged[key] = ev
    out = sorted(merged.values(), key=lambda x: x["span"][0])
    return out


def _name_ok(name, cfg):
    toks = name.split()
    if len(name) < 4 or len(toks) > 5:
        return False
    if any(t in cfg.stopwords for t in toks):
        return False
    if any(t.lower().startswith(s) for t in toks for s in cfg.stems):
        return False
    if any(len(t) == 1 for t in toks):
        return False
    if name.lower() in cfg.places or name.lower() in cfg.entities:
        return False
    return True


def find_owners(ntext, cfg, cl_list):
    """Owner names: a capitalised run or an org name in the same clause as
    ownership wording. Same-clause is what keeps this field usable."""
    owners = []
    for m in cfg.owner_trigger_rx.finditer(ntext):
        cl_s, cl_e = clause_of(cl_list, m.start())
        clause = ntext[cl_s:cl_e]
        for nm in NAME_RX.finditer(clause):
            name = norm(nm.group(0))
            if not _name_ok(name, cfg):
                continue
            owners.append({"name": name, "trigger": norm(m.group(0)),
                           "span": [cl_s + nm.start(), cl_s + nm.end()]})
        for om in ORG_RX.finditer(clause):
            name = norm(om.group(0))
            if not _name_ok(name, cfg):
                continue
            owners.append({"name": name, "trigger": norm(m.group(0)),
                           "span": [cl_s + om.start(), cl_s + om.end()]})
    seen, unique = set(), []
    for o in owners:
        key = (o["name"], tuple(o["span"]))
        if key not in seen:
            seen.add(key)
            unique.append(o)
    return unique


def extract_page(doc_id, path, text, cfg):
    """Full extraction for one page. Spans are returned in original-text
    coordinates; sentences are verbatim slices of the original text."""
    ntext, idx = normalise_ocr(text)
    cl_list = clauses(ntext)
    ids = find_ids(ntext, cfg)
    seen_id, uniq_ids = set(), []
    for h in ids:
        k = (h["family"], h["text"])
        if k not in seen_id:
            seen_id.add(k); uniq_ids.append(h)
    ids = uniq_ids
    objects = find_objects(ntext, cfg)
    events = find_events(ntext, cfg, cl_list)
    owners = find_owners(ntext, cfg, cl_list)

    def orig(s, e):
        return to_original_span(idx, s, e, len(text))

    def snippet(s, e):
        a, b = orig(s, e)
        return norm(text[a:b])

    out_events = []
    for ev in events:
        ws = max(0, ev["span"][0] - 120)
        we = min(len(ntext), ev["span"][1] + 160)
        out_events.append({
            "family": ev["family"],
            "movement_text": ev["movement_text"],
            "span": orig(*ev["span"]),
            "position": ev["position"],
            "destinations": [{"value": d["value"], "raw": d["raw"], "kind": d["kind"],
                              "country": d["country"]} for d in ev["destinations"]],
            "destination_found": ev["destination_found"],
            "excluded": ev["excluded"],
            "batch": ev["batch"],
            "occurrences": ev["occurrences"],
            "sentence": snippet(ws, we),
        })

    akte = "_".join(doc_id.split("_")[:cfg.layout.get("akte_parts", 2)])
    return {
        "doc_id": doc_id,
        "file": os.path.relpath(path, cfg.root),
        "akte": akte,
        "page_class": page_class(text, cfg.layout),
        "ids": [{"family": h["family"], "text": h["text"], "span": orig(*h["span"])}
                for h in ids],
        "objects": [{"family": o["family"], "term": o["term"], "span": orig(*o["span"])}
                    for o in objects],
        "events": out_events,
        "owners": [{"name": o["name"], "trigger": o["trigger"], "span": orig(*o["span"]),
                    "snippet": snippet(*o["span"])} for o in owners],
        "place_mentioned": bool(cfg.place_rx.search(ntext)),
        "movement_mentioned": bool(out_events),
        "shipments_found": any(e["destination_found"] for e in out_events),
        "llm": None,
    }


def group_objects(claims):
    """One record per object ID: its pages, object types, movements,
    destinations and owners across the whole Akte."""
    by_id = {}
    no_id = {}
    for c in claims:
        evs = [e for e in c["events"] if not e["excluded"]]
        if not c["ids"]:
            no_id.setdefault(c["akte"], []).append((c, evs))
            continue
        for i in c["ids"]:
            key = i["text"]
            rec = by_id.setdefault(key, {
                "id": key, "family": i["family"], "akte": c["akte"],
                "pages": [], "object_families": set(), "events": [],
                "destinations": {}, "owners": set(),
            })
            if c["doc_id"] not in rec["pages"]:
                rec["pages"].append(c["doc_id"])
            rec["object_families"].update(o["family"] for o in c["objects"])
            for e in evs:
                ek = (c["doc_id"], e["family"], e["movement_text"],
                      tuple(d["value"] for d in e["destinations"]))
                if ek not in {(x[0], x[1], x[2], x[3]) for x in rec["events"]}:
                    rec["events"].append((c["doc_id"], e["family"], e["movement_text"],
                                          tuple(d["value"] for d in e["destinations"]),
                                          e["sentence"]))
                for d in e["destinations"]:
                    rec["destinations"].setdefault(
                        d["value"], {"value": d["value"], "kind": d["kind"],
                                     "country": d["country"], "pages": set()})
                    rec["destinations"][d["value"]]["pages"].add(c["doc_id"])
            rec["owners"].update(o["name"] for o in c["owners"])

    out = []
    for key in sorted(by_id):
        r = by_id[key]
        out.append({
            "id": r["id"], "family": r["family"], "akte": r["akte"],
            "pages": sorted(r["pages"]),
            "object_families": sorted(r["object_families"]),
            "events": [{"doc_id": a, "family": b, "movement": c,
                        "destinations": list(d), "sentence": s}
                       for a, b, c, d, s in r["events"]],
            "destinations": [{"value": v, "kind": d["kind"], "country": d["country"],
                              "pages": sorted(d["pages"])}
                             for v, d in sorted(r["destinations"].items())],
            "owners": sorted(r["owners"]),
        })
    for akte in sorted(no_id):
        pages = [c["doc_id"] for c, _ in no_id[akte]]
        evs = [e for c, ee in no_id[akte] for e in ee]
        out.append({
            "id": None, "family": "unidentified", "akte": akte, "pages": sorted(pages),
            "object_families": sorted({o["family"] for c, _ in no_id[akte]
                                       for o in c["objects"]}),
            "events": [{"doc_id": c["doc_id"], "family": e["family"],
                        "movement": e["movement_text"],
                        "destinations": [d["value"] for d in e["destinations"]],
                        "sentence": e["sentence"]} for c, ee in no_id[akte] for e in ee],
            "destinations": sorted({d["value"] for e in evs for d in e["destinations"]}),
            "owners": sorted({o["name"] for c, _ in no_id[akte] for o in c["owners"]}),
        })
    return out

