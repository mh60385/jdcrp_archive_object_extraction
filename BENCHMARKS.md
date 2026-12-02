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

## To run (same harness, new prompt, temp 0.3)

- granite-4.1-3b-instruct: passage + fallback
- llama-3.2-1b-instruct: passage + fallback
- qwen3.5-0.8b-instruct: passage + fallback
- CLI agent as the harness model: per-event judgments in the same JSON schema
  (`recon_agent_events_2026-12-01.jsonl`) — the full standard set.
