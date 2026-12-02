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
RULES_VERSION = "2026-12-01.e"
SCHEMA_VERSION = 2

# --- movement words ------------------------------------------------------------
MOVEMENTS = [
    # noun forms need a following preposition; bare "Restitution" is a topic
    ("restitution", re.compile(
        r"(?:restitutiert|restituted|zurückgef(?:ü|ue)hrt|zurück(?:ge)?erstattet"
        r"|zurückgegeben|zurückgeben|returned\s+to"
        r"|R(?:ü|ue)ckgabe\s+(?:des|der|an|nach|kultureller)"
        r"|R(?:ü|ue)ckf(?:ü|ue)hrung\s+(?:von|des|nach))", re.I)),
    ("transfer", re.compile(
        r"(?:übergeben|überstellt|übersandt|abgegeben|abgeliefert|ausgeliefert"
        r"|weiterg(?:e|ä)ben|weitergeleitet|transferiert|transferred|forwarded"
        r"|delivered\s+to|sent\s+to|shipped\s+to|received\s+from|erhalten\s+von"
        r"|taken\s+over|taken\s+into\s+custody|übernommen"
        r"|in\s+Verwahrung\s+genommen|evakuiert)", re.I)),
    ("transport", re.compile(
        r"(?:transportiert|abtransportiert|verbracht|verlagert|verladen"
        r"|abgeholt|überf(?:ü|ue)hrt|versandt|gesandt|verschickt|abgegangen)", re.I)),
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
    "Jugoslawien": "Jugoslawien", "Yugoslavia": "Jugoslawien",
    "Kroatien": "Jugoslawien", "Slowenien": "Jugoslawien",
    "Zagreb": "Jugoslawien", "Belgrad": "Jugoslawien",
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
    # German cities that turn up in the archive (recon sample findings)
    "Köln": "Deutschland", "Bremen": "Deutschland", "Düsseldorf": "Deutschland",
    "Essen": "Deutschland", "Wuppertal": "Deutschland", "Würzburg": "Deutschland",
    "Krefeld": "Deutschland", "Remagen": "Deutschland", "Heidelberg": "Deutschland",
    "Starnberg": "Deutschland", "Oberstdorf": "Deutschland",
    "Freising": "Deutschland", "Dachau": "Deutschland",
    "Bad Godesberg": "Deutschland", "Bad Tölz": "Deutschland",
    "Linz": "Österreich", "Hilversum": "Niederlande",
}
PLACE_RX = re.compile(r"\b(" + "|".join(sorted(map(re.escape, PLACES), key=len, reverse=True)) + r")\b")

ENTITIES = [
    "Property Control", "Central Collecting Point", "Collecting Point",
    "MFA&A", "MFAA", "CCP", "Treuhandverwaltung", "Belgische Mission",
    "Belgian Mission", "Restitutionsamt", "Landesverband", "Landvolkbank",
    "Bundesarchiv", "Ministerium", "Kunsthandlung", "Auktionshaus",
]
# receiving-party nouns: a destination can be a role, not a place
# ("zum Handler", "an die Bank", "an den Auktionator")
RECEIVER_RX = re.compile(
    r"\b((?:Handler|Händler|Kunsthändler|Antiquitätenhändler|Auktionator"
    r"|Auktionshaus|Kunsthandlung|Bank|Bankhaus|Museum|Landesmuseum"
    r"|Staatsmuseum|Kunstsammlung|Behörde|Dienststelle|Amt|Collecting Point"
    r"|Verwaltung|Kommission|Ausschuss|Erbe|Erben|Käufer|Verkäufer|Besitzer"
    r"|Eigentümer|Treuhänder|Konsulat|Botschaft|Militärregierung))\b", re.I)
ENTITY_RX = re.compile(r"\b(" + "|".join(re.escape(e) for e in sorted(ENTITIES, key=len, reverse=True)) + r")", re.I)

BATCH_RX = re.compile(
    r"(?:\d{1,3}\s*(?:st|nd|rd|th)\s+(?:French|Belgian|Dutch|British|American)\s+shipment"
    r"|shipment\s+\d{1,3}\b"
    r"|Transport\s*(?:Nr\.?)?\s*\d+"
    r"|Mün\.\s*Nr\.\s*\d{4,6}"
    r"|Kiste\s*Nr\.?\s*\d+)", re.I)

# a preposition leading into a destination, so we do not grab any country mention
PREP = r"(?:nach|an|to|into|in|über|via|zum|zur)"
# a name or address may sit between the preposition and the place:
# "sent to Hans W. Lange, BERLIN" -> allow up to 3 capitalised tokens + comma
NAME_BRIDGE = r"(?:[A-ZÄÖÜ][\wäöüß.-]*(?:\s+|,\s*)){0,3}?"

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

# owner mentions: same triggers plus owner-role nouns on their own
OWNER_EXTRA_RX = re.compile(
    r"Eigent(?:ü|ue)mer|Besitzer|Vorbesitzer|Voreigent(?:ü|ue)mer"
    r"|Verk(?:ä|ae)ufer|K(?:ä|ae)ufer|im Besitz", re.I)

# name-like runs: 1-4 capitalised tokens with optional particles, so
# "Max Mustermann", "van der Berg", "Kunsthandlung Weber". Beta: filtered by
# stop-words and by the place/entity lists; every hit keeps its snippet so a
# human can check it in seconds.
NAME_PART = r"(?:von|van|de|der|den|zu|zum|zur|la|le|du|an|am)"
NAME_RX = re.compile(
    r"\b(?:" + NAME_PART + r"\s+)?[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-']{1,}"
    r"(?:(?:\s+" + NAME_PART + r")?\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-']{1,}){0,3}\b")
ORG_RX = re.compile(
    r"\b[A-ZÄÖÜ][\wäöüß.&-]*(?:\s+[A-ZÄÖÜ][\wäöüß.&-]*)*\s+"
    r"(?:GmbH|AG|KG|OHG|Bankverein|Bankhaus|Bank|Gesellschaft|Verband|Kasse"
    r"|Aktiengesellschaft|Kommanditgesellschaft)\b", re.I)
NAME_STOP = {
    "Betreff", "Betr", "Anlage", "Anlagen", "Blatt", "Blattzahl", "Aktenzeichen",
    "Sehr", "Werte", "Mit", "Freundlichen", "Grüßen", "Gruss", "Gruß",
    "Herr", "Frau", "Der", "Die", "Das", "Im", "In", "Bei", "Nach", "Es", "Sie",
    "Wir", "Hiermit", "Folgende", "Obige", "Nr", "Bd", "Soweit", "Hier",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
    "Januar", "Februar", "März", "Juni", "Juli", "Oktober", "Dezember",
    # form/header words and common nouns that turn up near ownership wording
    "Allg", "Allgemeine", "Inland", "Ausland", "Standpunkt", "Antrag",
    "Anspruch", "Ansprüche", "Durchschlag", "Durchschläge", "Korrespondenz",
    "Rechtsanwalt", "Dr", "Prof", "Bremen", "Köln", "Düsseldorf", "Bonn",
    "Hamburg", "Berlin", "München", "Wien", "Paris", "London", "Frankfurt",
}
# longer stems: a candidate whose token starts with one of these is a common
# noun or an adjective, not a name (beta filter, snippet keeps it checkable)
NAME_STOP_STEMS = (
    "Restitutionsgeschädigt", "Restitutionsforder", "Durchschlag",
    "Korrespondenz", "Münchener", "Münchner", "Kasernenstrass", "Kasernenstraß",
    "Strass", "Straß", "Kunsthandel", "Forderung", "Ansicht", "Bezeichnung",
    "Geschäftsstell", "Postscheck", "Telefon", "Objekt",
)


def find_place_refs(text):
    """Every place and receiving-body mention on the page, with spans."""
    refs = []
    for m in PLACE_RX.finditer(text):
        p = m.group(1)
        refs.append({"kind": "place", "value": p, "country": PLACES[p],
                     "span": [m.start(), m.end()]})
    for m in ENTITY_RX.finditer(text):
        refs.append({"kind": "entity", "value": base.norm(m.group(0)),
                     "span": [m.start(), m.end()]})
    refs.sort(key=lambda r: r["span"][0])
    return refs


def _name_ok(name):
    toks = name.split()
    if len(name) < 4 or len(toks) > 5:
        return False
    if any(t in NAME_STOP for t in toks):
        return False
    if any(t.lower().startswith(stem.lower()) for t in toks
           for stem in NAME_STOP_STEMS):
        return False
    if any(len(t) == 1 for t in toks):
        return False
    if name in PLACES or name in ENTITIES:
        return False
    return True


def find_owners(text):
    """Owner mentions near ownership wording, with snippet; beta chain list."""
    owners, mentioned = [], False
    for rx in (OWNERSHIP_RX, CLAIM_HOLDER_RX, OWNER_EXTRA_RX):
        for m in rx.finditer(text):
            mentioned = True
            win_start = max(0, m.start() - 140)
            win = text[win_start:m.end() + 140]
            for nm in NAME_RX.finditer(win):
                name = base.norm(nm.group(0))
                if not _name_ok(name):
                    continue
                s = win_start + nm.start()
                e_ = win_start + nm.end()
                snip_start, snip_end = sentence_window(text, s)
                owners.append({
                    "name": name,
                    "trigger": base.norm(m.group(0)),
                    "span": [s, e_],
                    "snippet": base.norm(text[snip_start:snip_end]),
                })
            for om in ORG_RX.finditer(win):
                name = base.norm(om.group(0))
                if not _name_ok(name):
                    continue
                s = win_start + om.start()
                e_ = win_start + om.end()
                snip_start, snip_end = sentence_window(text, s)
                owners.append({
                    "name": name,
                    "trigger": base.norm(m.group(0)),
                    "span": [s, e_],
                    "snippet": base.norm(text[snip_start:snip_end]),
                })
    # dedupe, keep first occurrence order
    seen = set()
    unique = []
    for o in owners:
        key = (o["name"], tuple(o["span"]))
        if key not in seen:
            seen.add(key)
            unique.append(o)
    distinct = list(dict.fromkeys(o["name"] for o in unique))
    return {
        "mentioned": mentioned,
        "owners": unique,
        # beta: more than one distinct name near ownership wording on a page
        "chain": distinct if len(distinct) > 1 else [],
    }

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
    # dated handover without a movement verb: "5.8.1948 an Holland"
    dated_rx = re.compile(
        r"\b\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}\s+(?:an|nach|to)\s+"
        r"(?:der\s+|den\s+|die\s+|das\s+)?(" + "|".join(
            sorted(map(re.escape, PLACES), key=len, reverse=True)) + r")\b", re.I)
    for dm in dated_rx.finditer(text):
        s, e = dm.span()
        w_start, w_end = sentence_window(text, s)
        place = dm.group(1)
        wide = text[max(0, s - 600):e + 600]
        objects = base.find_object_types(wide)
        events.append({
            "movement_family": "transfer",
            "movement_text": "dated handover -> " + base.norm(place),
            "span": [s, e],
            "destination_found": True,
            "destination_position": "dated",
            "destination_place": place,
            "destination_country": PLACES.get(place, "?"),
            "destination_entity": None,
            "shipment_ref": None,
            "objects": [{"family": o["family"], "term": o["term"], "scope": "page"}
                        for o in objects],
            "object_count": None,
            "date_raw": re.match(r"\d{1,2}\.\s?\d{1,2}\.\s?(?:19)?\d{2}",
                                 text[s:]).group(0),
            "confidence": "medium" if objects else "weak",
            "signal_kind": "physical_movement",
            "excluded": None,
            "occurrences": 1,
            "sentence": base.norm(text[w_start:w_end]),
        })
    for fam, rx in MOVEMENTS:
        for m in rx.finditer(text):
            s, e = m.span()
            w_start, w_end = sentence_window(text, s)
            window = text[w_start:w_end]
            # destination must FOLLOW the verb (within 100 chars). A place
            # mentioned before it is usually the origin, not the destination.
            after = text[e:e + 120]
            place = country = entity = batch = None
            best = None
            for pm in re.finditer(PREP + r"\s+" + NAME_BRIDGE + r"(?:der\s+|den\s+|die\s+|das\s+|the\s+)?", after, re.I):
                rest = after[pm.end():]
                mp = PLACE_RX.match(rest)
                if mp and (best is None or pm.start() < best[0]):
                    best = (pm.start(), "place", mp.group(1))
                mr = RECEIVER_RX.match(rest)
                if mr and (best is None or pm.start() < best[0]):
                    best = (pm.start(), "receiver", mr.group(1))
                me = ENTITY_RX.search(rest[:40])
                if me and (best is None or pm.start() < best[0]):
                    best = (pm.start(), "entity", me.group(1))
            dest_pos = "after_verb" if best else None
            if best:
                if best[1] == "place":
                    place = best[2]
                    country = PLACES.get(place, "?")
                elif best[1] == "receiver":
                    entity = base.norm(best[2])
                else:
                    entity = best[2]
            else:
                # German puts the destination first: "nach Jugoslawien versandt",
                # "zur Restitution nach Belgien übergeben". Look before the verb
                # inside the clause; "von/vom X" is an origin, so skip those.
                before = text[w_start:s]
                cand = None
                for pm in re.finditer(PREP + r"\s+" + NAME_BRIDGE + r"(?:der\s+|den\s+|die\s+|das\s+|the\s+)?", before, re.I):
                    lead = before[max(0, pm.start() - 8):pm.start()]
                    if re.search(r"(?:von|vom|from)\s*$", lead, re.I):
                        continue
                    rest = before[pm.end():]
                    mp = PLACE_RX.match(rest)
                    if mp:
                        cand = (mp.group(1), pm.start())
                if cand:
                    place = cand[0]
                    country = PLACES.get(place, "?")
                    dest_pos = "before_verb"
            mb = BATCH_RX.search(window)
            if mb:
                batch = base.norm(mb.group(0))

            # things that look like movement but are not a movement of objects;
            # only count as exclusion when the document/person wording sits
            # right at the movement word, not anywhere in the window
            excluded = None
            near = text[max(0, s - 40):e + 40]
            if TIME_RX.search(window):
                excluded = "time-spent"
            elif PERSON_RX.search(near):
                excluded = "person"
            elif DOCUMENT_RX.search(near):
                excluded = "documents"
            elif HISTORICAL_RX.search(near):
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
                dest_pos = None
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
                "destination_position": dest_pos,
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
                    "destination_found", "destination_position", "destination_place",
                    "destination_country", "destination_entity", "shipment_ref",
                    "confidence")})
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
    dest_pos = Counter()
    kinds = Counter()
    pages_places = 0
    pages_owners = 0
    chain_pages = 0
    with open(out_path, "w", encoding="utf-8") as out:
        for path in files:
            rec = json.load(open(path, encoding="utf-8"))
            text = rec.get("transcriptie") or ""
            events = find_events(text)
            place_refs = find_place_refs(text)
            owner_info = find_owners(text)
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
                if e.get("destination_position"):
                    dest_pos[e["destination_position"]] += 1
            if any(p["kind"] == "place" for p in place_refs):
                pages_places += 1
            if owner_info["mentioned"]:
                pages_owners += 1
            if owner_info["chain"]:
                chain_pages += 1

            out.write(json.dumps({
                "doc_id": os.path.basename(path)[:-5],
                "file": os.path.relpath(path, ROOT),
                "page_class": base.page_class(text),
                "movement_mentioned": bool(events),
                "shipments_found": any(e["destination_found"] for e in events),
                "events": events,
                "place_mentioned": any(p["kind"] == "place" for p in place_refs),
                "place_references": place_refs,
                "owner_mentioned": owner_info["mentioned"],
                "owners": owner_info["owners"],
                "ownership_chain_beta": owner_info["chain"],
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
        print("destination capture position:", dict(dest_pos))
        print("destinations:", dest_places.most_common(12))
        print(f"pages with a place mention: {pages_places}   "
              f"with an owner mention: {pages_owners}   "
              f"with a beta ownership chain: {chain_pages}")
    print(f"wrote {out_path} (rules {RULES_VERSION})")


if __name__ == "__main__":
    main()
