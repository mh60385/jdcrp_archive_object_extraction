#!/usr/bin/env python3
"""Hybrid (dense+BM25) vs dense-only eval over the 30-query bank, both embedders."""
import json
import os
from pathlib import Path

import faiss
import numpy as np

import b323_rag

ROOT = Path(__file__).parent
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
    "Goudstikker collection tapestries sold to Roloff Arnstorf",
    "Stichting Nederlandsch Kunstbezit Amsterdam claim Neuerburg",
    "Kunstwerke an Österreich zurückgegeben ohne Restitutionsgrundlage",
    "Julius Boehler gallery Munich Marieschi Venetian scene painting",
    "Versteigerung Dorotheum Wien September 1951 Gemälde",
    "paintings handed over to Office of Military Government Bremen APO 751",
    "Galerie Ernst Arnold Dresden Ella Ludwig Gutbier",
    "Norddeutsche Kreditbank Bremen Kunstübertragungen 1951",
    "Dr. Walter Wehe Würzburg Monuments Fine Arts Archives claim",
    "Rückgabe von Kunst an die Stadt Köln 1950",
    "Fa. Kahn sale March 1941 Goudstikker list painting",
    "Heinrich Zimmermann Devisenberater München transfer 1951",
    "Dr. Rimmelin Rechtsanwalt Bad Godesberg Kunstgegenstände 1954",
    "Mannheimer Sammlung holländische Meister Ölgemälde Briefmarken",
    "Bremen APO 751 looted paintings transfer 27.2.1948",
    "Kahn Nr. 72 Kat. sale 1941 ordnungsgemäß verkauft",
    "Schenkung an Treuhandverwaltung Kulturgut München 1953",
    "Betreuungsstelle für Rasse und Erbgut painting Boehler",
    "Mü. 32323 Burkmair Herrenportrait",
    "Gemälde an Händler in Frankfurt Ettle zurückgegeben",
]

MODELS = {
    "qwen3": ("b323_index_qwen", "Instruct: Given a question, retrieve archive documents that answer it\nQuery: "),
}


def run_model(model, index_dir, prefix):
    os.environ["EMBED_MODEL"] = model
    b323_rag.EMBED_MODEL = model
    b323_rag.EMBED_DIM = None  # dimensions differ between embedders
    b323_rag.INDEX_DIR = ROOT / index_dir
    b323_rag.INDEX_PATH = b323_rag.INDEX_DIR / "library.faiss"
    b323_rag.META_PATH = b323_rag.INDEX_DIR / "chunks.jsonl"
    index = faiss.read_index(str(b323_rag.INDEX_PATH))
    meta = {m["id"]: m for m in (json.loads(l) for l in b323_rag.META_PATH.read_text(encoding="utf-8").splitlines())}
    print("embedding", len(QUERIES), "queries...", flush=True)
    uqs = [(q, b323_rag.unify_query(q)) for q in QUERIES]
    all_q = [prefix + u for q, us in uqs for u in us]
    print(f"embedding {len(all_q)} unified queries...", flush=True)
    vecs = b323_rag.embed_texts(all_q)
    print("embedded ok", flush=True)
    faiss.normalize_L2(vecs)
    pos = 0
    for qi, (q, us) in enumerate(uqs):
        dense, seen = [], set()
        for u in us:
            dists, ids = index.search(vecs[pos:pos + 1], b323_rag.RECALL_K)
            pos += 1
            for d, i in zip(dists[0], ids[0]):
                if i in meta and meta[i]["file"] not in seen:
                    seen.add(meta[i]["file"])
                    dense.append({"file": meta[i]["file"], "text": meta[i]["text"], "dense_score": round(float(d), 4)})
        # hybrid: merge BM25 candidates
        hyb = list(dense)
        by_file = {c["file"]: c for c in hyb}
        for kw in b323_rag.keyword_search(q):
            if kw["file"] not in by_file:
                hyb.append(kw)
                by_file[kw["file"]] = kw
        r_dense = b323_rag.rerank(q, dense) or dense
        r_hyb = b323_rag.rerank(q, hyb) or hyb
        fmt = lambda hits: " | ".join(h["file"].replace(".json", "") for h in hits[:5])
        print(f"[{model}] Q{qi + 1}: {q}", flush=True)
        print(f"  dense: {fmt(r_dense)}", flush=True)
        print(f"  hyb:   {fmt(r_hyb)}", flush=True)


if __name__ == "__main__":
    for model, (index_dir, prefix) in MODELS.items():
        run_model(model, index_dir, prefix)
    print("DONE", flush=True)
