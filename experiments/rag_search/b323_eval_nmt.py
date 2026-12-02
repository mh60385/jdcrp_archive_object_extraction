#!/usr/bin/env python3
"""Quality gate for NMT (argos/ctranslate2 OPUS-MT pairs) vs LLM expansion.

Translates GEN_QUERIES into DE/EN/FR via English pivot (X->en->Y), judges the
translations with the same LLM-judge prompt used for the LLM models, and compares
against the stored judge means in mtrack_results.json (thinking-off run):
gemma4 4.89, ministral 4.83, granite 4.17.

    python3 b323_eval_nmt.py
"""
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
from argostranslate import translate

import b323_rag
from b323_rag import chat
from b323_eval_mtrack import GEN_QUERIES

ROOT = Path(__file__).parent
RESULTS_PATH = ROOT / "nmt_results.json"

# input language of each gen query (for the X->en pivot leg)
QUERY_LANG = {}
for q in GEN_QUERIES:
    if q.startswith(("Welche", "Rück", "Bilder", "restituierte", "Versteigerung", "Kunstwerke an")):
        QUERY_LANG[q] = "de"
    elif q.startswith(("Quels", "tableaux")):
        QUERY_LANG[q] = "fr"
    else:
        QUERY_LANG[q] = "en"


def nmt_translate(text, from_code, to_code):
    if from_code == to_code:
        return text
    if from_code != "en":  # pivot via English: X -> en -> Y
        text = translate.translate(text, from_code, "en")
    return translate.translate(text, "en", to_code)


JUDGE_PROMPT = """You judge a machine translation of a search question for a WWII
art-restitution archive (German/English/French OCR corpus). Output ONLY JSON:
{{"translation": <1-5 fidelity of the de/en/fr translations to the original meaning>,
  "note": "<one short clause>"}}
5 = perfect, 1 = wrong meaning or wrong language.

Original question ({src}): {q}

NMT translations:
{exp}"""


def main():
    results = {}
    print("translating", len(GEN_QUERIES), "queries with NMT (pivot via en)...", flush=True)
    for q in GEN_QUERIES:
        src = QUERY_LANG[q]
        t0 = time.time()
        exp = {}
        for lang in ("de", "en", "fr"):
            exp[lang] = nmt_translate(q, src, lang)
        dt = time.time() - t0
        results[q] = {"src": src, "exp": exp, "latency_s": round(dt, 2)}
        print(f"[{src}] {q[:50]}", flush=True)
        for lang, t in exp.items():
            print(f"   {lang}: {t[:90]}", flush=True)
        print(f"   ({dt:.2f}s for 3 translations)", flush=True)
    # judge with granite (same judge the LLM runs used for gemma4/ministral)
    print("\njudging with granite-4.1-3b-instruct ...", flush=True)
    scores = []
    judged = {}
    for q in GEN_QUERIES:
        src = results[q]["src"]
        exp = results[q]["exp"]
        try:
            out = chat(JUDGE_PROMPT.format(src=src, q=q, exp=json.dumps(exp, ensure_ascii=False)),
                       max_tokens=250, model="granite-4.1-3b-instruct")
            m = re.search(r"\{.*\}", out, re.S)
            d = json.loads(m.group(0)) if m else {}
        except Exception as e:
            d = {"error": str(e)}
        judged[q] = d
        if isinstance(d.get("translation"), (int, float)):
            scores.append(d["translation"])
        print(f"  translation={d.get('translation')} | {q[:40]} | {str(d.get('note'))[:90]}", flush=True)
    mean = round(sum(scores) / max(len(scores), 1), 2)
    results["judge"] = judged
    results["judge_mean_translation"] = mean
    RESULTS_PATH.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nNMT judge mean translation: {mean}/5 (n={len(scores)})", flush=True)
    print("LLM reference (thinking off): gemma4 4.89, ministral 4.83, granite 4.17", flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
