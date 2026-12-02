# Handover — state of the B 323 object-reference work

Last updated: 2026-12-01. Rules version in the output files: `2026-12-01.d`.

## Where things stand

Two derived layers exist, both built from the archive and both rebuildable. The
archive in `B323/` is read-only for every script; nothing has been written into it.

| File | What it is |
|---|---|
| `b323_objectid.py` | page class, object reference numbers, object-type keywords |
| `b323_shipments.py` | movement signals, place mentions, owner mentions, beta ownership chain |
| `b323_validate.py` | builds and scores the 50-page hand-check sheet |
| `b323_check.py` | 25 end-to-end integrity checks; changes nothing |
| `b323_audit.py` | independent audit pass; verifies every snippet against the archive text with a fuzzy threshold, flags failures |
| `derived/object_refs_2026-12-01.jsonl` | 834 records, one per document |
| `derived/shipments_2026-12-01.jsonl` | 834 records, signals + places + owners nested per page |
| `derived/audit_2026-12-01.jsonl` | one audit verdict per document; failures carry check name and score |
| `derived/validation_sample_2026-12-01.tsv` | 50 pages, blank columns for a human read |
| `derived/validation_sample_2026-12-01_draft-read.tsv` | 50 pages against rules .c — stale for the new destination fields |

## Numbers

Archive: 836 json files = 834 document records + 2 cost reports
(`gemini_kostenrapport.json`, one in 509 and one in 510).

Page classes: content 591, stub 192, empty 45, front_page 6.

| File | Pages | With a signal | Signals | Physical | Ownership | With destination |
|---|---|---|---|---|---|---|
| B_323_509 | 70 | 19 | 41 | 36 | 5 | 4 |
| B_323_510 | 348 | 106 | 163 | 119 | 44 | 17 |
| B_323_511 | 416 | 113 | 189 | 156 | 33 | 12 |
| Total | 834 | 238 | 393 | 311 | 82 | 33 |

Object layer: reference numbers on 221 pages, object-type words on 326 pages.

Shipment layer, rules `2026-12-01.d`: movement on 238 pages (393 events);
destination captured on 59 pages (74 events: 34 after the verb, 40 before it);
place mention on 500 pages; owner mention on 262 pages; beta ownership chain
(more than one distinct name) on 260 pages. Destination capture is deliberately
conservative; owner names are a beta field — noisy by design, every hit keeps
its snippet for a seconds-long human check. The audit pass
(`b323_audit.py --threshold 0.85`) currently passes all 834 documents and was
negative-tested: corrupted and invented snippets fail at scores near 0.23.

## What changed in rules .d

1. **Pre-verbal destinations captured.** German puts the destination before the
   verb ("zur Restitution nach Belgien übergeben"); the rules now also look
   before the verb inside the clause, skipping "von/vom X" origins. Each event
   records `destination_position` (`after_verb` / `before_verb`).
2. **`place_mentioned` + `place_references`** per page, every place and
   receiving-body mention with span and country mapping.
3. **`owner_mentioned` + `owners` + `ownership_chain_beta`.** Names near
   ownership wording, filtered by stop-lists; the chain lists the distinct
   names when more than one shares a page. Beta: expect noise, that is what
   the snippets and the human check are for.
4. **Yugoslavia** added to the place list (a known gap).
5. **The audit pass exists** and is independent: it imports nothing from the
   extraction scripts, re-reads the archive, and scores every snippet against
   the page text with a similarity threshold instead of exact substring match.
   Failures are flagged in `derived/audit_<date>.jsonl` for the extraction to
   drop; nothing is silently deleted.

## Decisions taken

1. **JSON is the source, .txt is dropped.** The .txt files carry the same OCR text
   with a broken header (`\n` stored as literal characters) and no metadata; 45 of
   them contain nothing but the header. JSON parses cleanly and holds the
   confidence, model, timestamp and the path back to the scan.
2. **Derived data lives in its own layer**, never inside the archive records. The
   archive must stay as delivered so it can be trusted as evidence.
3. **Rules, not a model, do the work.** The patterns were drafted with AI help and
   then corrected by hand against real pages; no model runs at execution time. The
   rules version string is stamped in every output.
4. **A change of hands counts as a signal** alongside physical movement, recorded
   as `signal_kind`: `physical_movement` or `ownership_change`.
5. **A model is a "later" option only** — see `FUTURE_WORK.md`.

## Open items, in order of importance

1. **Destination precision is measured only on the .c rules.** The draft read
   found about 70% precision; .d adds pre-verbal capture, which is unmeasured
   until a human checks the sheet. The 50-page sheet was rebuilt for .d; the
   old draft-read no longer matches it.
2. **The hand check has not been done** (out of scope for this POC, agreed).
   Fill `validation_sample_2026-12-01.tsv` and run `python3 b323_validate.py --score`.
3. **Owner names are beta.** The stop-lists catch header words, addresses and
   common nouns, but form words and OCR fragments still slip through. The
   snippet on every hit is the check.
4. **Say plainly that the patterns were AI-drafted** if jdcrp asks about method, and
   that the delivered tool is offline, deterministic and hand-corrected. Sample page
   text did pass through a hosted assistant during development.

## How to rebuild everything

```
python3 b323_objectid.py      # object layer
python3 b323_shipments.py     # movement + place + owner layer
python3 b323_validate.py      # rebuild the 50-page sheet
python3 b323_check.py         # 25 integrity checks, expect all PASS
python3 b323_audit.py         # independent audit, expect all 834 PASS
```

Reruns are byte-identical: same archive in, same file out. Deleting `derived/` is
safe; the next run recreates it. The work is under git since the .c baseline;
rules changes are one commit each, so every rules version stays diffable.
