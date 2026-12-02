#!/usr/bin/env python3
"""Retrieval eval: 10 provenance-researcher queries x 2 embedders x (dense / reranked).

Usage: python3 b323_eval.py
Prints compact hit lists per query/model/mode for manual relevance scoring.
"""
import json
import os
from pathlib import Path

import faiss
import numpy as np

from b323_rag import embed_texts, rerank, RECALL_K

ROOT = Path(__file__).parent
LLAMA = "http://localhost:8080"

QUERIES = [
    "Which paintings were restituted to France in 1946 and 1947?",
    "restituierte Gemälde nach Frankreich 1946 Liste",
    "Who confiscated the Corot drawing Rider in the Storm from Philipp Frank?",
    "Tagebuch Haberstock Central Collecting Point München",
    "Memling Madonna Säulenhalle Amsterdam provenance",
    "tableaux restitués à la France Mieris Wouvermans liste",
    "Central Collecting Point Wiesbaden looted art records",
    "Rückerstattung von Kunstwerken nach Holland",
    "Haberstock paintings Brekelenkamp Teniers interiors",
    "Eigentum von Rechtsanwalt Dr. Gerhard Mannheimer",
    # widened bank, drawn from the archive's own text
    "Goudstikker collection tapestries sold to Roloff Arnstorf",
    "Stichting Nederlandsch Kunstbezit Amsterdam claim Neuerburg",
    "Kunstwerke an Österreich zurückgegeben ohne Restitutionsgrundlage",
    "Julius Boehler gallery Munich Marieschi Venetian scene painting",
    "Versteigerung Dorotheum Wien September 1951 Gemälde",
    "paintings handed over to Office of Military Government Bremen APO 751",
    "Galerie Ernst Arnold Dresden Ella Ludwig Gutbier",
    "Norddeutsche Kreditbank Bremen Kunstübertragungen 1951",
    "Dr. Walter Wehe Würzburg Monuments Fine Arts Archives claim",
    "Der Spiegel 1954 Kunst restitution article Nannen",
    "Fa. Kahn sale March 1941 Goudstikker list painting",
    "Heinrich Zimmermann Devisenberater München財産 transfer 1951",
    "Rückgabe von Kunst an die Stadt Köln 1950",
    "Dr. Rimmelin Rechtsanwalt Bad Godesberg Kunstgegenstände 1954",
    "Mannheimer Sammlung holländische Meister Ölgemälde Briefmarken",
    "Bremen APO 751 looted paintings transfer 27.2.1948",
    "Kahn Nr. 72 Kat. sale 1941 ordnungsgemäß verkauft",
    "Schenkung an Treuhandverwaltung Kulturgut München 1953",
    "Betreuungsstelle für Rasse und Erbgut painting Boehler",
]

MODELS = {
    "bge-m3": (ROOT / "b323_index", ""),
    "embeddinggemma-300m-v1": (ROOT / "b323_index_eg", "task: question answering | query: "),
}


def load(index_dir):
    index = faiss.read_index(str(index_dir / "library.faiss"))
    meta = {m["id"]: m for m in (json.loads(l) for l in (index_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines())}
    return index, meta


def main():
    for model, (index_dir, prefix) in MODELS.items():
        os.environ["EMBED_MODEL"] = model
        import importlib
        import b323_rag
        importlib.reload(b323_rag)
        b323_rag.EMBED_MODEL = model
        index, meta = load(index_dir)
        qvecs = b323_rag.embed_texts([prefix + q for q in QUERIES])
        faiss.normalize_L2(qvecs)
        for qi, q in enumerate(QUERIES):
            dists, ids = index.search(qvecs[qi:qi + 1], RECALL_K)
            cands = [
                {"file": meta[i]["file"], "text": meta[i]["text"], "dense_score": round(float(d), 4)}
                for d, i in zip(dists[0], ids[0]) if i in meta
            ]
            ranked = b323_rag.rerank(q, cands) or cands
            print(f"\n### [{model}] Q{qi + 1}: {q}")
            print("  dense:   " + " | ".join(f"{c['file'].replace('.json','')}({c['dense_score']})" for c in cands[:5]))
            print("  rerank:  " + " | ".join(f"{c['file'].replace('.json','')}({c.get('rerank_score', c['dense_score'])})" for c in ranked[:5]))
            for c in ranked[:5]:
                snippet = " ".join(c["text"].split())[:110]
                print(f"    {c['file']}: {snippet}")


if __name__ == "__main__":
    main()
