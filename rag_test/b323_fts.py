#!/usr/bin/env python3
"""SQLite FTS5 index over the b323 chunks, with normalized text for matching.

    python3 b323_fts.py build     # builds b323_index_eg/fts.db (or $INDEX_DIR)
"""
import json
import os
import sqlite3
from pathlib import Path

from b323_rag import normalize_text, stem_de, INDEX_DIR

DB_PATH = INDEX_DIR / "fts.db"


def stemmed_tokens(text: str) -> str:
    """Stemmed token stream for FTS5 — inflection matches (judischen -> judisch)."""
    import re
    return " ".join(stem_de(t) for t in re.split(r"[^\w]+", normalize_text(text)) if t)


def build():
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "CREATE VIRTUAL TABLE chunks USING fts5("
        "file UNINDEXED, chunk_id UNINDEXED, text, norm, tokenize='unicode61 remove_diacritics 2')"
    )
    rows = []
    for line in (INDEX_DIR / "chunks.jsonl").read_text(encoding="utf-8").splitlines():
        m = json.loads(line)
        rows.append((m["file"], str(m["id"]), m["text"], stemmed_tokens(m["text"])))
    conn.executemany("INSERT INTO chunks(file, chunk_id, text, norm) VALUES (?, ?, ?, ?)", rows)
    conn.commit()
    print(f"fts5 index: {DB_PATH} ({len(rows)} rows)")
    conn.close()


def fts_search(terms, top_k=10):
    """BM25-ranked FTS5 match over the stemmed column; terms get stemmed too."""
    if not terms:
        return []
    stemmed = []
    for t in terms:
        for part in t.split():
            stemmed.append(stem_de(part.replace('"', "")))
    if not stemmed:
        return []
    match = " OR ".join('"' + s + '"*' for s in stemmed)
    conn = sqlite3.connect(DB_PATH)
    cur = conn.execute(
        "SELECT file, chunk_id, text, bm25(chunks) AS score FROM chunks "
        "WHERE norm MATCH ? ORDER BY score LIMIT ?",
        (match, top_k),
    )
    rows = [
        {"file": f, "chunk_id": int(cid), "text": t, "fts_score": round(-s, 4)}
        for f, cid, t, s in cur.fetchall()
    ]
    conn.close()
    return rows


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        build()
