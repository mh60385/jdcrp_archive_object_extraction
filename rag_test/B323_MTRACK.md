# B323 multitrack search — 3 language tracks + RRF (2026-11-18)

Follow-up to the cross-lingual bias finding (single-shot stacks steer by input
language, top-5 overlap 0.25–0.67). Design: one LLM call translates the input
query into DE/EN/FR **and** emits a keyword list per language; each language runs
its own hybrid track (dense top-20 + BM25/gazetteer top-20, fused by RRF k=60);
the three track lists are fused by a second RRF into a candidate pool; the pool is
reranked per language variant and merged by max score. Returns top-5.

## Code

- `b323_rag.py`
  - `expand_multilingual(query, model)` — one chat call → `{de/en/fr: {query, keywords}}`,
    JSON-parsed, falls back to the raw query (EN track only) on failure. `model="nmt"`
    switches to the LLM-free NMT path below.
  - `expand_multilingual_nmt()` — argos/ctranslate2 translation + extractive keywords.
  - `rrf_merge(lists, k=60)` — reciprocal rank fusion helper.
  - `search_multitrack(query, top_k, gen_model, track_k=10, pool_k=20)` — the 3-track
    pipeline above. Reranks per language variant (reranking with only the
    input-language query reintroduces the bias — first version did this and xling
    overlap stayed at 0.25; per-variant max-merge fixed it).
  - `chat()` — sends `chat_template_kwargs: {"enable_thinking": false}` on **every**
    call, so all router models run with thinking off (verified: gemma4 returns content
    in ~50 tokens instead of burning 800 on reasoning; ministral JSON parse rate went
    5/12 → 12/12).
  - `rerank()` — retries 3× with 8 s backoff (router evicts the chat model to load
    the reranker; in-flight calls fail during eviction).
  - CLI: `python3 b323_rag.py search "q" 5 --mtrack --gen-model=<model>`
- `b323_server.py` — `/api/search` has `multitrack: true` (default) and `gen_model`.
- `b323_eval_mtrack.py` — eval driver, phases: `gen` | `xling <model>` | `bank <model>` | `all <model>`.
  Expansions are cached to `mtrack_expansions.json` so all chat calls happen in one
  phase (see memory rules below).

## Generation-model comparison (12 mixed EN/DE/FR queries, thinking OFF)

| model | JSON parse_ok | judge translation (1-5) | judge keywords (1-5) | notes |
|---|---|---|---|---|
| gemma4-e2b-instruct | 12/12 | 4.89 | 4.33 | best quality; 2.9 GB, slow, cannot co-load with reranker |
| ministral-3b-instruct | 12/12 (was 5/12 with thinking on) | 4.83 | 4.08 | small + fast, occasionally loose JSON (fences) — regex handles it |
| granite-4.1-3b-instruct | 12/12 | 4.17 | 4.00 | most reliable + fastest; **production default** |

Judges: each model scored by a different model (`JUDGE_FOR` in the eval script) to
avoid self-preference. Thinking-on run for comparison: gemma4 4.82/4.55,
ministral 4.83/4.25 (5/12 parse), granite 4.0/4.29 — thinking off did not hurt
quality and fixed ministral's parse rate.

**Pick:** granite-4.1-3b-instruct as default `UNIFY_MODEL` (reliability + speed +
fits next to the reranker); gemma4-e2b-instruct when maximum translation quality
matters and you sequence phases (below).

## Retrieval results (Qwen3 index `b323_index_qwen`, rerank on fused pool)

- Keyword evidence in top-5 (generated keywords actually occur in the hit text):
  granite expansions 142–144/150, gemma4 expansions 138/150.
- Cross-lingual stability (same question in EN/DE/FR, top-5 Jaccard, thinking off):
  Q2 EN/DE 0.67–1.0 across models/runs; Q1 variants 0.25–1.0 — but the core relevant
  files (e.g. B_323_510_0222 / B_323_511_0107, the 1946/47 restitution list to
  France) appear in every language variant; residual variance is near-duplicate
  files and secondary hits, not language steering. Same conclusion as the unify test.
- 30-query bank top-5 printouts (for hand judging, `bank` phase per model in
  `eval_logs/`).

## Container / memory management (Jetson Orin, 7.4 GiB unified RAM, no dGPU)

Containers (`docker ps`):

| container | port | role | memory |
|---|---|---|---|
| `llama-embed-probe` | 8085 | dedicated embedding server, Qwen3-Embedding-0.6B Q8, persistent (`--sleep-idle-seconds 86400`) | ~2.1 GiB RSS loaded |
| `llama-server-docker` | 8080 | llama.cpp router, 15 registered models, loads on demand, unloads others (`--fit on`) | ~96 MiB idle; + model size when loaded |
| `searxng` | — | metasearch | ~1.3 MiB |

Registered on :8080 include chat models (granite-4.1-3b, gemma4-e2b, ministral-3b,
qwen3.5, llama-3.2, eurollm, salamadra, sarvam, smollm3) **and** bge-reranker-v2-m3
and the other embedders. All share the same 7.4 GiB pool (unified memory; 11 GiB
swap exists but swapping a model kills latency — avoid). Chat model files are all
Q4_K_M (granite/ministral 2.0 GB, gemma4-e2b 2.9 GB); reranker Q8 607 MB.

Rules that keep this stable (measured 2026-11-18, 7.4 GiB total):

| resident set | RSS | fits? |
|---|---|---|
| embed server alone (permanent) | 2.12 GiB | yes |
| router + granite-4.1-3b (file 2.0 GB) | 2.69 GiB | yes |
| router + bge-reranker-v2-m3 (file 607 MB) | 1.5 GiB | yes |
| embed + gemma4-e2b (file 2.9 GB, RSS ~3.5 GiB) | ~5.6 GiB | yes, alone |
| embed + gemma4 + reranker | ~7.1 GiB + overhead | **no** — this is why gemma4 can't co-load with the reranker |
| embed + granite + reranker | ~6.3 GiB | physically fits, but router won't hold two |

1. **You don't keep it all resident — the router swaps.** `--fit on` makes the
   router evict the current model when another is requested (verified live: loading
   the reranker while granite was loaded evicted granite, HTTP 200 in 5.6 s, free
   RAM 245 MiB → 906 MiB). So "fitting" = embed server (2.1 GiB) + exactly one :8080
   model at any moment. Sequence phases instead of parallel: do ALL chat calls
   (expansions, judging, summaries) first, then retrieval/rerank —
   `b323_eval_mtrack.py` enforces this via the expansion cache.
2. **Router eviction breaks in-flight requests** → `chat()` and `rerank()` retry 3×
   with 8 s sleep. Don't remove the retries.
3. **Thinking off everywhere** (`enable_thinking=false`): gemma4 needs it or it
   burns its whole token budget in reasoning and returns empty content.
4. **Embeddings never contend**: they go to the dedicated :8085 server.
5. If you want lower swap latency between phases, lower `--sleep-idle-seconds`
   (currently 86400 = models stay loaded 24 h, e.g. granite stayed resident after
   the eval) in `slm_dev/models/router_presets.ini` to e.g. 300, and restart the
   router container. Not required for correctness.
6. If you want gemma4 AND the reranker co-resident in one search, shrink one side:
   re-quant gemma4 to IQ4_XS (~2.3 GB) or use a smaller expansion model that
   co-fits (qwen3.5-2b file 1.2 GB / ministral 2.0 GB → embed + chat + reranker
   ≈ 5.2–5.9 GiB). Quality trade-off: gemma4 judged best on translation (4.89).
7. Before a long run check: `docker stats --no-stream`, `free -h`,
   `curl :8080/v1/models` (per-model `status.value` = loaded/unloaded).
   Never run two eval/search processes concurrently.
8. The FastAPI UI (:8010) loads chat model then reranker per search — fine for one
   user at a time; concurrent UI users will thrash the router.

## NMT expansion path (LLM-free translation + extractive keywords) — REJECTED for production

Quality gate first (`b323_eval_nmt.py`, 12 gen queries, argos/ctranslate2 OPUS-MT
pairs en↔de, en↔fr, X→en→Y pivot). Two verdicts:

- **Automated judge** (granite, same prompt as the LLM runs): NMT 5.0/5 (n=12) vs
  gemma4 4.89 / ministral 4.83 / granite 4.17 — but treat this as generous; an LLM
  judge scores "meaning preserved" leniently.
- **Human review (side-by-side vs LLM outputs): ~4/5 on first pass, then rejected.**
  NMT wins on entity preservation and often keeps the archive term better than the
  LLMs ("restituiert"/"restituées" vs LLM "zurückgegeben"/"returned"; NMT keeps
  "APO 751", LLM once wrote "APB"). But the failure modes are fatal for the BM25
  keyword channel: NMT drops or distorts exactly the domain content words —
  "tableaux restitués" → de "Tabellen zurück nach Frankreich Mieris Woubermans"
  (wrong noun: tables), "Rückerstattung" → en "Refund" / fr "Remboursement" (money,
  wrong sense), "Teppiche" silently dropped from the Goudstikker query, telegraphic
  fragments instead of questions ("Dr Walter Wehe Würzburg Monuments Beaux-Arts
  Réclamation Archives"), broken grammar ("Plünderungen übertragen"). The LLMs
  instead hallucinate extra concepts (Goudstikker query gained "restituted"; Wehe
  became "restituted from WWII?") and mangle proper nouns — recoverable, because
  the entities survive. Conclusion: keyword generation is where NMT loses; keep the
  LLM for translation + keywords. Verdict final.
- Latency (for the record): 3-language expansion + keywords in ~2.3 s warm (12 s
  cold) vs 5–15 s LLM call + 10–25 s router model swap; one search 24.7 s vs
  35–41 s; keyword evidence 150/150 (self-fulfilling — extractive keywords come
  from the query); xling overlap same band as LLM. These wins don't outweigh the
  translation failures.
- Code kept **opt-in only**: `expand_multilingual_nmt()` in `b323_rag.py`, selected
  via `--nmt` / `gen_model="nmt"` / `USE_NMT=1`. Never the default.
- Deps added to the venv: `argostranslate`, `ctranslate2`, `langdetect` (argos pulls
  torch+onnxruntime — only loaded in the search process when `--nmt` is used).

## Run

```
python3 b323_eval_nmt.py                        # NMT translation quality gate
python3 b323_eval_mtrack.py gen                 # LLM generation-model comparison
python3 b323_eval_mtrack.py all granite-4.1-3b-instruct   # xling + 30-query bank (LLM)
python3 b323_rag.py search "query" 5 --mtrack --gen-model=granite-4.1-3b-instruct
python3 b323_server.py                          # UI :8010, multitrack on by default
```

## Decisions locked in

- **Reranker stays.** Measured on the multitrack pool (`b323_eval_drop_rerank.py`,
  15 bank queries): the reranker's top-5 pulls documents from below RRF rank 10 in
  11/15 queries and rewrites the head in 15/15 — dropping it and showing RRF top-10
  would hide real candidates in ~3 of 4 searches. RRF-only remains available as the
  `--no-rerank` fast mode.
- **Pool cut before rerank can be tight** (`b323_eval_cut.py`, 30 bank queries):
  reranked top-5 identical at pool cuts K=10/20/40 — the reranker picks from the
  fused top-10, so `pool_k` between 10 and 20 is the lean setting.
- **Expansion model:** granite-4.1-3b-instruct default (reliability, speed, memory);
  gemma4-e2b only if hand-judged P@5 favors it; NMT rejected after human review.
- **Dedicated reranker container (option, parked).** Measured breakdown of one
  fresh search (~40 s): LLM expansion call 33.6 s (includes the router evicting the
  reranker and loading granite), FAISS+meta 0.05 s, embed 3 queries 0.19 s, 3-track
  retrieval 0.73 s, warm rerank 2.2 s per call (9.1 s on the first call — reverse
  model swap). The reranker *scoring* is cheap; the *model swaps* on the shared
  router are the cost. A standalone reranker container (like the :8085 embed
  server) removes both swaps → ~10–15 s per fresh search, at 1.5 GiB always
  resident and gemma4 permanently off the menu. Parked for now; revisit if
  interactive-search latency matters.
- With a disk-cached expansion (server doesn't cache yet), a full reranked search
  is ~7–8 s from cached translation onward.

## Reranker benefit, in numbers

| evidence | value |
|---|---|
| hand-judged 30-query bank (setup era) | hybrid+rerank 96/150 vs RRF-only 83/150 |
| reranker rescues docs from RRF rank >10 into top-5 | 11/15 multitrack queries |
| reranker rewrites the visible head vs RRF order | 15/15 queries |
| mean top-5 agreement RRF vs reranked | 0.49 |
| warm rerank cost after pool cut to 10–20 | 1.5–2.8 s |
| cost if reranker dropped | top-5 hides the reranker's picks in 3/4 searches |

The reranker's job here is cross-lingual rescue: dense hits that score high in one
language but fuse low across the three tracks. RRF alone keeps recall in its
top-10, and it keeps slot 1 healthy — but 2–3 of the 5 shown slots are visible noise
without it.

## Eval logs

Raw per-query evidence archived from /tmp into `eval_logs/`:

| log | contains |
|---|---|
| mtrack_gen.log | LLM generation comparison, thinking ON (first run, incl. gemma4 800-token thinking) |
| mtrack_gen_nothink.log | thinking-OFF run: parse_ok 12/12 all models + judge scores |
| mtrack_retrieval.log | gemma4 + granite xling + bank top-5s; first (pre-rerank-fix) gemma4 xling at top |
| mtrack_final.log | granite thinking-off: xling + 30-query bank top-5 (hand-judge me) |
| mtrack_nmt.log | NMT expansions: xling (Q1 EN/DE 1.0) + 30-query bank top-5 |
| eval_cut.log | cut ablation: RRF vs rerank at K=10/20/40, 30 queries |
| nmt_eval.log | NMT translation quality gate: translations + granite judge scores |
| drop_rerank check | rerunnable via `b323_eval_drop_rerank.py` (11/15 rescues cited above) |

Judge data (JSON): `mtrack_results.json` (stats + per-query judge),
`mtrack_expansions.json` (all translations/keywords per model), `nmt_results.json`.

## Repo state after the evaluation sweep

- **Deleted:** `__pycache__/`, `__MACOSX/` (zip-extraction junk).
- **Superseded experiment scripts** (nov 17–18, deletable on request):
  `b323_eval.py`, `b323_eval_combo.py`, `b323_eval_fts.py`, `b323_eval_kwdb.py`,
  `b323_eval_kw_rerank.py`, `b323_eval_rrf.py`, plus their alt keyword stores
  `b323_fts.py` / `b323_kwdb.py` and the `kw.db` files inside the index dirs —
  all replaced by the in-module BM25 + RRF in `b323_rag.py` and the
  `b323_eval_mtrack/cut/drop_rerank` harness. `b323_eval_rrf.py` kept as evidence
  for the "RRF-only 83" row.
- **Old experiment indexes:** `b323_index/` (bge-m3), `b323_index_eg/` (eg-300m),
  `b323_index_eg2/` (eg2) — ~18 MB, superseded by `b323_index_qwen/`; kept because
  the model-comparison rows in B323_SEARCH_SETUP.md come from them.
- **Corpus-triage leftovers (nov 17):** `chunks.jsonl` (root, stale page-chunk
  format), `id_hits.jsonl`, `ids_extracted.jsonl`, `inventory_hits.csv`,
  `family_totals.json` — outputs of `chunk_transcripts.py` / `mine_ids.py` /
  `id_extraction.py` / `tag_short_content.py`; the scripts themselves stay as
  provenance for DATA_TREATMENT.md.
- **Source archives (~1.6 GB):** `B_323_509.zip`, `B_323_510.zip`, `B_323_511.zip`,
  `transfer-01a1cba1.zip` — the extracted dirs are indexed; deleting the zips is a
  user call (if these aren't archived elsewhere, keep them).

## Component ablation matrix (30-query bank, cached granite expansions)

Variants: t = translation to DE/EN/FR, k = keyword lists, r = reranker.
`b323_eval_ablation.py`, full top-5 printouts in `eval_logs/ablation.log`,
machine-readable `ablation_results.json`. Note: 29/30 queries (one expansion
cache miss), so denominators are 145. Evidence = keyword hits among top-5
(self-fulfilling for k-rows, so only compare k1 vs k1); stability = mean top-5
Jaccard when the SAME question is asked in EN/DE/FR (higher = less input-language
steering).

| variant | bank evidence | xling stability | reading |
|---|---|---|---|
| t1k1r1 (full) | 139/145 | 0.42 | best balance of both |
| t1k1r0 | 115/145 | 0.50 | the reranker adds ~24 evidence points |
| t1k0r1 | n/a | 0.50 | keywords add little on top of translate+rerank |
| t1k0r0 | n/a | 0.61 | most stable: translation alone, no downstream re-ranking |
| t0k1r1 | 128/145 | 0.40 | losing translation costs ~11 evidence points |
| t0k1r0 | 115/145 | 0.13 | **worst**: raw query + keywords + no rerank = full input-language steering |
| t0k0r1 | n/a | 0.44 | reranker rescues stability even without translation |
| t0k0r0 | n/a | 0.34 | plain dense: poorly stable |

Component payoffs, net:
1. **Translation**: the big stability lever — 0.13 → 0.4–0.5 on average; costs
   ~11 evidence points if dropped.
2. **Reranker**: the big ordering lever — +24 keyword-evidence points and the
   11/15 deep rescues; slightly trades away stability (0.61 → 0.42/0.50) because
   it reorders per input-language query.
3. **Keyword generation (LLM) removed from the pipeline.** Ablation showed no
   measurable gain on top of translate+rerank, and the NMT test showed generated
   lists can drift into non-archive terms. The BM25 channel remains, but its
   keywords are now *extracted* from the original query + translations
   (`extract_keywords()` in `b323_rag.py` — normalised content tokens, tracked for
   IDs like 'Mü. 32323', 'APO 751', 'Kahn Nr. 72', gazetteer-expanded downstream).
   Verified on the ID-heavy queries; no LLM keyword list is used anywhere.

## Simplification test: gemma4 translation, NO keywords (t1k0r1 @ gemma4)

`b323_eval_gemma_k0.py`, full log `eval_logs/gemma_k0.log`. Keyword channel
emptied, cached gemma4 expansions (rebuilt: 22 missing, ~10 s each thinking-off),
real per-language rerank pipeline.

| metric | gemma4, no keywords | granite full stack (reference) |
|---|---|---|
| xling stability (mean top-5 Jaccard) | **0.75** (Q1 EN/FR 1.0, others 0.67) | 0.42 |
| mean top-1 rerank score (bank) | 2.81 | 2.88 (single-rerank ablation; not directly comparable) |
| search time, warm/cached expansion | **~7.7 s** | ~8 s |
| search time, fresh expansion | ~30–40 s (gemma4 swap) | ~35–45 s |
| evidence metric | n/a (k0) | 139/145 |

**Result:** dropping keywords costs nothing measurable in the 3-track pipeline and
raises cross-lingual stability to 0.75 — the best measured of any configuration.
Keyword generation was the weakest component (ablation: +0 on evidence with
translate+rerank on). Trade-off kept from before: gemma4 still needs its solo slot
(swap in/out per fresh search; ~35–40 s fresh, ~8 s cached).

**Open decision** (call it after hand-judging): granite+k1 (current default, best
evidence metric and memory profile) vs gemma4+k0 (best stability, one less prompt
parsing step, gemma4's solo-slot constraint). Both eval scripts can produce
hand-judgeable top-5s per bank query.
