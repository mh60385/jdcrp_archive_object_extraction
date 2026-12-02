#!/usr/bin/env python3
"""Multitrack (3-language track + RRF) eval.

Phases (argv):
  gen            compare generation models (granite / gemma4 / ministral) on
                 translation + keyword quality over GEN_QUERIES, with LLM-judge
                 scores; expansions cached to mtrack_expansions.json
  xling <model>  same question asked in EN/DE/FR through search_multitrack;
                 pairwise top-5 overlap (language-bias check, expect ~1.0)
  bank <model>   30-query bank through search_multitrack, top-5 printout for
                 hand judging + keyword evidence rate in top-5
  all <model>    xling + bank

Memory sequencing: all chat calls (expansions, judging) for one phase happen with
a single chat model hot on the :8080 router; retrieval then runs with the reranker
loaded. The router evicts between phases (see chat()/rerank() retry loops).
Never run two eval processes at once on the 8 GB box.
"""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("EMBED_MODEL", "qwen3")
os.environ.setdefault("INDEX_DIR", "b323_index_qwen")
os.environ.setdefault("LLAMA_SERVER_URL", "http://127.0.0.1:8085")
os.environ.setdefault("RERANK_SERVER_URL", "http://127.0.0.1:8080")
os.environ.setdefault("CHAT_SERVER_URL", "http://127.0.0.1:8080")
os.environ.setdefault(
    "QUERY_PREFIX",
    "Instruct: Given a question, retrieve archive documents that answer it\nQuery: ",
)

import b323_rag
from b323_rag import expand_multilingual, search_multitrack, matched_terms, chat
from b323_eval_hybrid import QUERIES

ROOT = Path(__file__).parent
GEN_MODELS = ["granite-4.1-3b-instruct", "gemma4-e2b-instruct", "ministral-3b-instruct"]
JUDGE_FOR = {  # judge each model with a *different* model to avoid self-preference
    "granite-4.1-3b-instruct": "ministral-3b-instruct",
    "gemma4-e2b-instruct": "granite-4.1-3b-instruct",
    "ministral-3b-instruct": "granite-4.1-3b-instruct",
}
CACHE_PATH = ROOT / "mtrack_expansions.json"
RESULTS_PATH = ROOT / "mtrack_results.json"

XLING = {
    "Q1": {
        "EN": "Which paintings were restituted to France in 1946 and 1947?",
        "DE": "Welche Gemälde wurden 1946 und 1947 nach Frankreich restituiert?",
        "FR": "Quels tableaux ont été restitués à la France en 1946 et 1947 ?",
    },
    "Q2": {
        "EN": "paintings returned to the former owner Max Brings Wiesbaden",
        "DE": "Bilder an den früheren Besitzer Max Brings Wiesbaden zurückgegeben",
    },
}

GEN_QUERIES = [
    "Which paintings were restituted to France in 1946 and 1947?",
    "Who confiscated the Corot drawing Rider in the Storm from Philipp Frank?",
    "Memling Madonna Säulenhalle Amsterdam provenance",
    "tableaux restitués à la France Mieris Wouvermans liste",
    "Rückerstattung von Kunstwerken nach Holland",
    "Versteigerung Dorotheum Wien September 1951 Gemälde",
    "Goudstikker collection tapestries sold to Roloff Arnstorf",
    "Kunstwerke an Österreich zurückgegeben ohne Restitutionsgrundlage",
    "Bremen APO 751 looted paintings transfer 27.2.1948",
    "Dr. Walter Wehe Würzburg Monuments Fine Arts Archives claim",
    "Bilder an den früheren Besitzer Max Brings Wiesbaden zurückgegeben",
    "Quels tableaux ont été restitués à la France en 1946 et 1947 ?",
]


def load_cache():
    if CACHE_PATH.exists():
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    return {}


def save_cache(cache):
    CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")


def get_expansion(cache, model, query):
    key = f"{model}||{query}"
    if key not in cache:
        cache[key] = expand_multilingual(query, model=model)
        save_cache(cache)
    return cache[key]


JUDGE_PROMPT = """You judge machine-generated multilingual search expansions for a
WWII art-restitution archive (German/English/French OCR corpus). For the question
and the expansion below, output ONLY JSON:
{{"translation": <1-5 fidelity of the de/en/fr query translations to the original meaning>,
  "keywords": <1-5 usefulness of the keyword lists for BM25 retrieval in this archive>,
  "note": "<one short clause>"}}
5 = perfect, 1 = wrong language / hallucinated / useless terms.

Question: {q}

Expansion by {model}:
{exp}"""


def phase_gen():
    cache = load_cache()
    results = {"gen": {}, "judge": {}}
    for model in GEN_MODELS:
        print(f"\n##### expansion with {model}", flush=True)
        ok = 0
        for q in GEN_QUERIES:
            exp = get_expansion(cache, model, q)
            good = len(exp) == 3 and all(e["query"] and len(e["keywords"]) >= 3 for e in exp.values())
            ok += good
            print(f"  [{'ok' if good else 'FALLBACK'}] {q[:60]}", flush=True)
            for lang, e in exp.items():
                print(f"    {lang}: {e['query'][:70]} | kw: {', '.join(e['keywords'][:8])}", flush=True)
        results["gen"][model] = {"parse_ok": f"{ok}/{len(GEN_QUERIES)}"}
        print(f"  parse_ok: {ok}/{len(GEN_QUERIES)}", flush=True)
    # judge: each model's expansions scored by a different model
    for q in GEN_QUERIES:
        for model in GEN_MODELS:
            judge = JUDGE_FOR[model]
            exp = cache[f"{model}||{q}"]
            try:
                out = chat(JUDGE_PROMPT.format(q=q, model=model, exp=json.dumps(exp, ensure_ascii=False)),
                           max_tokens=250, model=judge)
                import re as _re
                m = _re.search(r"\{.*\}", out, _re.S)
                d = json.loads(m.group(0)) if m else {}
            except Exception as e:
                d = {"error": str(e)}
            results["judge"].setdefault(q, {})[model] = d
            print(f"  judge[{judge} -> {model}] {q[:40]}: {d}", flush=True)
    RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    # aggregate judge means
    print("\n##### judge means (1-5)", flush=True)
    for model in GEN_MODELS:
        tr, kw = [], []
        for q in GEN_QUERIES:
            d = results["judge"].get(q, {}).get(model, {})
            if isinstance(d.get("translation"), (int, float)):
                tr.append(d["translation"])
            if isinstance(d.get("keywords"), (int, float)):
                kw.append(d["keywords"])
        results["gen"][model]["judge_translation"] = round(sum(tr) / max(len(tr), 1), 2)
        results["gen"][model]["judge_keywords"] = round(sum(kw) / max(len(kw), 1), 2)
        print(f"  {model}: translation={results['gen'][model]['judge_translation']} "
              f"keywords={results['gen'][model]['judge_keywords']} (n={len(tr)})", flush=True)
    RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print("DONE gen", flush=True)


def jaccard(a, b):
    a, b = set(a), set(b)
    return round(len(a & b) / max(len(a | b), 1), 2)


def phase_xling(model):
    cache = load_cache()
    print(f"\n##### xling stability with {model}", flush=True)
    for qid, variants in XLING.items():
        results = {}
        for lang, q in variants.items():
            exp = get_expansion(cache, model, q)
            hits = search_multitrack(q, top_k=5, gen_model=model, expansion=exp)
            results[lang] = [h["file"] for h in hits]
            print(f"  {qid}/{lang}: {' | '.join(f.replace('.json', '') for f in results[lang])}", flush=True)
        langs = list(results)
        for i in range(len(langs)):
            for j in range(i + 1, len(langs)):
                print(f"  overlap {qid} {langs[i]}/{langs[j]}: {jaccard(results[langs[i]], results[langs[j]])}", flush=True)
    print("DONE xling", flush=True)


def phase_bank(model):
    cache = load_cache()
    print(f"\n##### 30-query bank with {model} (top-5 for hand judging)", flush=True)
    evidence_hits = 0
    for qi, q in enumerate(QUERIES):
        exp = get_expansion(cache, model, q)
        hits = search_multitrack(q, top_k=5, gen_model=model, expansion=exp)
        all_kw = [k for e in exp.values() for k in e["keywords"]]
        ev = sum(1 for h in hits if matched_terms(all_kw, h["text"]))
        evidence_hits += ev
        print(f"Q{qi + 1}: {q}", flush=True)
        print("  " + " | ".join(
            f"{h['file'].replace('.json', '')}({round(h.get('rerank_score', h.get('rrf_score', 0)), 3)},ev={int(bool(matched_terms(all_kw, h['text'])))})"
            for h in hits), flush=True)
    print(f"keyword evidence in top-5: {evidence_hits}/150", flush=True)
    print("DONE bank", flush=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd = sys.argv[1]
    if cmd == "gen":
        phase_gen()
    elif cmd == "xling":
        phase_xling(sys.argv[2])
    elif cmd == "bank":
        phase_bank(sys.argv[2])
    elif cmd == "all":
        phase_xling(sys.argv[2])
        phase_bank(sys.argv[2])
