# Harnesses developed — what exists and how it is tested

Last updated: 2026-12-04. Companion to `HANDOVER.md` (which is the session log);
this file describes the artifacts, not the history.

## 1. The extraction harness (`harness/`, the production pipeline)

One engine, one LLM slot, config-driven. Everything archive-specific lives in
`config/<archive>/` as data; the code in `harness/` contains no archive words.

| module | what it is |
|---|---|
| `harness/engine.py` | Deterministic one-pass page reader: OCR repair with an index map (spans still point at the original page), object IDs, movement events, destinations, owners. Every claim carries a span + verbatim sentence. |
| `harness/audit.py` | Independent audit: shares no code with the engine (own normaliser, fuzzy matcher, span math), re-reads the archive and re-verifies every claim, including LLM sidecar quotes. |
| `harness/llm_slot.py` | The single LLM call point. Triggers only on pages with an object ID + movement word + no regex destination. Acceptance gate is regex, not the model: quoted sentence must exist on the page and carry the destination after a destination preposition. Answers go to a sidecar file, never over the rules. |
| `harness/segment.py` | Structural page segmentation (multi-document pages cut at folder markers, datelines, letter headers). No archive words; spans returned in original page coordinates. |
| `harness/reader.py` | Phase-2 reader ("the model reads, the code checks"): list-free two-pass model reading (pass A mentions with quotes, pass B changes by reference number only, kinds ownership/custody/location/claim). Deterministic gate: quote on page, refs resolve, closed schema, parked-with-reason otherwise. Sidecar output only. Supports `--model-b` for a split-model pass B. |
| `harness/eval.py` | The 50-page human sheet (`sample`) and the two-number scorer (`score`). |
| `harness/benchmark.py` | Scores claims (regex-only or regex+gated-LLM) against a labelled reference jsonl: destination-named agreement, country-level agreement, string-level P/R/F1. |
| `harness/config.py`, `harness/textutil.py`, `harness/cli.py` | Per-archive config loading, OCR/fuzzy text utilities, CLI with the commands `extract / audit / sample / score / llm / read / check`. |

CLI surface: `python3 -m harness extract|audit|sample|score|llm|read|check
--archive b323 --run <date>` plus `benchmark`. `check` proves the archive is
untouched and reruns are byte-identical.

## 2. Experiment harnesses (`experiments/`, kept for the record, used by nothing)

- `experiments/rag_search/` — retrieval prototype (embeddings + FTS + reranker +
  FastAPI server + 30-query benchmark). A way to *find* pages, not extract.
- `experiments/model_passes/` — old model experiments: passage-level pass,
  two-stage with fallback, three-stage rules→judge→reader harness. Numbers in
  `BENCHMARKS.md`. The surviving conclusions (constrain input, demand a verbatim
  quote, regex gate decides, sidecar storage) are built into `harness/llm_slot.py`.

## 3. Tests done

There is no automated unit-test suite (no pytest); every test so far is a run
plus a scorer, and the results are logged in `HANDOVER.md` /
`experiments/model_passes/BENCHMARKS.md`:

| test | how | result |
|---|---|---|
| Integrity / determinism | `python3 -m harness check` | archive untouched, rerun byte-identical, audit 834/834 clean |
| Rules vs 50-page labelled reference | `python3 -m harness benchmark` | regex-only string F1 0.44-0.51 (depending on reference); +gated small LLMs do not beat regex, never accept an unverified destination (gate held: 0 wrong accepts) |
| Gated LLM slot, 4 small models | benchmark sidecars `claims_..._llm_<model>.jsonl` | qwen0.8b 0/62 accepted (12 quotes did not exist on the page), gemma2b/granite3b 3 each, ministral3b 1; F1 unchanged |
| Phase-2 reader A/B (thinking off/on), 10 pages / 17 segments | `derived/score_ab10.py` vs `manual_reference_10page_2026-12-03.jsonl` | thinking ON: 17/17 pass-A JSON ok, 6 accepted vs 3, at ~3x time; name-in-quote gate parks correct restitutions on surface-form mismatch |
| Model comparison, same 10 pages | `score_ab10.py` over 8 runs | gemma4 reasoning-on best single config; mistral-off best non-thinking change-finder; only error type is JSON truncation at the 900-token cap |
| Cross-lingual RAG retrieval | `experiments/rag_search/b323_xling_test.py` (manual script) | EN/DE/FR query overlap measured via Jaccard; experiment only |

## 4. Test gaps — what is missing

1. **No unit tests for the harness modules.** The engine's destination grammar
   (gap rule, verb-final preposition, "in"-only-with-receiver, entity aliases as
   destinations — the uncommitted 2026-12-04 fixes), the segmenter's cut rules,
   the reader's gate, and the audit's fuzzy verification are all exercised only
   end-to-end via `check`/`benchmark`. A small pytest file with 10-20 fixture
   sentences per module would pin the grammar rules.
2. **The 50-page human sheet is still blank** (`derived/sheet_b323_*.tsv`).
   It is the only externally defensible score; every model number above rests on
   an unverified reference (the CLI agent recon, 10 of 40 labels not verbatim).
3. **The uncommitted engine fixes (2026-12-04) have no before/after benchmark
   run yet** — re-run extract/audit/check/benchmark on the /50 to quantify them.
4. **No regression corpus for the reader gate** — parked-vs-accepted decisions
   are only inspected by eye in the sidecars; a tiny labelled set of
   parked items (correct vs wrong reason) would make the gate measurable.
