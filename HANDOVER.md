# B 323 extraction harness — one page of truth

Last updated: 2026-12-02. Config version: `config/b323` (rules 2026-12-02.a).

## What this does, in one paragraph

Each of the 834 archive pages is read once by a deterministic program that
finds the object IDs, the object words, the movement words, the destinations
and the owners, and writes one line per page. Every claim carries the exact
sentence it came from, so any person can check it in seconds. A separate,
independent audit program re-reads the archive and confirms every claim.
A small local LLM is called only on pages that have an object ID and a
movement but no destination found by the rules — and its answer is accepted
only if the sentence it quotes passes the same preposition rule the program
uses. To know whether any of this is right, a person fills in a 50-page sheet
and the harness prints two numbers.

## The flow

```
B323/ (read-only archive, never written)
   │  python3 -m harness extract --archive b323 --run <date>
   ▼
derived/claims_b323_<date>.jsonl     one line per page: ids, objects, events
                                     (movement + destinations + sentence), owners
derived/objects_b323_<date>.jsonl    one line per object ID across its Akte
   │  python3 -m harness audit   --archive b323 --run <date>
   ▼  (independent code, re-reads the archive, fuzzy-verifies every span)
derived/audit_b323_<date>.jsonl      834/834 pages pass
   │  python3 -m harness sample / score
   ▼
derived/sheet_b323_<date>.tsv       50 pages, blank human columns → fill by hand
   │  python3 -m harness llm --archive b323 --run <date> [--dry-run]
   ▼  (one call per trigger page, sidecar output only)
derived/claims_b323_<date>_llm.jsonl llm answers, gated, never over the rules
   │  python3 -m harness check
   ▼  archive untouched, rerun byte-identical, audit clean
```

## The rules in plain words

- A destination is a place or receiving body after `nach/an/zum/zur/to/into`
  in the same clause as a movement word — or before the verb
  (`nach Holland zurückgegeben`). `von/aus/from` is the origin, never a
  destination.
- OCR damage is repaired first (hyphenated line breaks joined, line breaks
  inside a sentence become spaces) with an index map, so spans still point at
  the original page.
- Places match case-insensitively (`BERLIN` = `Berlin`) and the place table
  carries spelling variants (`Jugoslavien` = `Jugoslawien`).
- Sale locations, archive locations, letter datelines, persons, documents and
  pre-1933 history cancel an event.
- Owners are names in the same clause as ownership wording — not every
  capitalised word on the page.

## What is archive-specific

Only `config/<archive>/`: `places.tsv`, `entities.tsv`, `verbs.tsv`,
`ids.tsv`, `object_types.tsv`, `patterns.tsv`, `grammar.json`, `layout.json`,
`owner_stopwords.txt`. The engine in `harness/` contains no archive words.
Porting to another archive = new config folder (a miner can draft it) + a
20-line layout entry; the five commands stay the same.

## Rules of the road

- The archive is read-only; all output goes to `derived/`.
- Every claim carries a span + verbatim sentence; the audit re-verifies all.
- The LLM answer lives in a sidecar file, next to the rules, never over them.
- "Not stated" is a valid LLM answer; anything without a passing quote is
  rejected and stays blank for the human.
- The patterns were AI-drafted and hand-corrected; the tool is offline and
  deterministic; reruns are byte-identical.
- The 50-page human sheet is the only externally defensible score. It is not
  filled in yet — that is the first thing to do.

## Experiments

`experiments/` (rag search prototype, old model harnesses, old outputs) is kept
for the record and used by nothing. See `experiments/README.md`.
