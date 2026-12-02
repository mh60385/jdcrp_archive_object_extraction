# Experiments — kept for the record, used by nothing

Nothing in this folder is imported or read by the pipeline in `harness/`.
It is the archive of things that were tried, so the numbers can be re-checked.

- `rag_search/` — the retrieval/search prototype (embeddings + FTS + reranker +
  FastAPI server + 30-query benchmark). A separate product: a way to *find*
  pages, not to extract from them. Kept as its own experiment.
- `model_passes/` — the old model experiments (passage pass, two-stage with
  fallback, three-stage rules→judge→reader harness) with their prompts,
  outputs and `BENCHMARKS.md`. The conclusions that survived are built into
  `harness/llm_slot.py`: constrain the model's input, demand a verbatim quote,
  let a regex gate decide, store the answer beside the rules, never over them.
- `model_passes/derived_2026-12-01/` — outputs of the retired 2026-12-01 rule
  set, including the agent recon reference used to compare runs.
- `eval_logs/` — logs of the retrieval experiments.

If you want to re-run any of it, read the file's own header; expect to fix
paths, they pointed at the old top-level layout.
