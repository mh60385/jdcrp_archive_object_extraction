#!/usr/bin/env python3
"""Independent audit pass over the derived layers.

A separate process on purpose: it imports nothing from the extraction
scripts. It re-reads the archive and re-checks every claim the layers make.
A claim passes when the recorded snippet exists in the source page text to a
similarity threshold (whitespace-collapsed fuzzy match, not exact substring,
because OCR text and normalisation drift). Anything that fails is flagged in
the audit output with its score and reason, so the extraction can drop it.

Usage:
  python3 b323_audit.py                  # audit both layers
  python3 b323_audit.py --threshold 0.9  # stricter snippet match
"""

import argparse
import difflib
import glob
import json
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.abspath(__file__))
RUN_DATE = "2026-12-01"

PAGE_CLASSES = {"front_page", "stub", "empty", "content"}
CONFIDENCES = {"strong", "medium", "weak"}
SIGNAL_KINDS = {"physical_movement", "ownership_change"}
OBJECT_KEYS = {"doc_id", "file", "page_class", "pattern_found", "raw_object_text",
               "passages", "object_types", "ocr", "source", "schema_version",
               "rules_version", "date_run"}
SHIPMENT_KEYS = {"doc_id", "file", "page_class", "movement_mentioned",
                 "shipments_found", "events", "place_mentioned",
                 "place_references", "owner_mentioned", "owners",
                 "ownership_chain_beta", "source", "schema_version",
                 "rules_version", "date_run"}


def norm(text):
    """Same normalisation the extraction uses: collapse whitespace."""
    return re.sub(r"\s+", " ", text).strip()


def partial_ratio(needle, haystack):
    """Share of `needle`'s characters that a matching block in `haystack`
    covers. 1.0 means the whole snippet is in the text."""
    if not needle:
        return 1.0
    if needle in haystack:
        return 1.0
    matcher = difflib.SequenceMatcher(None, needle, haystack, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return matched / len(needle)


class Audit:
    def __init__(self, threshold):
        self.threshold = threshold

    def check(self, failures, name, ok, score=None, detail=""):
        if not ok:
            failures.append({"check": name, "score": score, "detail": detail})
        return ok

    def snippet_in_text(self, failures, name, snippet, source, where):
        """Does the snippet exist in the source text, to the threshold?"""
        snip, hay = norm(snippet), norm(source)
        score = partial_ratio(snip, hay)
        self.check(failures, name, score >= self.threshold, round(score, 3), where)
        return score

    def audit_event(self, text, rec, ev, failures):
        s, e = ev.get("span", [-1, -1])
        in_bounds = 0 <= s <= e <= len(text)
        self.check(failures, "span in bounds", in_bounds, None, rec["doc_id"])
        if not in_bounds:
            return
        if ev.get("destination_position") == "dated":
            # dated handover: the span covers "5.8.1948 an Holland", the
            # destination place must be inside it
            self.snippet_in_text(failures, "dated handover place in span",
                                 ev["destination_place"], text[s:e],
                                 rec["doc_id"])
        else:
            self.snippet_in_text(failures, "movement word matches source",
                                 ev["movement_text"], text[s:e], rec["doc_id"])
        # the recorded sentence must exist in the page text to the threshold
        window = text[max(0, s - 320):min(len(text), e + 320)]
        self.snippet_in_text(failures, "sentence exists in page",
                             ev["sentence"], window, rec["doc_id"])
        if ev["destination_place"]:
            near = text[max(0, s - 300):min(len(text), e + 300)]
            self.snippet_in_text(failures, "destination place near event",
                                 ev["destination_place"], near, rec["doc_id"])
        self.check(failures, "destination flag consistent",
                   ev["destination_found"] == bool(ev["destination_place"]
                                                   or ev["destination_entity"]
                                                   or ev["shipment_ref"]),
                   None, rec["doc_id"])
        self.check(failures, "confidence valid",
                   ev["confidence"] in CONFIDENCES, None, rec["doc_id"])
        self.check(failures, "signal kind valid",
                   ev["signal_kind"] in SIGNAL_KINDS, None, rec["doc_id"])
        self.check(failures, "disposal is ownership change",
                   not (ev["movement_family"] == "disposal"
                        and ev["signal_kind"] != "ownership_change"),
                   None, rec["doc_id"])
        if ev.get("destination_position") not in (None, "after_verb", "before_verb",
                                                  "dated"):
            self.check(failures, "destination position valid", False, None,
                       rec["doc_id"])

    def audit_object_record(self, text, rec, failures):
        self.check(failures, "keys known",
                   set(rec) <= OBJECT_KEYS, None,
                   str(sorted(set(rec) - OBJECT_KEYS)))
        self.check(failures, "page class valid",
                   rec["page_class"] in PAGE_CLASSES, None, rec["doc_id"])
        self.check(failures, "bool fields are bool",
                   isinstance(rec["pattern_found"], bool), None, rec["doc_id"])
        for p in rec["passages"]:
            s, e = p["char_start"], p["char_end"]
            if not self.check(failures, "passage span in bounds",
                              0 <= s <= e <= len(text), None, rec["doc_id"]):
                continue
            self.snippet_in_text(failures, "passage exists in page",
                                 p["passage_text"], text[s:e], rec["doc_id"])
            for h in p["hits"]:
                hs, he = h["span"]
                if self.check(failures, "hit span in bounds",
                              0 <= hs <= he <= len(text), None, rec["doc_id"]):
                    self.snippet_in_text(failures, "reference hit matches source",
                                         h["text"], text[hs:he], rec["doc_id"])
        for m in rec["object_types"]["mentions"]:
            ms, me = m["span"]
            if self.check(failures, "object term span in bounds",
                          0 <= ms <= me <= len(text), None, rec["doc_id"]):
                self.snippet_in_text(failures, "object term matches source",
                                     m["term"], text[ms:me], rec["doc_id"])

    def audit_shipment_record(self, text, rec, failures):
        self.check(failures, "keys known",
                   set(rec) <= SHIPMENT_KEYS, None,
                   str(sorted(set(rec) - SHIPMENT_KEYS)))
        self.check(failures, "page class valid",
                   rec["page_class"] in PAGE_CLASSES, None, rec["doc_id"])
        self.check(failures, "bool fields are bool",
                   all(isinstance(rec[k], bool) for k in
                       ("movement_mentioned", "shipments_found",
                        "place_mentioned", "owner_mentioned")),
                   None, rec["doc_id"])
        self.check(failures, "movement flag matches events",
                   rec["movement_mentioned"] == bool(rec["events"]),
                   None, rec["doc_id"])
        for pr in rec["place_references"]:
            s, e = pr["span"]
            if self.check(failures, "place reference span in bounds",
                          0 <= s <= e <= len(text), None, rec["doc_id"]):
                self.snippet_in_text(failures, "place reference matches source",
                                     pr["value"], text[s:e], rec["doc_id"])
        for o in rec["owners"]:
            s, e = o["span"]
            if self.check(failures, "owner span in bounds",
                          0 <= s <= e <= len(text), None, rec["doc_id"]):
                self.snippet_in_text(failures, "owner name matches source",
                                     o["name"], text[s:e], rec["doc_id"])
                self.snippet_in_text(failures, "owner snippet exists in page",
                                     o["snippet"], text, rec["doc_id"])
        names = [o["name"] for o in rec["owners"]]
        chain = rec["ownership_chain_beta"]
        # the extractor only emits a chain when 2+ distinct names share a page
        expected = list(dict.fromkeys(names)) if len(set(names)) > 1 else []
        self.check(failures, "chain is the distinct owner names",
                   chain == expected, None, rec["doc_id"])
        for ev in rec["events"]:
            self.audit_event(text, rec, ev, failures)

    def audit(self, records, layer, texts, failures_by_doc):
        for rec in records:
            failures = []
            path = os.path.join(ROOT, rec["file"])
            text = texts.get(rec["doc_id"])
            self.check(failures, "source file exists",
                       os.path.exists(path), None, rec["file"])
            self.check(failures, "source file found in archive",
                       text is not None, None, rec["doc_id"])
            if text is not None:
                if layer == "objects":
                    self.audit_object_record(text, rec, failures)
                else:
                    self.audit_shipment_record(text, rec, failures)
            if failures:
                failures_by_doc.setdefault(rec["doc_id"], []).extend(
                    [{"layer": layer, **f} for f in failures])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=0.85,
                    help="minimum snippet similarity to pass (default 0.85)")
    args = ap.parse_args()

    texts = {}
    for path in sorted(glob.glob(os.path.join(ROOT, "B323", "B_323_*", "B_323_*.json"))):
        rec = json.load(open(path, encoding="utf-8"))
        texts[os.path.basename(path)[:-5]] = rec.get("transcriptie") or ""

    audit = Audit(args.threshold)
    failures_by_doc = {}
    layers = {}
    for name in ("object_refs", "shipments"):
        path = os.path.join(ROOT, "derived", f"{name}_{RUN_DATE}.jsonl")
        layers[name] = [json.loads(line) for line in open(path, encoding="utf-8")]

    audit.audit(layers["object_refs"], "objects", texts, failures_by_doc)
    audit.audit(layers["shipments"], "shipments", texts, failures_by_doc)

    out_path = os.path.join(ROOT, "derived", f"audit_{RUN_DATE}.jsonl")
    with open(out_path, "w", encoding="utf-8") as out:
        for doc_id in sorted(set(list(texts) + list(failures_by_doc))):
            failures = failures_by_doc.get(doc_id, [])
            out.write(json.dumps({
                "doc_id": doc_id,
                "passed": not failures,
                "failures": failures,
                "audit_threshold": args.threshold,
                "date_run": RUN_DATE,
            }, ensure_ascii=False) + "\n")

    checked = Counter()
    for doc_id, fails in failures_by_doc.items():
        for f in fails:
            checked[f["check"]] += 1
    total = len(texts)
    bad = len(failures_by_doc)
    print(f"audited {total} documents at threshold {args.threshold}")
    print(f"{total - bad} passed clean, {bad} with findings -> {out_path}")
    for name, count in checked.most_common():
        print(f"  {count:5d}  {name}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
