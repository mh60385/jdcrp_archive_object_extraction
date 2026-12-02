#!/usr/bin/env python3
"""Plain SQLite LIKE index: docs(file, chunk_id, norm_raw). Substring matching."""
import json
import sqlite3

from b323_rag import normalize_text, INDEX_DIR

DB_PATH = INDEX_DIR / "kw.db"


def build():
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    conn.execute("CREATE TABLE docs(file TEXT, chunk_id INTEGER, norm_raw TEXT)")
    rows = []
    for line in (INDEX_DIR / "chunks.jsonl").read_text(encoding="utf-8").splitlines():
        m = json.loads(line)
        rows.append((m["file"], m["id"], normalize_text(m["text"])))
    conn.executemany("INSERT INTO docs VALUES (?, ?, ?)", rows)
    conn.commit()
    conn.close()
    print(f"kw.db: {len(rows)} rows")


def like_search(terms, top_k=10):
    """Substring %term% matching, scored by term rarity (log N/df) summed."""
    if not terms:
        return []
    conn = sqlite3.connect(DB_PATH)
    n = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    scores = {}
    for t in terms:
        t = t.strip().lower()
        if len(t) < 3:
            continue
        rows = conn.execute(
            "SELECT file, chunk_id FROM docs WHERE norm_raw LIKE ?", (f"%{t}%",)
        ).fetchall()
        if not rows:
            continue
        weight = (n / len(rows)) ** 0.5  # rarity: rare matches count more
        for file, cid in rows:
            key = (file, cid)
            scores[key] = scores.get(key, 0.0) + weight
    conn.close()
    ranked = sorted(scores.items(), key=lambda x: -x[1])[:top_k]
    texts = {}
    for line in (INDEX_DIR / "chunks.jsonl").read_text(encoding="utf-8").splitlines():
        m = json.loads(line)
        texts[(m["file"], m["id"])] = m["text"]
    return [
        {"file": f, "chunk_id": cid, "text": texts[(f, cid)], "kw_score": round(s, 3)}
        for (f, cid), s in ranked
    ]


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        build()
