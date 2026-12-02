#!/usr/bin/env python3
"""Find evidence of onward movement (out-shipments) in the B 323 archive.

Reads the archive JSONs read-only and writes derived/shipments_<date>.jsonl:
one record per page, with one entry per movement found.

A movement needs a verb; a destination is captured only when a place, a
receiving body, or a shipment batch reference sits in the same sentence.
That gives the destination true/false field jdcrp asked for.

Usage:
  python3 b323_shipments.py            # rebuild the layer
  python3 b323_shipments.py --report   # rebuild + summary table
"""

import argparse
import glob
import json
import os
import re
from collections import Counter

import b323_objectid as base

ROOT = os.path.dirname(os.path.abspath(__file__))
RUN_DATE = "2026-12-01"
RULES_VERSION = "2026-12-01.c"
SCHEMA_VERSION = 1

# --- movement words ------------------------------------------------------------
MOVEMENTS = [
    # noun forms need a following preposition; bare "Restitution" is a topic
    ("restitution", re.compile(
        r"(?:restitutiert|restituted|zurückgef(?:ü|ue)hrt|zurück(?:ge)?erstattet"
        r"|zurückgegeben|returned\s+to"
        r"|R(?:ü|ue)ckgabe\s+(?:des|der|an|nach)"
        r"|R(?:ü|ue)ckf(?:ü|ue)hrung\s+(?:von|des|nach))", re.I)),
    ("transfer", re.compile(
        r"(?:übergeben|überstellt|übersandt|abgegeben|abgeliefert|ausgeliefert"
        r"|weiterg(?:e|ä)ben|weitergeleitet|transferiert|transferred|forwarded"
        r"|delivered\s+to|sent\s+to|shipped\s+to)", re.I)),
    ("transport", re.compile(
        r"(?:transportiert|abtransportiert|verbracht|verlagert|verladen"
        r"|abgeholt|überf(?:ü|ue)hrt|versandt|verschickt|abgegangen)", re.I)),
    ("disposal", re.compile(
        r"(?:verkauft|ver(?:ä|ae)u(?:ß|ss)ert|versteigert|sold|sale\s+to)", re.I)),
]

# --- destination vocabulary ----------------------------------------------------
PLACES = {
    "Frankreich": "Frankreich", "France": "Frankreich", "Paris": "Frankreich",
    "Holland": "Niederlande", "Niederlande": "Niederlande",
    "Amsterdam": "Niederlande", "Haag": "Niederlande",
    "Belgien": "Belgien", "Belgium": "Belgien", "Brüssel": "Belgien",
    "Brussel": "Belgien", "Antwerpen": "Belgien",
    "England": "England", "London": "England", "Großbritannien": "England",
    "USA": "USA", "Amerika": "USA", "America": "USA", "New York": "USA",
    "Italien": "Italien", "Italy": "Italien", "Rom": "Italien",
    "Schweiz": "Schweiz", "Zürich": "Schweiz", "Basel": "Schweiz",
    "Österreich": "Österreich", "Austria": "Österreich", "Wien": "Österreich",
    "Israel": "Israel", "Palästina": "Israel", "Polen": "Polen",
    "Tschechoslowakei": "Tschechoslowakei", "Ungarn": "Ungarn",
    "Spanien": "Spanien", "Portugal": "Portugal", "Schweden": "Schweden",
    "Dänemark": "Dänemark", "Norwegen": "Norwegen",
    "Wiesbaden": "Deutschland", "München": "Deutschland",
    "Munich": "Deutschland", "Deutschland": "Deutschland",
    "Germany": "Deutschland", "Vienna": "Österreich", "Cologne": "Deutschland",
    "Hamburg": "Deutschland", "Dresden": "Deutschland", "Nürnberg": "Deutschland",
    "Mannheim": "Deutschland", "Baden-Baden": "Deutschland",
    "Frankfurt": "Deutschland", "Berlin": "Deutschland",
    "Offenbach": "Deutschland", "Karlsruhe": "Deutschland",
    "Stuttgart": "Deutschland", "Bonn": "Deutschland",
}
PLACE_RX = re.compile(r"\b(" + "|".join(sorted(map(re.escape, PLACES), key=len, reverse=True)) + r")\b")

ENTITIES = [
    "Property Control", "Central Collecting Point", "Collecting Point",
    "MFA&A", "MFAA", "CCP", "Treuhandverwaltung", "Belgische Mission",
    "Belgian Mission", "Restitutionsamt", "Landesverband", "Landvolkbank",
    "Bundesarchiv", "Ministerium", "Kunsthandlung", "Auktionshaus",
]
ENTITY_RX = re.compile(r"\b(" + "|".join(re.escape(e) for e in sorted(ENTITIES, key=len, reverse=True)) + r")", re.I)

BATCH_RX = re.compile(
    r"(?:\d{1,3}\s*(?:st|nd|rd|th)\s+(?:French|Belgian|Dutch|British|American)\s+shipment"
    r"|shipment\s+\d{1,3}\b"
    r"|Transport\s*(?:Nr\.?)?\s*\d+"
    r"|Mün\.\s*Nr\.\s*\d{4,6}"
    r"|Kiste\s*Nr\.?\s*\d+)", re.I)

# a preposition leading into a destination, so we do not grab any country mention
PREP = r"(?:nach|an|to|into|in|über|via)"

DATE_RX = re.compile(
    r"(?:\b\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}\b"
    r"|\b\d{1,2}/\d{1,2}/(?:19)?\d{2}\b"
    r"|\b\d{1,2}\.?\s+(?:Januar|Februar|März|April|Mai|Juni|Juli|August|"
    r"September|Oktober|November|Dezember|January|February|March|April|May|"
    r"June|July|August|September|October|November|December)\s+\d{4}\b)", re.I)

COUNT_RX = re.compile(r"\((\d{1,3})\s+(?:paintings?|objects?|items?|pieces?|Gemälde|Bilder|Objekte)\)", re.I)
NUM_OBJ_RX = re.compile(r"\b(\d{1,3})\s+(Gemälde|Bilder|Bildern|Sessel|Teppiche|Vasen|Bücher|Figuren|Kisten)\b")

SENT_STOP = re.compile(r"[.!?;:\n]")

# "changed hands" wording: ownership or claim moving, object may not move at all
OWNERSHIP_RX = re.compile(
    r"nicht mehr im Besitz|nicht mehr in (?:dem )?Besitz|not anymore in possession"
    r"|in den Besitz|Eigentum|property of|Forderung|Anspruch|abgetreten"
    r"|übereignet|erworben von|purchased by|bought by", re.I)
CLAIM_HOLDER_RX = re.compile(r"Bank|Volksbank|Landvolkbank|Landesverband|Verband|Kasse|Gesellschaft", re.I)

# movement words that describe people or paperwork rather than objects
PERSON_RX = re.compile(r"\bSoldat\w*|als Zivilist\w*|\bcivilian|as a civilian", re.I)
TIME_RX = re.compile(r"verbrachte\s+(?:die\s+)?(?:letzten\s+)?(?:Tage|Zeit|Wochen|Monate|Jahre)", re.I)
DOCUMENT_RX = re.compile(
    r"copies|receipts|for your information|Abschrift|forwarded herewith"
    r"|files which|Schreiben vom|letter of|Unterlagen|Aktenst\w+|Schriftst\w+"
    r"|Listen|Belege|Rechnungen|übergebenen", re.I)
HISTORICAL_RX = re.compile(
    r"napoleon|w(?:ä|ae)hrend der (?:napoleonischen|Kriege)"
    r"|\b1[0-8]\d\d\b", re.I)


def sentence_window(text, pos, limit=260):
    """Return (start, end) of the sentence-ish chunk around pos."""
    start = max(0, pos - limit)
    m = None
    for m in SENT_STOP.finditer(text, start, pos):
        pass
    if m:
        start = m.end()
    end = min(len(text), pos + limit)
    m2 = SENT_STOP.search(text, pos, end)
    if m2:
        end = m2.start()
    return start, end


def find_events(text):
    events = []
    for fam, rx in MOVEMENTS:
        for m in rx.finditer(text):
            s, e = m.span()
            w_start, w_end = sentence_window(text, s)
            window = text[w_start:w_end]
            # destination must FOLLOW the verb (within 100 chars). A place
            # mentioned before it is usually the origin, not the destination.
            after = text[e:e + 45]
            place = country = entity = batch = None
            best = None
            for pm in re.finditer(PREP + r"\s+(?:der\s+|den\s+|die\s+|das\s+|the\s+)?", after, re.I):
                rest = after[pm.end():]
                mp = PLACE_RX.match(rest)
                if mp and (best is None or pm.start() < best[0]):
                    best = (pm.start(), "place", mp.group(1))
                me = ENTITY_RX.search(rest[:40])
                if me and (best is None or pm.start() < best[0]):
                    best = (pm.start(), "entity", me.group(1))
            if best:
                if best[1] == "place":
                    place = best[2]
                    country = PLACES.get(place, "?")
                else:
                    entity = best[2]
            mb = BATCH_RX.search(window)
            if mb:
                batch = base.norm(mb.group(0))

            # things that look like movement but are not a movement of objects
            excluded = None
            if TIME_RX.search(window):
                excluded = "time-spent"
            elif PERSON_RX.search(window):
                excluded = "person"
            elif DOCUMENT_RX.search(window):
                excluded = "documents"
            elif HISTORICAL_RX.search(window):
                excluded = "historical"

            # objects may sit in the same sentence or elsewhere on the page
            wide_start = max(0, s - 600)
            wide_end = min(len(text), e + 600)
            wide = text[wide_start:wide_end]
            objects = base.find_object_types(wide)
            for o in objects:
                o["scope"] = ("sentence"
                              if w_start <= wide_start + o["span"][0] and wide_start + o["span"][1] <= w_end
                              else "page")
            counts = [int(x) for x in COUNT_RX.findall(window)]
            num_obj = NUM_OBJ_RX.search(window)
            if num_obj:
                counts.append(int(num_obj.group(1)))

            date = DATE_RX.search(window)

            if excluded:
                place = country = entity = batch = None
            destination_found = bool(place or entity or batch)

            # a change of hands is a signal too, even when nothing physically moved
            if fam == "disposal" or OWNERSHIP_RX.search(window) or (
                    entity and CLAIM_HOLDER_RX.search(entity)):
                signal_kind = "ownership_change"
            else:
                signal_kind = "physical_movement"
            if destination_found and objects:
                confidence = "strong"
            elif destination_found or objects:
                confidence = "medium"
            else:
                confidence = "weak"

            events.append({
                "movement_family": fam,
                "movement_text": re.sub(r"\s+(?:des|der|an|nach|von)$", "",
                                        base.norm(m.group(0))),
                "span": [s, e],
                "destination_found": destination_found,
                "destination_place": place,
                "destination_country": country,
                "destination_entity": entity,
                "shipment_ref": batch,
                "objects": [{"family": o["family"], "term": o["term"],
                             "scope": o["scope"]} for o in objects],
                "object_count": counts[0] if counts else None,
                "date_raw": date.group(0) if date else None,
                "confidence": confidence,
                "signal_kind": signal_kind,
                "excluded": excluded,
                "sentence": base.norm(window),
            })
    # a list page repeats the same line many times; count it, do not inflate
    merged = {}
    for ev in events:
        key = (ev["movement_family"], ev["sentence"])
        if key in merged:
            merged[key]["occurrences"] += 1
            if not merged[key]["destination_found"] and ev["destination_found"]:
                merged[key].update({k: ev[k] for k in (
                    "destination_found", "destination_place", "destination_country",
                    "destination_entity", "shipment_ref", "confidence")})
            continue
        ev["occurrences"] = 1
        merged[key] = ev
    events = list(merged.values())
    events.sort(key=lambda x: x["span"][0])
    return events


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true", help="print summary table")
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(ROOT, "B323", "B_323_*", "B_323_*.json")))
    out_dir = os.path.join(ROOT, "derived")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"shipments_{RUN_DATE}.jsonl")

    conf = Counter()
    fam = Counter()
    pages_with = 0
    pages_movement_no_dest = 0
    dest_places = Counter()
    kinds = Counter()
    with open(out_path, "w", encoding="utf-8") as out:
        for path in files:
            rec = json.load(open(path, encoding="utf-8"))
            text = rec.get("transcriptie") or ""
            events = find_events(text)
            if events:
                pages_with += 1
            if events and not any(e["destination_found"] for e in events):
                pages_movement_no_dest += 1
            for e in events:
                conf[e["confidence"]] += 1
                fam[e["movement_family"]] += 1
                kinds[e["signal_kind"]] += 1
                if e["destination_place"]:
                    dest_places[e["destination_place"]] += 1

            out.write(json.dumps({
                "doc_id": os.path.basename(path)[:-5],
                "file": os.path.relpath(path, ROOT),
                "page_class": base.page_class(text),
                "shipments_found": any(e["destination_found"] for e in events),
                "events": events,
                "source": {"bestandsnaam": rec.get("bestandsnaam"),
                           "volledig_pad": rec.get("volledig_pad")},
                "schema_version": SCHEMA_VERSION,
                "rules_version": RULES_VERSION,
                "date_run": RUN_DATE,
            }, ensure_ascii=False) + "\n")

    if args.report:
        print(f"pages: {len(files)}  pages with a movement word: {pages_with}")
        print(f"pages with movement but no destination: {pages_movement_no_dest}")
        print("events by confidence:", dict(conf))
        print("events by movement type:", dict(fam))
        print("events by signal kind:", dict(kinds))
        print("destinations:", dest_places.most_common(12))
    print(f"wrote {out_path} (rules {RULES_VERSION})")


if __name__ == "__main__":
    main()
