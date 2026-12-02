#!/usr/bin/env python3
"""Build and search a single FAISS index over the b323 archive JSONs.

One index across B_323_509, B 323_510, B_323_511. Files tagged
include:false are skipped. Each file is one chunk, except transcripts
over SPLIT_WORDS, which are split with a sliding window. Embeddings come
from bge-m3 via the llama.cpp router; rerank uses bge-reranker-v2-m3.

Usage:
    python3 b323_rag.py build     # (re)build index from JSONs
    python3 b323_rag.py search "query" [top_k]
"""
import json
import math
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import faiss
import httpx
import numpy as np

ROOT = Path(__file__).parent
DIRS = [ROOT / "B_323_509", ROOT / "B 323_510", ROOT / "B_323_511"]
INDEX_DIR = ROOT / os.environ.get("INDEX_DIR", "b323_index")
INDEX_PATH = INDEX_DIR / "library.faiss"
META_PATH = INDEX_DIR / "chunks.jsonl"  # chunk_id -> {file, text}

LLAMA_SERVER_URL = os.environ.get("LLAMA_SERVER_URL", "http://localhost:8080")
RERANK_SERVER_URL = os.environ.get("RERANK_SERVER_URL", LLAMA_SERVER_URL)
CHAT_SERVER_URL = os.environ.get("CHAT_SERVER_URL", "http://localhost:8080")
UNIFY_MODEL = os.environ.get("UNIFY_MODEL", "granite-4.1-3b-instruct")

UNIFY_PROMPT = """You translate a researcher's question into the three languages used in a
WWII art-restitution archive (German, English, French). Output ONLY a JSON object:
{{"de": "<german>", "en": "<english>", "fr": "<french>"}}
Translate the meaning, do NOT copy input-language words you cannot translate; use the
archive's own vocabulary (e.g. Gemälde/restituiert/Rückgabe, painting/restituted,
tableau/restitué). No explanation.

Question: {q}"""


def unify_query(query):
    """Canonical multilingual query unification: one LLM call returns the question
    in the corpus's three languages, so retrieval no longer depends on input
    language. Falls back to the raw query on any failure."""
    try:
        out = chat(UNIFY_PROMPT.format(q=query), max_tokens=300, model=UNIFY_MODEL)
        m = re.search(r"\{.*\}", out, re.S)
        if m:
            d = json.loads(m.group(0))
            qs = [d.get(k) for k in ("de", "en", "fr")]
            qs = [str(q).strip() for q in qs if q and str(q).strip()]
            if qs:
                return qs
    except Exception:
        pass
    return [query]


MULTILING_PROMPT = """You prepare a researcher's question for a trilingual (German/English/French)
WWII art-restitution archive search. Output ONLY a JSON object, no markdown, no
explanation:
{{"de": {{"query": "<the question in German>", "keywords": ["<term>", ...]}},
 "en": {{"query": "<the question in English>", "keywords": [...]}},
 "fr": {{"query": "<the question in French>", "keywords": [...]}}}}
- Translate the meaning faithfully into each language; do not copy untranslatable words.
- keywords: 5-10 short content terms per language in the archive's own vocabulary
  (e.g. Gemälde, restituiert, Rückgabe, painting, restituted, tableau, restitué,
  Collecting Point, Wiesbaden, München, Goudstikker). No stopwords, no names of
  the question unless they are archive entities.

Question: {q}"""


NMT_STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "what", "which", "who", "from", "with",
    "der", "die", "das", "und", "ein", "eine", "einen", "einem", "von", "mit", "were",
    "were", "nach", "nicht", "ist", "sind", "zu", "zum", "zur", "den", "dem", "des",
    "les", "des", "une", "pour", "dans", "est", "sont", "aux", "par", "sur", "que",
    "qui", "quoi", "être", "avoir", "dans", "welche", "wurde", "wurden", "werden",
    "wer", "was", "wann", "warum", "quels", "quelle", "where",
}


def extract_keywords(query, translated_queries):
    """Extractive keywords: content tokens (normalized) of the original query plus
    all translated queries, deduped, gazetteer-expanded later by keyword_search.
    Replaces LLM-generated keyword lists — keeps literal matches (archive IDs like
    'Mü. 32323', 'APO 751') alive in the BM25 channel without trusting a model to
    invent terms."""
    kws, seen = [], set()
    for text in [query] + list(translated_queries):
        for t in tokenize(normalize_text(text)):
            if len(t) >= 3 and t not in NMT_STOPWORDS and t not in seen:
                seen.add(t)
                kws.append(t)
    return kws[:15]


def _nmt_translate(text, from_code, to_code):
    from argostranslate import translate
    if from_code == to_code:
        return text
    if from_code != "en":  # pivot via English: X -> en -> Y
        text = translate.translate(text, from_code, "en")
    return translate.translate(text, "en", to_code)


def expand_multilingual_nmt(query):
    """LLM-free expansion: argos/ctranslate2 OPUS-MT pairs (X->en->Y pivot) translate
    the query into DE/EN/FR in well under a second; keywords are extractive — the
    content terms of the original query plus all translations, gazetteer-expanded
    later by keyword_search. No router model load, no token budget."""
    try:
        from langdetect import detect
        detect("warmup")  # langdetect is non-deterministic on first call
        src = detect(query)
        if src not in ("de", "en", "fr"):
            src = "en"
    except Exception:
        src = "en"
    expansion = {}
    for lang in ("de", "en", "fr"):
        try:
            expansion[lang] = {"query": _nmt_translate(query, src, lang), "keywords": []}
        except Exception:
            pass
    if not expansion:
        return {"en": {"query": query, "keywords": []}}
    kws = extract_keywords(query, [e["query"] for e in expansion.values()])
    for e in expansion.values():
        e["keywords"] = kws
    return expansion


def expand_multilingual(query, model=None):
    """One LLM call returning the query translated into DE/EN/FR plus a keyword
    list per language, for the three-track hybrid search. model="nmt" (or
    USE_NMT=1) switches to the LLM-free NMT+extractive path. Falls back to the
    raw query (English track only) on any failure."""
    model = model or UNIFY_MODEL
    if model == "nmt" or os.environ.get("USE_NMT") == "1":
        return expand_multilingual_nmt(query)
    fallback = {"en": {"query": query, "keywords": []}}
    try:
        out = chat(MULTILING_PROMPT.format(q=query), max_tokens=500, model=model)
        m = re.search(r"\{.*\}", out, re.S)
        if not m:
            return fallback
        d = json.loads(m.group(0))
        expansion = {}
        for lang in ("de", "en", "fr"):
            entry = d.get(lang)
            if not isinstance(entry, dict):
                continue
            q = str(entry.get("query") or "").strip()
            if q:
                expansion[lang] = {"query": q, "keywords": []}
        if not expansion:
            return fallback
        # LLM keyword lists discarded: use extractive keywords from the query
        # and its translations (keeps literal matches; LLM lists measured no gain)
        kws = extract_keywords(query, [e["query"] for e in expansion.values()])
        for e in expansion.values():
            e["keywords"] = kws
        return expansion
    except Exception:
        return fallback


def rrf_merge(ranked_lists, k=60):
    """Reciprocal rank fusion over several ordered file lists.
    Returns (ordered_files, {file: rrf_score})."""
    scores = {}
    for lst in ranked_lists:
        for rank, f in enumerate(lst, 1):
            scores[f] = scores.get(f, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda f: -scores[f]), scores


EMBED_MODEL = os.environ.get("EMBED_MODEL", "bge-m3")
RERANK_MODEL = os.environ.get("RERANK_MODEL", "bge-reranker-v2-m3")
EMBED_DIM = None  # detected from the first embedding response
CHAT_MODEL = os.environ.get("CHAT_MODEL", "gemma4-e2b-instruct")


def chat(prompt, max_tokens=500, model=None):
    """Chat call with thinking/reasoning disabled for every model
    (chat_template_kwargs.enable_thinking=false); the router ignores the kwarg
    for non-reasoning templates. Falls back to reasoning_content if a model
    still thinks."""
    last_error = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
                resp = client.post(
                    f"{CHAT_SERVER_URL}/v1/chat/completions",
                    json={
                        "model": model or CHAT_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": max_tokens,
                        "chat_template_kwargs": {"enable_thinking": False},
                    },
                )
                resp.raise_for_status()
                msg = resp.json()["choices"][0]["message"]
                # reasoning models can burn the budget in thinking; fall back to it
                return (msg.get("content") or msg.get("reasoning_content") or "").strip()
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            last_error = e
            time.sleep(8.0)  # let the router finish evicting/loading slots
    raise last_error


def hyde_expand(query):
    """Hypothetical document: the chat model writes the archive note that would
    answer the query, and we embed that instead of the interrogative phrasing."""
    return chat(
        "Write one short hypothetical archival note (2-3 sentences, in German or English, "
        "like a Bundesarchiv file note) that would answer this question: " + query +
        "\nOutput only the note, no preamble."
    )



# Q&A tuning: prepended to queries only, never to indexed documents.
# EmbeddingGemma's documented QA prompt (huggingface.co/google/embeddinggemma-300m):
#   "task: question answering | query: " — bge-m3 needs no prefix, so default
# switches on the embed model.
QUERY_PREFIX = os.environ.get(
    "QUERY_PREFIX",
    "task: question answering | query: " if "embeddinggemma" in os.environ.get("EMBED_MODEL", "") else "",
)
SPLIT_WORDS = 400        # files longer than this get window-split
CHUNK_WORDS = 200        # window size for the long tail
CHUNK_OVERLAP = 40
RECALL_K = 20            # FAISS candidates before rerank
TOP_K = 5


# ===== Keyword layer (multilingual BM25 over normalized text) =====
# The archive's OCR splits words across lines ("restitu-tion") and mixes
# German/French/English; normalization repairs the splits and folds accents
# so string matching works. The gazetteer expands query terms across the
# archive's three languages (query side only; the corpus is indexed as-is).

def normalize_text(text: str) -> str:
    text = re.sub(r"(\w)-[ \t]*\n[ \t]*(\w)", r"\1\2\n", text)  # de-hyphenate line breaks
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))  # strip accents/umlauts
    text = text.lower().replace("ß", "ss")
    return text


def stem_de(word: str) -> str:
    """Light German/English suffix stripper (not a real stemmer): collapses
    judischen/judischem/judischer -> judisch, Gemälden -> gemald etc."""
    w = word
    if len(w) >= 7:
        for suf in ("ischen", "ischem", "ischer", "isches", "ung", "ungen"):
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
    if len(w) >= 5:
        for suf in ("chen", "en", "em", "er", "es", "st", "nd"):
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
    if len(w) >= 5 and w.endswith("e") and not w.endswith(("ee", "ie")):
        w = w[:-1]
    if len(w) >= 4 and w.endswith("e") and not w.endswith(("ee", "ie")):
        w = w[:-1]
    return w


def tokenize(text: str):
    return [t for t in re.split(r"[^\w.]+", text) if len(t) >= 2]


# canonical term -> equivalents in all archive languages (normalized form)
GAZETTEER = {
    "gemalde": ["bild", "bilder", "painting", "paintings", "tableau", "tableaux"],
    "ruckgabe": ["restituiert", "restituierte", "ruckerstattung", "restitution", "restituted", "restitue", "restituee"],
    "returned": ["ruckgabe", "restituiert", "restitution", "restituted", "restitue"],
    "sammelpunkt": ["collecting point", "point de collecte"],
    "kunst": ["kunstwerke", "art", "oeuvre", "oeuvres"],
    "zeichnung": ["drawing", "drawings", "dessin"],
    "liste": ["list"],
    "sammlung": ["collection"],
    "versteigerung": ["auction", "vente"],
    "handler": ["dealer", "dealers", "kunsthändler"],
    "judisch": ["jewish", "judische", "judischen", "judischem", "judischer", "jude", "juden"],
    "jewish": ["judisch", "judische", "judischen", "judischem", "judischer", "jude", "juden"],
    "sammlung": ["collection", "besitz", "privatbesitz", "besitzer", "eigentum"],
}

def gazetteer_forms(term: str):
    """All normalized gazetteer forms of a term, including itself, extended
    with their stems — used for highlighting translations across languages."""
    nt = normalize_text(term)
    forms = {nt}
    for canon, eqs in GAZETTEER.items():
        group = {normalize_text(canon)} | {normalize_text(e) for e in eqs}
        if nt in group:
            forms |= {stem_de(f) for f in group} | group
    return forms


def matched_terms(query_terms, hit_text: str):
    """Query terms and their gazetteer equivalents whose stems actually occur
    in this hit — inflection-tolerant and cross-lingual."""
    hit_stems = {stem_de(t) for t in tokenize(normalize_text(hit_text))}
    matched = []
    for t in query_terms:
        for form in sorted(gazetteer_forms(t)):
            if stem_de(form) in hit_stems and form not in matched:
                matched.append(form)
    return matched


def gazetteer_terms(tokens):
    """Expand query tokens with multilingual equivalents."""
    out = []
    norm_tokens = set()
    for t in tokens:
        nt = normalize_text(t)
        if len(nt) >= 2:
            norm_tokens.add(nt)
    for nt in norm_tokens:
        out.append(nt)
    for canon, eqs in GAZETTEER.items():
        forms = {normalize_text(canon)} | {normalize_text(e) for e in eqs}
        if nt in forms:
            out.extend(forms)
    return out


class BM25:
    def __init__(self, docs_tokens):
        # stem at index time (documents were already stemmed by get_bm25)
        self.docs = docs_tokens
        self.n = len(docs_tokens)
        self.avgdl = sum(len(d) for d in docs_tokens) / max(self.n, 1)
        self.df = {}
        for d in docs_tokens:
            for t in set(d):
                self.df[t] = self.df.get(t, 0) + 1

    def score(self, query_tokens, idx):
        """BM25 score of doc idx against query tokens."""
        doc = self.docs[idx]
        dl = len(doc)
        if not dl:
            return 0.0
        k1, b = 1.5, 0.75
        s = 0.0
        tf = {}
        for t in doc:
            tf[t] = tf.get(t, 0) + 1
        for t in set(query_tokens):
            f = tf.get(t, 0)
            if not f:
                continue
            idf = math.log(1 + (self.n - self.df.get(t, 0) + 0.5) / (self.df.get(t, 0) + 0.5))
            s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / self.avgdl))
        return s


_bm25_cache = {}


def get_bm25():
    """BM25 over the current index dir's chunks, built once per process."""
    if INDEX_DIR not in _bm25_cache:
        docs = []
        meta = []
        for l in META_PATH.read_text(encoding="utf-8").splitlines():
            m = json.loads(l)
            meta.append(m)
            docs.append([stem_de(t) for t in tokenize(normalize_text(m["text"]))])
        _bm25_cache[INDEX_DIR] = (BM25(docs), meta)
    return _bm25_cache[INDEX_DIR]


def keyword_search(query, top_k=RECALL_K):
    """Top chunks by normalized (stemmed, gazetteer-expanded) BM25."""
    bm25, meta = get_bm25()
    q_tokens = [stem_de(t) for t in gazetteer_terms(tokenize(normalize_text(query)))]
    scores = [(bm25.score(q_tokens, i), i) for i in range(bm25.n)]
    scores.sort(key=lambda x: -x[0])
    return [
        {"file": meta[i]["file"], "text": meta[i]["text"], "bm25_score": round(s, 4)}
        for s, i in scores[:top_k] if s > 0
    ]


def chunk_text(text: str):
    words = text.split()
    if len(words) <= SPLIT_WORDS:
        return [text]
    step = CHUNK_WORDS - CHUNK_OVERLAP
    return [" ".join(words[i:i + CHUNK_WORDS]) for i in range(0, len(words), step)]


def embed_texts(texts):
    vectors = []
    batch_size = 16
    with httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
        for i in range(0, len(texts), batch_size):
            batch = texts[i:i + batch_size]
            last_error = None
            for attempt in range(3):
                try:
                    resp = client.post(
                        f"{LLAMA_SERVER_URL}/v1/embeddings",
                        json={"model": EMBED_MODEL, "input": batch},
                    )
                    resp.raise_for_status()
                    data = sorted(resp.json().get("data", []), key=lambda d: d.get("index", 0))
                    vectors.extend(item["embedding"] for item in data)
                    last_error = None
                    break
                except (httpx.HTTPError, ValueError) as e:
                    last_error = e
                    if not isinstance(e, httpx.ConnectError) and attempt < 2:
                        time.sleep(8.0)
            if last_error is not None:
                raise last_error
            print(f"  embedded {min(i + batch_size, len(texts))}/{len(texts)}")
    arr = np.asarray(vectors, dtype=np.float32)
    global EMBED_DIM
    if EMBED_DIM is None:
        EMBED_DIM = arr.shape[1]
    if arr.shape != (len(texts), EMBED_DIM):
        raise RuntimeError(f"Embedding shape mismatch: {arr.shape}")
    faiss.normalize_L2(arr)
    return arr


def rerank(query, candidates):
    payload = {
        "model": RERANK_MODEL,
        "query": query,
        "documents": [" ".join(c["text"].split()[:CHUNK_WORDS]) for c in candidates],
        "top_n": len(candidates),
    }
    for attempt in range(3):
        try:
            with httpx.Client(timeout=httpx.Timeout(60.0, connect=5.0)) as client:
                resp = client.post(f"{RERANK_SERVER_URL}/v1/rerank", json=payload)
                resp.raise_for_status()
                results = resp.json().get("results") or []
            ranked = []
            for r in sorted(results, key=lambda x: -float(x.get("relevance_score") or 0.0)):
                i = r.get("index")
                if isinstance(i, int) and 0 <= i < len(candidates):
                    c = dict(candidates[i])
                    c["rerank_score"] = round(float(r.get("relevance_score") or 0.0), 4)
                    ranked.append(c)
            return ranked or None
        except (httpx.HTTPError, ValueError):
            time.sleep(8.0)  # router may be evicting the chat model to load the reranker
    return None  # fall back to dense order


def build():
    INDEX_DIR.mkdir(exist_ok=True)
    chunks = []  # (chunk_id, source_file, text)
    for d in DIRS:
        for f in sorted(d.glob("*.json")):
            data = json.loads(f.read_text(encoding="utf-8"))
            if data.get("include") is False:
                continue
            text = (data.get("transcriptie") or "").strip()
            if not text:
                continue
            for piece in chunk_text(text):
                chunks.append((len(chunks), f.name, piece))
    print(f"{len(chunks)} chunks from {sum(1 for _ in chunks)} files")

    vectors = embed_texts([c[2] for c in chunks])

    index = faiss.IndexIDMap2(faiss.IndexFlatIP(EMBED_DIM))
    index.add_with_ids(vectors, np.array([c[0] for c in chunks], dtype=np.int64))
    tmp = INDEX_PATH.with_name(INDEX_PATH.name + ".tmp")
    faiss.write_index(index, str(tmp))
    tmp.replace(INDEX_PATH)
    with META_PATH.open("w", encoding="utf-8") as fh:
        for cid, fname, text in chunks:
            fh.write(json.dumps({"id": cid, "file": fname, "text": text}, ensure_ascii=False) + "\n")
    print(f"index saved: {INDEX_PATH} ({index.ntotal} vectors)")


def search(query, top_k=TOP_K, use_rerank=True, use_hyde=False, use_keywords=True, use_unify=True):
    index = faiss.read_index(str(INDEX_PATH))
    meta = {m["id"]: m for m in (json.loads(l) for l in META_PATH.read_text(encoding="utf-8").splitlines())}
    queries = unify_query(query) if use_unify else [query]
    if use_hyde:
        queries = queries + [hyde_expand(query)]
    q = embed_texts([QUERY_PREFIX + x for x in queries])
    candidates, seen = [], set()
    for qi in range(q.shape[0]):
        dists, ids = index.search(q[qi:qi + 1], RECALL_K)
        for d, i in zip(dists[0], ids[0]):
            if i in meta and meta[i]["file"] not in seen:
                seen.add(meta[i]["file"])
                candidates.append({"file": meta[i]["file"], "text": meta[i]["text"], "dense_score": round(float(d), 4)})
    if use_keywords:
        by_file = {c["file"]: c for c in candidates}
        for kw in keyword_search(query):
            if kw["file"] in by_file:
                by_file[kw["file"]]["bm25_score"] = kw["bm25_score"]
            else:
                kw["dense_score"] = None
                candidates.append(kw)
                by_file[kw["file"]] = kw
    if use_rerank:
        # rerank per language variant, merge by max score: reranking with only the
        # input-language query would reintroduce the language bias we unified away
        best = {}
        for uq in (queries if use_unify else [query]):
            r = rerank(uq, candidates)
            if r:
                for c in r:
                    if c["file"] not in best or c.get("rerank_score", -1e9) > best[c["file"]].get("rerank_score", -1e9):
                        best[c["file"]] = c
        ranked = sorted(best.values(), key=lambda c: -c.get("rerank_score", 0)) if best else None
        ranked = ranked or candidates
    else:
        ranked = candidates
    return ranked[:top_k]


def search_multitrack(query, top_k=TOP_K, gen_model=None, track_k=10,
                      pool_k=RECALL_K, use_rerank=True, expansion=None):
    """Three-track multilingual search: the query is translated into DE/EN/FR with
    a per-language keyword list; each track runs dense + BM25 and is fused by RRF;
    the three track lists are fused by cross-track RRF into a candidate pool, which
    is reranked with the original query. Removes input-language steering."""
    index = faiss.read_index(str(INDEX_PATH))
    meta = {m["id"]: m for m in (json.loads(l) for l in META_PATH.read_text(encoding="utf-8").splitlines())}
    expansion = expansion or expand_multilingual(query, model=gen_model)
    langs = list(expansion.keys())
    qvecs = embed_texts([QUERY_PREFIX + expansion[l]["query"] for l in langs])
    pool, track_lists = {}, []
    for li, lang in enumerate(langs):
        dists, ids = index.search(qvecs[li:li + 1], RECALL_K)
        dense_files = []
        for d, i in zip(dists[0], ids[0]):
            if i in meta:
                f = meta[i]["file"]
                dense_files.append(f)
                pool.setdefault(f, {"file": f, "text": meta[i]["text"],
                                    "dense_score": round(float(d), 4)})
        kw_query = expansion[lang]["query"] + " " + " ".join(expansion[lang]["keywords"])
        kw_files = []
        for kw in keyword_search(kw_query, top_k=RECALL_K):
            f = kw["file"]
            kw_files.append(f)
            if f in pool:
                pool[f].setdefault("bm25_score", kw["bm25_score"])
            else:
                pool[f] = {"file": f, "text": kw["text"], "bm25_score": kw["bm25_score"]}
        fused, _ = rrf_merge([dense_files, kw_files])
        track_lists.append(fused[:track_k])
    fused, scores = rrf_merge(track_lists)
    for f in fused:
        if f in pool:
            pool[f]["rrf_score"] = round(scores[f], 5)
    ordered = [f for f in fused if f in pool] + [f for f in pool if f not in scores]
    candidates = [pool[f] for f in ordered[:pool_k]]
    if use_rerank:
        # rerank per language variant and merge by max score: reranking with only
        # the input-language query would reintroduce the language bias
        best = {}
        for lang in langs:
            r = rerank(expansion[lang]["query"], candidates)
            if r:
                for c in r:
                    if c["file"] not in best or c.get("rerank_score", -1e9) > best[c["file"]].get("rerank_score", -1e9):
                        best[c["file"]] = c
        ranked = sorted(best.values(), key=lambda c: -c.get("rerank_score", 0)) if best else \
            sorted(candidates, key=lambda c: -c.get("rrf_score", 0.0))
    else:
        ranked = sorted(candidates, key=lambda c: -c.get("rrf_score", 0.0))
    return ranked[:top_k]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if sys.argv[1] == "build":
        build()
    elif sys.argv[1] == "search":
        flags = {a for a in sys.argv[3:] if a.startswith("--")}
        args = [a for a in sys.argv[3:] if not a.startswith("--") and "=" not in a]
        gen_model = None
        for a in sys.argv[3:]:
            if a.startswith("--gen-model="):
                gen_model = a.split("=", 1)[1]
            elif a == "--nmt":
                gen_model = "nmt"
        if "--mtrack" in flags:
            hits = search_multitrack(sys.argv[2], int(args[0]) if args else TOP_K,
                                     gen_model=gen_model,
                                     use_rerank="--no-rerank" not in flags)
        else:
            hits = search(sys.argv[2], int(args[0]) if args else TOP_K,
                          use_rerank="--no-rerank" not in flags,
                          use_hyde="--hyde" in flags,
                          use_keywords="--no-keywords" not in flags,
                          use_unify="--no-unify" not in flags)
        for c in hits:
            score = c.get("rerank_score", c.get("rrf_score", c.get("dense_score") or c.get("bm25_score")))
            print(f"[{score}] {c['file']}: {' '.join(c['text'].split()[:40])}...")
