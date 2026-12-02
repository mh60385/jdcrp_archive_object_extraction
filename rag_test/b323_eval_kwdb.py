#!/usr/bin/env python3
"""Eval: LLM multilingual keyword-gen + LIKE %term% db search (no semantic).

Runs the 30-query bank, plus a cross-lingual probe (same question EN/DE/FR).
"""
import json
import re
import sys

sys.path.insert(0, ".")
from b323_rag import chat, gazetteer_terms, tokenize, normalize_text
from b323_kwdb import like_search
from b323_eval_hybrid import QUERIES

KW_MODEL = "granite-4.1-3b-instruct"

KW_PROMPT = """You are a search assistant for a WWII art-restitution archive (Bundesarchiv B 323).
Documents are noisy OCR in German, French and English, full of names, file numbers
(like 457-09-22), catalog numbers (like Mü. 32323) and dealers.

Given the question, output a JSON array of search terms ONLY: exact names, places,
file/catalog numbers, and content words in ALL THREE languages (German, French,
English). Prefer short stems over full words (e.g. "restitu", "gemald", "judisch",
"besitz", "samml", "collect", "tableau"). No explanation, just the JSON array.

Question: {q}"""


def llm_keywords(q):
    try:
        out = chat(KW_PROMPT.format(q=q), max_tokens=400, model=KW_MODEL)
        m = re.search(r"\[.*\]", out, re.S)
        if m:
            kws = json.loads(m.group(0))
            if isinstance(kws, list) and kws:
                return [normalize_text(str(k)) for k in kws]
    except Exception as e:
        print("  (llm failed, raw tokens only:", e, ")", flush=True)
    return []


def search_kw(q, top_k=5):
    kws = llm_keywords(q)
    raw = [normalize_text(t) for t in tokenize(normalize_text(q))]
    terms = list(dict.fromkeys(kws + raw))
    hits = like_search(terms, top_k=top_k)
    return kws, terms, hits


def main():
    for qi, q in enumerate(QUERIES):
        kws, terms, hits = search_kw(q)
        print(f"Q{qi + 1}: {q}", flush=True)
        print(f"  terms: {terms[:14]}", flush=True)
        print("  hits: " + " | ".join(h["file"].replace(".json", "") for h in hits), flush=True)

    # cross-lingual probe: same question in 3 languages
    XL = {
        "EN": "Which paintings were restituted to France in 1946 and 1947?",
        "DE": "Welche Gemälde wurden 1946 und 1947 nach Frankreich restituiert?",
        "FR": "Quels tableaux ont été restitués à la France en 1946 et 1947 ?",
    }
    results = {}
    for lang, q in XL.items():
        kws, terms, hits = search_kw(q)
        results[lang] = [h["file"] for h in hits]
        print(f"XL-{lang}: terms={terms[:10]}", flush=True)
        print("  hits: " + " | ".join(f.replace(".json", "") for f in results[lang]), flush=True)

    def jac(a, b):
        a, b = set(a), set(b)
        return round(len(a & b) / max(len(a | b), 1), 2)

    print("overlap EN/DE:", jac(results["EN"], results["DE"]), flush=True)
    print("overlap EN/FR:", jac(results["EN"], results["FR"]), flush=True)
    print("overlap DE/FR:", jac(results["DE"], results["FR"]), flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
