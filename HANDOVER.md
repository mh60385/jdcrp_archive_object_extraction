# Handover — state of the B 323 object-reference work

Last updated: 2026-12-01. Rules version in the output files: `2026-12-01.c`.

## Where things stand

Two derived layers exist, both built from the archive and both rebuildable. The
archive in `B323/` is read-only for every script; nothing has been written into it.

| File | What it is |
|---|---|
| `b323_objectid.py` | page class, object reference numbers, object-type keywords |
| `b323_shipments.py` | movement signals: physical movement and change of hands |
| `b323_validate.py` | builds and scores the 50-page hand-check sheet |
| `b323_check.py` | 25 end-to-end integrity checks; changes nothing |
| `derived/object_refs_2026-12-01.jsonl` | 834 records, one per document |
| `derived/shipments_2026-12-01.jsonl` | 834 records, signals nested per page |
| `derived/validation_sample_2026-12-01.tsv` | 50 pages, blank columns for a human read |
| `derived/validation_sample_2026-12-01_draft-read.tsv` | same 50 pages, my draft read — not a human check |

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

1. **German word order breaks destination capture.** The destination must currently
   follow the verb, but German puts the phrase first: "nach Jugoslawien versandt",
   "zur Restitution nach Belgien übergeben". Six of fifteen sampled pages name a
   destination the rules miss. Fix: also look before the verb within the clause.
2. **Place list gaps.** Yugoslavia, and English spellings generally. Munich was
   added and fixed a real error ("Art Collecting Point, Munich" resolved to France).
3. **Destination precision is about 70%**, measured on the draft read of 50 pages.
   Do not report the destination field as fact until item 1 is fixed and a human
   has checked the sheet.
4. **The hand check has not been done.** The numbers above come from my own read of
   the 50 pages, which is a smoke test, not the defensible measurement. Fill
   `validation_sample_2026-12-01.tsv` and run `python3 b323_validate.py --score`.
5. **Say plainly that the patterns were AI-drafted** if jdcrp asks about method, and
   that the delivered tool is offline, deterministic and hand-corrected. Sample page
   text did pass through a hosted assistant during development.

## How to rebuild everything

```
python3 b323_objectid.py      # object layer
python3 b323_shipments.py     # movement layer
python3 b323_validate.py      # rebuild the 50-page sheet
python3 b323_check.py         # 25 integrity checks, expect all PASS
```

Reruns are byte-identical: same archive in, same file out. Deleting `derived/` is
safe; the next run recreates it.
