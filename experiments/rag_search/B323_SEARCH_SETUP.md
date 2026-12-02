# B323 archive search — build log (2026-11-18)

Multilingual (DE/FR/EN) retrieval over the Bundesarchiv B 323 OCR transcripts
(`B_323_509`, `B 323_510`, `B_323_511`). 836 JSON files, 259 tagged
`include: false` (empty/stamp pages), 577 indexed → 752 chunks.

## Final stack (recommended)

- **Embedder: Qwen3-Embedding-0.6B Q8** (GGUF in `models_archive/qwen3-embedding-0.6b/`),
  served by a master-build llama.cpp container on `127.0.0.1:8085`
  (`docker ps`: `llama-embed-probe`; start pattern in `hexane/pipeline/eg2_server.sh`).
  Query prefix: `Instruct: Given a question, retrieve archive documents that answer it\nQuery: `.
- **Keyword channel:** stemmed FTS5 (`b323_index_qwen/fts.db`) + Python BM25 with
  `GAZETTEER` (multilingual synonym table) in `b323_rag.py`; light German/English
  stemmer `stem_de`; de-hyphenation + accent folding in `normalize_text`.
- **Reranker: bge-reranker-v2-m3** via the router on `:8080`.
- **Query unification:** one Granite call (`granite-4.1-3b-instruct`, router :8080)
  translates each query into DE/EN/FR (`unify_query` in `b323_rag.py`); all variants
  are embedded + searched, candidates unioned, reranked per variant and merged by max
  score. Removes input-language steering (EN/DE Brings overlap 0.29 → 1.0).
- UI: FastAPI `b323_server.py` on `0.0.0.0:8010` (LAN IP of the Jetson).

## 30-query bank results (P@5 /150, hand-judged)

| Stack | Score |
|---|---|
| Qwen3 + FTS union + rerank (final) | 96 |
| same + query unification | 95 |
| same + Granite keyword-gen candidates | 94 |
| embeddinggemma-2 + rerank (eg2 :8085) | 95 |
| Qwen3 + RRF (no reranker) | 83 |
| Granite keyword-gen + LIKE only | ~84 |
| embeddinggemma-300m + rerank | 91 |
| bge-m3 + rerank | 79 |

## Cross-lingual bias (same question in EN/DE/FR, top-5 overlap)

All single-shot stacks steer by input language (0.25–0.67 overlap; kwdb worst 0.0–0.12).
With query unification: results become topically stable across languages
(EN2/DE2 = 1.0); residual variance is near-duplicate files, not language bias.

## Files

- `tag_short_content.py` — tagged 259 short/empty JSONs with `include: false`
- `b323_common.py` — shared helpers (router chat with retry, batched embed,
  normalize_text, extract_json, bank/subset/pipeline-top5 loaders); used by both loops
- `b323_rag.py` — build/search/keywords/gazetteer/stemmer/unify; env: `EMBED_MODEL`,
  `INDEX_DIR`, `LLAMA_SERVER_URL`, `RERANK_SERVER_URL`, `CHAT_SERVER_URL`, `QUERY_PREFIX`
- `b323_fts.py` (stemmed FTS5), `b323_kwdb.py` (LIKE %term% db), `b323_server.py` (UI),
  evals: `b323_eval_hybrid.py`, `b323_eval_rrf.py`, `b323_eval_kwdb.py`,
  `b323_eval_kw_rerank.py`, `b323_xling_test.py`, `b323_probe.py`
- Indexes: `b323_index/` (bge-m3), `b323_index_eg/` (eg-300m), `b323_index_eg2/` (eg2),
  `b323_index_qwen/` (Qwen3, current)

## Run

```
python3 b323_rag.py build        # EMBED_MODEL/INDEX_DIR/LLAMA_SERVER_URL env as above
python3 b323_rag.py search "query" 5            # --no-unify / --no-keywords / --no-rerank flags
python3 b323_server.py           # UI on :8010
```

## Open items

- Server must be restarted to pick up unification (last start predates it).
- Gazetteer is hand-written; corpus-derived derivation planned (mine vocab → embed →
  cluster by co-occurrence → spot-check top clusters; ~3–5 min).
- 100-word re-chunk never tested (dilution cases: Memling, Tagebuch).
- e5-large unusable without re-chunking (512-token input limit).
- gemma4-e2b (2.9 GB) cannot co-load with the reranker on 8 GB; summarizer uses Granite.

## Agentic grep loop (2026-11-19, no embeddings / no reranker)

`b323_grep_loop.py`: LLM seeds multilingual regex terms -> grep rounds over the
752 chunks, agent sees hits and refines patterns or emits STOP with answer files.
Grep itself costs 0.3-0.7s/round; the LLM call is the bottleneck (~4-8s).

Speedups added: TOP_SHOWN 8->4, agent max_tokens 400->150, and early stop when
the pattern set converges (set comparison, not list). Agent call dropped
7-8.5s -> 3.8-5.2s; a 4-round query went 48s -> 24s.

Hand-judged on the 10-query subset (5 good + 5 bad of the bank):

| agent model | overlap w/ pipeline top-5 | mean rounds |
|---|---|---|
| gemma4-e2b-instruct | 23/50 (46%) | 3.7 |
| granite-4.1-3b | 21/50 (42%) | 2.8 |
| smollm3-3b | 16/50 (32%) | 1.6 |
| llama-3.2-3b | 13/50 (26%) | 3.7 |
| qwen3.5-2b (30-query bank) | 35/150 (23%) | 1.5 |
| ministral-3b (partial) | ~16% | 1.9 |

Hit texts hand-checked: where overlap is high the hits ARE the answer pages
(Mu. 32323, Mieris restitution lists); low-overlap runs surfaced adjacent
correspondence. Caveat: overlap counts file IDs; the archive has many duplicate
copies of the same list, so the true informational hit rate is somewhat higher.

New query type (5 broad thematic questions, hand-judged, no gold labels,
`eval_logs/newtype_grep_judged.jsonl`): granite 6/25 (24%), smollm3 4/25 (16%),
gemma4 3/25 (12%). Grep loop is weak on thematic/paraphrase queries -- the
lexical channel cannot bridge them (transport logs / untraceable-owner topics
barely exist in B 323 as literal strings).

Parallelism findings: queries in parallel under ONE resident model works
(3 workers OK, 5 had a router 500) -- 165s wall for the 10-query test.
Running 3 models at once fails: the router swaps slots mid-request and 500s.

## Agentic semantic loop MVP (no reranker) -- `b323_sem_loop.py`

Skeleton built (facet seeding -> batched embed -> faiss top-k per facet ->
union by file -> agent refines/stops; convergence stop, MAX_ROUNDS=3,
TOP_SHOWN=6). Not yet evaluated: the router's /v1/embeddings for
embeddinggemma-2 HANGS (60s+ timeout, nothing on GPU). The dedicated
bge-m3 embedder on :8081 answers in ~0.1s. MVP needs INDEX_DIR=b323_index +
EMBED_MODEL=bge-m3 + LLAMA_SERVER_URL=:8081 (or :8080 router for bge-m3 slots)
before the eval can run. Rationale: grep loop fails exactly on the thematic
queries where embeddings are strong; agent reads hits so the bge reranker step
can be dropped.

Run with the slm_dev venv (`/home/deadbod/projects/slm_dev/.venv/bin/python`,
has faiss); system python3 has no faiss.

QUICK CHECK PASSED (2026-11-19 22:xx): with
`INDEX_DIR=b323_index EMBED_MODEL=bge-m3-Q8_0.gguf LLAMA_SERVER_URL=:8081
CHAT_SERVER_URL=:8080`, the Burkmair query completed in 18.6s: 1 round
(0.2s embed+search + 6.7s agent call), agent STOPped with exactly the four
Mue. 32323 restitution-list files (Bl. 216/218/222, 511 Bl. 107) already
hand-judged 5/5 relevant. One bug fixed meanwhile: the agent chat call must go
to CHAT_SERVER_URL (:8080 router), not the embedder — chat vs embed URLs are
separate. MVP validated; next: run the 10-query subset + 5 thematic queries
through it and hand-judge.

qwen3.5-0.8b as semantic agent, one no-ID thematic query ("paintings
confiscated from Jewish owners"): ~15s, seed facets all-English (multilingual
drift live in the model), STOP after round 1 with adjacent restitution
correspondence (Corot/Karlsruhe letter, Munich Property Division claim files);
the actually-relevant Gruetzner Nazi forced-sale page (Bl. 509/41) never
surfaced. Too trigger-happy as an agent: if used at all, force >=2 refine
rounds before STOP. Keep gemma4/granite as agent for the eval.

NEXT STEPS (open question): make the loop provably multilingual before trusting
it. The pipeline's single-shot stacks showed input-language steering
(top-5 overlap 0.25-0.67 when the same question is asked in EN/DE/FR; kwdb
worst at 0.0-0.12), and query unification (translate to DE/EN/FR, embed all,
union) is what fixed it there. The sem loop inherits the same risk twice:
the seed-facets call writes DE/EN/FR facets but the agent likely leans toward
the input language (facet set observed for the EN "Burkmair" query contained
3 English facets / 1 German), and embedding similarity itself drifts by query
language with bge-m3. Test: run identical questions in EN + DE + FR through
the loop, compare top-5 overlap and hand-judged relevance per language. If
bias shows, apply the pipeline's fix inside the loop: make facet seeding
language-agnostic (always produce one facet per language regardless of input
language), and/or log facet language each round to measure drift.
