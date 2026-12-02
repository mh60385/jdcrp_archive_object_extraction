#!/usr/bin/env python3
"""Eval the LLM-keyword + FTS5 stack on the same 30-query bank."""
import sys
sys.path.insert(0, ".")
from b323_server import llm_keywords
from b323_rag import gazetteer_terms, tokenize, normalize_text
from b323_fts import fts_search
from b323_eval_hybrid import QUERIES

if __name__ == "__main__":
    for qi, q in enumerate(QUERIES):
        kws = llm_keywords(q)
        terms = list(dict.fromkeys(
            gazetteer_terms(kws + tokenize(normalize_text(q)))
        ))
        hits = fts_search(terms, top_k=5)
        print(f"Q{qi + 1}: {q}", flush=True)
        print(f"  kws: {kws}", flush=True)
        print("  fts: " + " | ".join(f"{h['file'].replace('.json','')}({h['fts_score']})" for h in hits), flush=True)
    print("DONE", flush=True)
