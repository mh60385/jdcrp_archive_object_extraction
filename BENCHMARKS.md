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

79 events on the 50-page sample. "dest/own agree" = stated-or-null agreement
against the agent's page-level judgment (granularity-limited: a passage may
rightfully name no owner the page names elsewhere). Evidence = quote verified
against the source passage at 0.85 — a low bar for models that just copy the
passage, a real bar for anything that paraphrases or invents.

| model | params | rows/errors | dest agree | own agree | evidence |
|---|---|---|---|---|---|
| gemma4-e2b-instruct | 2B | 79/0 | 49% | 25% | 79/79 |
| granite-4.1-3b-instruct | 3B | 79/0 | 34% | 19% | 79/79 |
| llama-3.2-1b-instruct | 1B | 65/14 JSON failures | 85%* | 66%* | 34/65 |
| qwen3.5-0.8b-instruct | 0.8B | 77/2 | 87%* | 83%* | 75/77 |
| CLI agent (event pass) | — | 79/0 | stated on 41 | stated on 20 | 79/79 |

*The tiny models state a destination on nearly every event (llama 65, qwen 77
of 79) and never decline — so their "agree" percentages mostly reflect the
agent also stating one, while their evidence-verification rates (llama 34/65)
expose hallucinated or mis-copied quotes. The 1B/0.8B models cannot reliably
say "not here"; that single failure mode disqualifies them for this task.

Two-stage (passage + page fallback): gemma destination 49% -> 82%.

## Verdict

- gemma4-e2b-instruct is the only small model defensible for this harness:
  it can decline, its quotes verify, and with the fallback it reaches 82%
  destination agreement.
- Rules `.e` remain the precision layer; the model adds destinations on 24%
  of rule-misses, all evidence-verified.
- The agent (CLI) pass is the reference standard; a human hand-check of the
  50-page sheet remains the only externally defensible measurement.
