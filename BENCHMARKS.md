# Benchmark log — model passes vs agent recon (50-page sample, 79 events)

Reference for every model number below: `derived/recon_agent_2026-12-01.jsonl`
(the CLI agent's page-level read with evidence quotes). Evidence = model quote
verified against source text, fuzzy threshold 0.85 (Python check).

## Page-level runs (old prompt: rule-list style, no destination examples)

| model | temp | movement | destination | owner | evidence | file |
|---|---|---|---|---|---|---|
| gemma4-e2b-instruct | 0 | 90% | 26% | 82% | 50/50 | `model_pass_2026-12-01.jsonl` (page-level, pre-refactor) |
| granite-4.1-3b-instruct | 0 | 68% | 42% | 80% | 50/50 | `model_pass_granite-4.1-3b-instruct_2026-12-01.jsonl` (page-level, pre-refactor) |

Rules `.e` on the same pages: movement 90%, destination 54% (exact list),
place 96%, owner 52%.

Note: page-level runs over-list destinations (every place near a movement)
and the old prompt lost schema adherence once (gemma answered prose in boolean
fields — fixed with a worked JSON example).

## Passage-level runs (new prompt: art-historian role, destination semantics
## with worked examples, temp 0.3, one call per rule event's sentence)

| model | temp | destination stated/not | owner stated/not | evidence |
|---|---|---|---|---|
| gemma4-e2b-instruct | 0.3 | 49% | 25% (granularity artifact) | 79/79 |

## Two-stage (passage first, full-page fallback for events without destination)

| model | temp | destination | owner | evidence |
|---|---|---|---|---|
| gemma4-e2b-instruct | 0.3 | 82% | 49% | 79/79 |

Fallback filled 42 of 47 re-asks. Known noise: loose receivers as destinations
("dem deutschen Handel") — flagged, not accepted. Owner at passage level is
compared against a page-level recon judgment; needs a page-level owner
baseline before the number is defensible.

## Full standard set (passage-level, new prompt, temp 0.3, vs agent recon)

### String-level destination F1 (the honest metric)

A stated destination counts as a true positive only when it matches the
reference destinations (fuzzy >= 0.85). Everything else is a wrong destination.

| model | params | P | R | F1 | TP | wrong-dest | missed |
|---|---|---|---|---|---|---|---|
| gemma4-e2b-instruct | 2B | 0.47 | 0.28 | **0.35** | 15 | 17 | 38 |
| granite-4.1-3b-instruct | 3B | 0.67 | 0.19 | 0.30 | 12 | 6 | 51 |
| llama-3.2-1b-instruct | 1B | 0.29 | 1.00 | 0.45 | 19 | 46 | 0 |
| qwen3.5-0.8b-instruct | 0.8B | 0.30 | 1.00 | 0.46 | 23 | 54 | 0 |
| rules `.e` (per event) | — | 0.65 | 0.42 | **0.51** | 24 | 13 | 33 |
| CLI agent (reference) | — | 1.00 | 1.00 | 1.00 | — | — | — |

Binary stated/not F1 (deceptive for always-yes models, kept for the record):
llama 0.92, qwen 0.93, gemma 0.60, granite 0.40.

### Read of the numbers

- The tiny models' "excellence" (binary F1 0.92/0.93) collapses under string
  scoring: llama states a correct destination on only 19 of 65 stated (P=0.29),
  qwen 23 of 77 (P=0.30). They cannot decline, so they guess — 46 and 54 wrong
  destinations respectively. For a provenance archive, a wrong destination is
  worse than a missing one; these two are disqualified.
- gemma and granite are conservative (high P, low R): when they state a
  destination it is usually right (P 0.47-0.67), but they miss most (R 0.19-0.28)
  because the passage alone often does not carry the destination.
- Rules `.e` remain the best single extractor (F1 0.51, P 0.65) — and every hit
  is auditable to a source span.
- Best measured combination: rules for the formulaic hits + gemma passage+page
  fallback as a recall layer, every model claim carrying a verified quote, all
  of it gated by the human check before anything is reported as fact.

### Caveats

- The reference is the CLI agent's page-level read; a human hand-check of the
  50-page sheet is the only externally defensible measurement and is still
  pending (out of scope for this POC by agreement).
- Evidence-quote verification (0.85 fuzzy) is a low bar for models that copy
  the passage; it catches invented or paraphrased quotes, not wrong judgments
  with real quotes.

## Three-stage harness (rules -> judge -> reader), gemma, temp 0.3 (added 2026-12-02)

Stages measured separately against the agent recon:

| stage | result |
|---|---|
| 1 RULES pool | 784 candidates (384 destination, 400 owner); reference destinations found in pool: 29/40 (recall 72%) |
| 2 JUDGE alone | yes-bias: 267 yes verdicts, only 25% matched reference |
| 2 JUDGE + mechanical gate | 200 accepted (26%); destinations: P 53% (40/75) — pilot pages 100%, full sample lower |
| 3 READER ungated | stated destinations on 39/42 residue events, mostly not matching reference — F1 sink |
| combined (deduped, reader gated) | P 0.42, R 0.53, **F1 0.47** |

Verdict: the mechanical gate (quote must contain destination-prep + candidate,
no origin-prep) is what makes the judge usable — it took precision from 25%
to 53% on the full sample. But the full loop as wired does not yet beat the
old two-stage gemma pass (F1 0.61) or even rules alone (0.51): the judge
quotes sentences containing the candidate without checking the candidate's
role, and the reader over-reports. Next steps if continued: per-event (not
per-page) candidate judging, judge prompt retrained on the gate's own
rejections, and dedupe/direction checks moved before the judge so the model
only sees pre-filtered candidates.
