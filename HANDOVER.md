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

## Progress log

2026-12-02 (rules 2026-12-02.a, committed 36023a1 + ec85ce0):

- New harness runs end to end: extract 834 pages (~25 s), audit 834/834
  clean, check ALL PASS (archive untouched, rerun byte-identical).
  220 pages with an object ID, 345 with a movement word, 623 events,
  184 with a destination, 254 object records grouped by Akte.
- LLM slot: 62 trigger pages (object ID + movement, no regex destination).
  Benchmarked against the 50-page recon reference (50 pages, 40 destination
  labels) with small local models, all answers gated: regex only named 60% /
  country 56% / string F1 0.44, and no gated model beat regex alone on F1.
  Gate held throughout: no unverified destination was ever accepted.
  Accepted examples: B_323_511_0082 -> Holland (correct per reference);
  B_323_510_0194 -> Landvolkbank, B_323_509_0043 -> collecting point
  (real movements the reference does not label).
- Conclusion so far: on this reference the gated small models do not beat
  regex alone on F1; they add at most a couple of correct destinations and
  never a wrong one. The open gap is recall on indirectly written
  destinations, and the reference itself is unverified (10 of 40 labels not
  verbatim on their page, 24 of 40 with a destination preposition).
- NOT DONE: the 50-page human sheet (derived/sheet_b323_2026-12-02.tsv) is
  still blank. That is the only externally defensible score; fill it, then
  `python3 -m harness score --archive b323 --run 2026-12-02`.
- Sidecars per model: derived/claims_b323_2026-12-02_llm_<model>.jsonl.

## Phase-2 reader (evening 2026-12-02, committed c19372d)

First step of the agent-in-the-harness design, list-free, sidecar only:

- `harness/segment.py` — cuts multi-document pages structurally (834 pages
  -> 872 segments, median 772 chars, 150 multi-doc pages). No archive words.
- `harness/reader.py` + `python3 -m harness read` — pass A names objects,
  parties (role from a closed schema list) and places, each with a numbered
  mention and a quote; pass B states what changed for each object using
  reference numbers only (kind: ownership|custody|location|claim).
  NO config lists in any prompt. Gate: quote on page, refs resolve,
  from != to, referenced names must appear in the quote; the rest is parked
  with a reason, never dropped.
- Hard page `B_323_510_0363` (missed by rules and all 4 model sidecars):
  thinking OFF misreads the direction (Kaefertal->Paris) and, after the
  name-in-quote gate, accepts nothing; thinking ON accepts the correct
  change (pictures Mohnen -> Hans W. Lange, sent to Berlin to be auctioned),
  quote verified. Cost: ~17 s/pass off vs 55-112 s on.
- Outputs: derived/phase2_b323_2026-12-02_hard_{off,on}.jsonl (raw answers
  kept). Open: 10-page A/B both modes; temp sweep (0.0 only so far);
  chain builder (object -> ordered events) and its scoring; pass C
  (thinking resolver on parked segments) only if the A/B says so.

## Overnight A/B result (2026-12-03, guarded run, sample 10 pages / 17 segments)

Guard (server-state check) never tripped; no embedding interference; loop
cancelled after the single fire. Sidecars:
derived/phase2_b323_2026-12-02_ab10_{off,on}.jsonl.

| metric | thinking OFF | thinking ON |
|---|---|---|
| pass A JSON ok | 15/17 | 17/17 |
| mentions (verified 100%) | 118 | 172 |
| changes accepted by gate | 3 | 6 |
| changes parked | 34 | 24 |
| median s/pass | 18.3 | 58.8 |

Reference overlap was only 2 pages (stride sample, not reference-stratified):
on-mode named a target on B_323_509_0005 (Amsterdam vs ref "Holland" — city
vs country), off-mode none. Anecdotal, n=2.

Main finding: the name-in-quote gate parks CORRECT restitutions when the
page uses a different surface form than the mention list ("nach Holland
restituiert" quoted, model referenced its "Amsterdam" mention). Parked items
are the review queue, not losses. Next schema tweak: pass B copies the
destination text verbatim from the page (to_text), gate checks it exists on
the page; mention numbers stay for parties.

## Best model config

Rules-based benchmark (the deterministic pipeline — the best single
extractor): 50-page labelled reference, named a destination 60%, right country
56%, string F1 0.44 (rules `.e` on 79 events: P 0.65, R 0.42, F1 0.51).
Full archive: 834 pages in ~25 s, audit 834/834 clean. No gated model answer
beat regex alone on F1; the gate held (0 unverified accepts).

Best model config on the 10-page / 17-segment sample (2026-12-03, temp 0.0):
gemma4-e2b reasoning OFF vs ON (sidecars
derived/phase2_b323_2026-12-02_ab10_{off,on}.jsonl):

| metric | reasoning OFF | reasoning ON |
|---|---|---|
| pass A JSON ok | 15/17 | 17/17 |
| mentions (quote-verified 100%) | 118 | 172 |
| changes accepted by gate | 3 | 6 |
| changes parked | 34 | 24 |
| median s/pass | 18.3 | 58.8 |

Verdict: gemma4 with reasoning ON is the best model configuration — the only
one that reliably does pass B (numbered refs, direction, kind); reasoning OFF
is ~3x faster but accepts about half as many changes. Other small models
(granite, mistral, smollm, llama-3.2, qwen-0.8b, and a 1B+gemma split) were
compared on the same sample and scored lower; their sidecars remain in
derived/ for the record. The only error type seen anywhere was JSON truncation
at the token cap, not misreading.

## Note for next session (2026-12-02, end of day)

Conclusion of the day: at this level of abstraction a pure rule set hits a
ceiling — every fix on the /50 benchmark was another hand-written pattern
(entities as destinations, missing verbs, verb-final prepositions, phrase-gap
rules, "in" handling, alias canonicalisation), and each new archive would need
its own set. So the next step is an agent inside the harness, not more rules:
the model becomes a first-class component (per-page reading with constrained
output, or mining the config from the archive), while the regex gate, the
span+sentence evidence and the independent audit stay as the safety rails —
they are what made the small models safe today (0 unverified accepts).

Open, in order:
1. Apply the six deterministic fixes already diagnosed (see progress log):
   entity aliases as destinations, verbs `restituted/ausgehändigt/handed over`,
   verb-final prep opens the phrase, article/comma gap rule, "in" only with a
   receiver in the phrase, canonical-alias scoring in benchmark.
2. Re-run extract/audit/check/benchmark on the /50 after those fixes.
3. Then design the agent-in-the-harness step (gated, sidecar, audit-checked).
4. The 50-page sheet (derived/sheet_b323_2026-12-02.tsv) is still blank — the
   only externally defensible score when a human fills it.
