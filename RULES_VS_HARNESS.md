# Rules-based pipeline vs harness (model-in-the-loop) — what each does, with numbers

Last updated: 2026-12-04. Sources: `HANDOVER.md`, `experiments/model_passes/BENCHMARKS.md`,
`derived/score_ab10.py` runs. All model numbers are gated — nothing is accepted
without a quote verified on the page.

## The two techniques side by side

| | Rules-based pipeline (`harness extract`) | Harness technique (`harness read`, phase-2 reader) |
|---|---|---|
| Who reads the page | Deterministic program: regex over config tables (places, verbs, entities, prepositions) | Small local LLM, in two passes, prompts contain no config lists |
| Who decides what is true | The program itself; every claim keeps a span + verbatim sentence | The code, not the model: a gate checks quote-on-page, refs resolve, `from != to`, closed schema |
| Output | `claims_b323_<run>.jsonl` — one line per page, auditable | `phase2_b323_<run>_<tag>.jsonl` sidecar — never over the rules output |
| Independent check | `harness audit` re-reads the archive with separate code | same audit covers sidecars; `score_ab10.py` scores against a manual reading |
| Speed | 834 pages in ~25 s | ~18 s per pass (thinking off) to ~59 s (thinking on), per segment |
| Cost per claim | none | one LLM call per segment per pass |

## Simple numbers

**Rules-based, full archive:** 834 pages extracted in ~25 s, audit 834/834
clean, rerun byte-identical. 623 movement events found, 184 with a destination,
254 object records.

**Rules-based, 50-page labelled reference** (40 destination labels, the
benchmark we know):

| extractor | named a destination | right country | string P / R / F1 |
|---|---|---|---|
| rules only | 60% | 56% | F1 0.44 (rules `.e`: P 0.65, R 0.42, **F1 0.51**, 24 right / 13 wrong / 33 missed of 79 events) |
| rules + gated qwen0.8b | — | — | F1 0.44, **0 of 62 answers accepted** (12 quotes did not exist on the page) |
| rules + gated gemma2b / granite3b / ministral3b | — | — | F1 0.43–0.44, 3 / 3 / 1 accepted |

Reading: on this reference the gated small models add at most a couple of
correct destinations and **never a wrong one** — the gate holds — but they do
not beat the rules on F1.

**Harness reader, same 10 pages / 17 segments** (vs a manual reading of those
pages, `manual_reference_10page_2026-12-03.jsonl`):

| run | pass-A JSON ok | mentions (all quote-verified) | changes accepted | parked | median s/pass |
|---|---|---|---|---|---|
| gemma4 thinking ON | 17/17 | 172 | 6 | 24 | 58.8 |
| gemma4 thinking OFF | 15/17 | 118 | 3 | 34 | 18.3 |
| mistral-3b OFF | 13/17 | 102 | **7** | — | 28.5 |
| granite-4.1-3b OFF | 14/17 | 131 | 0 | — | 20.4 |
| smollm3 OFF / ON | 15/17, 16/17 | 56 / 52 | 1 / 0 | — | 14.2 / 13.1 |
| llama-3.2-3b OFF | 14/17 | 38 | 1 | — | 7.2 |

Reading: pass A (naming things) is easy for every model; pass B (numbered
references, direction, kind) is the hard part — only gemma4 with reasoning on
does it reliably, mistral-off finds the most changes without thinking. The
only error type anywhere was JSON truncation at the token cap, not
misreading. On 17 segments this ranks models; it has not yet beaten rules
F1 0.51 on the 50-page benchmark.

## What the second call does — worked example

Pass B is where chains and directions are built. Pass A only names things
(`O1=pictures; P1=Mohnen (seller); P3=Hans W. Lange; L4=BERLIN`); pass B must
answer with reference numbers only and a verbatim quote, e.g. on the hard
page `B_323_510_0363` (missed by the rules and all four gated-LLM sidecars):

```
kind: custody, object: O1, from: P1 (Mohnen), to: P3 (Hans W. Lange), when: "1940 - 1943"
quote: "most of the pictures obtained in PARIS by Mohnen have been sent to Hans W. Lange"  (score 1.0)
```

Read as a chain link: **pictures: Mohnen → Hans W. Lange**. The gate accepted
it because the quote exists on the page, both refs resolve to pass-A
mentions, and from != to. An ownership example on `B_323_509_0005`:
`O1 (Jan Steen painting): P3 H.E.Lange (seller) → L12 Amsterdam`, quote
`"...Auktion H.W.Lange 28.3.41 5.8.1948 an Holland (von Goudstikker, Amsterdam)"`.
Grouping accepted changes by object ref across pages builds the full
object → ordered events chain.

## Bottom line

- Rules are the best single extractor (F1 0.51) and every hit is auditable to
  a source span; they hit a ceiling because each fix is another hand-written
  pattern.
- The harness technique finds things the rules miss (the examples above) at
  ~3x the time cost with thinking on, and stays safe because acceptance is
  decided by regex, not by the model. It is a recall layer on top of the
  rules, in a sidecar — the two are not yet merged into one scored output.
