#!/usr/bin/env python3
"""Chunk the B 323 OCR transcripts into JSONL with doc references.

Each chunk = one or more paragraphs joined to <= 1200 chars; never spans pages.
Output: chunks.jsonl
"""
import json, re, glob, os

MAX_CHARS = 1200
OUT = "chunks.jsonl"


def chunk_text(text):
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paras:
        return []
    chunks, cur, cur_len = [], [], 0
    for p in paras:
        if len(p) > MAX_CHARS:               # split overlong paragraph on word boundary
            if cur:
                chunks.append("\n\n".join(cur)); cur, cur_len = [], 0
            piece, out = "", []
            for w in p.split():
                if piece and len(piece) + 1 + len(w) > MAX_CHARS:
                    out.append(piece); piece = w
                else:
                    piece = (piece + " " + w).strip()
            if piece:
                out.append(piece)
            chunks.extend(out)
            continue
        if cur and cur_len + len(p) + 2 > MAX_CHARS:
            chunks.append("\n\n".join(cur)); cur, cur_len = [], 0
        cur.append(p); cur_len += len(p) + 2
    if cur:
        chunks.append("\n\n".join(cur))
    return chunks


def main():
    paths = sorted(glob.glob("B_323_*/B_323_*.json")) + sorted(glob.glob("B 323_*/B*_323_*.json"))
    pages, chunks_total = 0, 0
    with open(OUT, "w", encoding="utf-8") as out:
        for path in paths:
            base = os.path.basename(path)
            m = re.match(r"B[_ ]323_(\d{3})_(\d{4})", base)
            unit, sheet_no = m.group(1), int(m.group(2))
            d = json.load(open(path, encoding="utf-8"))
            refs = {
                "source_file": base,
                "archivale_einheit": f"B_323/{unit}",
                "blatt": sheet_no,
                "aktenzeichen": f"B 323/{unit} Bl. {sheet_no}",
                "ocr_konfidenz": d.get("betrouwbaarheid_score"),
                "ocr_modell": d.get("gebruikt_model"),
            }
            cs = chunk_text(d.get("transcriptie", ""))
            pages += 1
            for i, c in enumerate(cs, 1):
                rec = {"chunk_id": f"B_323/{unit}/{sheet_no:04d}#{i}",
                       "chunk_index": i, "n_chunks_page": len(cs),
                       "text": c, **refs}
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                chunks_total += 1
    print(f"{pages} pages -> {chunks_total} chunks written to {OUT}")


if __name__ == "__main__":
    main()
