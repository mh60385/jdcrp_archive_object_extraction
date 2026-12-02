#!/usr/bin/env python3
"""Minimal search UI for the b323 archive index. No upload, no auth.

    python3 b323_server.py          # serves http://localhost:8010
"""
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from b323_rag import (
    search as rag_search,
    search_multitrack,
    TOP_K,
    normalize_text,
    matched_terms,
    chat,
    UNIFY_MODEL,
)

ROOT = Path(__file__).parent
PORT = 8010

app = FastAPI()

STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "you", "your", "how", "what",
    "which", "who", "when", "where", "why", "does", "did", "can", "could",
    "should", "would", "will", "that", "this", "these", "those", "there",
    "their", "with", "from", "about", "into", "over", "after", "not", "but",
    "der", "die", "das", "und", "ist", "nicht", "ein", "eine", "einer",
    "eines", "für", "auf", "von", "mit", "wie", "was", "wer", "wann",
    "warum", "welche", "welcher", "welches",
}


def query_terms(query: str):
    terms, seen = [], set()
    for t in re.split(r"[^\w]+", query.lower()):
        if len(t) < 3 or t in STOPWORDS or t in seen:
            continue
        seen.add(t)
        terms.append(t)
    return terms


class SearchRequest(BaseModel):
    query: str
    top_k: int = TOP_K
    multitrack: bool = True          # 3-language tracks + RRF fusion
    gen_model: str = UNIFY_MODEL     # chat model for translation + keywords


@app.post("/api/search")
def search(req: SearchRequest):
    if req.multitrack:
        hits = search_multitrack(req.query, top_k=req.top_k, gen_model=req.gen_model)
    else:
        hits = rag_search(req.query, top_k=req.top_k)
    q_terms = query_terms(req.query)
    results = []
    for c in hits:
        # highlight query terms AND their gazetteer equivalents found in this
        # hit (e.g. EN query marks DE words), so cross-lingual hits show their
        # actual evidence instead of nothing
        matched = matched_terms(q_terms, c["text"])
        results.append({
            "file": c["file"],
            "text": c["text"],
            "score": c.get("rerank_score", c.get("rrf_score", c.get("dense_score") or c.get("bm25_score"))),
            "match_terms": matched,
        })
    return {"results": results}


class SummarizeRequest(BaseModel):
    query: str
    results: list


SUMMARIZE_MODEL = "granite-4.1-3b-instruct"  # gemma4-e2b (2.9GB) won't co-load with the reranker on 8GB


@app.post("/api/summarize")
def summarize(req: SummarizeRequest):
    """Extractive, cited summary of the retrieved passages. Never free-answers."""
    ctx = "\n\n".join(
        f"[{r['file']}] {' '.join(r['text'].split())[:800]}" for r in req.results[:5]
    )
    prompt = (
        "You summarize search results from a WWII art-restitution archive (noisy OCR, "
        "German/French/English, with abbreviations: C.C.P./CCP = Central Collecting "
        "Point, TVK/Treuhandverwaltung = custodian office, MFA&A = Monuments Fine Arts "
        "& Archives).\n"
        "Rules:\n"
        "1. Use ONLY the passages below.\n"
        "2. Match by the question's ENTITIES (names, places, numbers, concepts), not "
        "exact wording — e.g. 'stolen' may appear as 'raub', 'abhandengekommen', "
        "'restituiert', 'looted'.\n"
        "3. Report what the passages DO say relevant to the question, quoting their "
        "words, with the source file in brackets.\n"
        "4. Only if NO passage touches the question's entities, reply exactly: "
        "'Not found in the retrieved documents.'\n"
        "5. Output only the summary, no preamble.\n\n"
        f"Question: {req.query}\n\nPassages:\n{ctx}"
    )
    text = chat(prompt, max_tokens=1500, model=SUMMARIZE_MODEL)
    return {"summary": text}


PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>B323 Archive Search</title>
<style>
  :root { color-scheme: dark; }
  body { font-family: system-ui, sans-serif; background: #14171c; color: #e6e8eb;
         max-width: 860px; margin: 40px auto; padding: 0 16px; }
  h1 { font-size: 20px; font-weight: 600; }
  .toolbar { display: flex; gap: 8px; margin: 16px 0 24px; }
  .toolbar input { flex: 1; padding: 10px 12px; border-radius: 8px; border: 1px solid #333a44;
                    background: #1c2027; color: #e6e8eb; font-size: 15px; }
  .toolbar button { padding: 10px 18px; border-radius: 8px; border: none; cursor: pointer;
                     background: #2f6fed; color: #fff; font-size: 15px; }
  .toolbar button:disabled { opacity: .5; cursor: default; }
  .result-card { background: #1c2027; border: 1px solid #2a303a; border-radius: 10px;
                  padding: 14px 16px; margin-bottom: 12px; }
  .result-head { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 6px; }
  .result-file { font-weight: 600; font-size: 14px; color: #9ec1ff; word-break: break-all; }
  .result-score { font-size: 12px; color: #8b93a1; white-space: nowrap; }
  .result-text { font-size: 14px; line-height: 1.5; color: #cfd4db; white-space: pre-wrap; }
  mark { background: #6b5b16; color: #ffe9a8; border-radius: 3px; padding: 0 1px; }
  .empty { color: #8b93a1; text-align: center; margin-top: 60px; }
</style>
</head>
<body>
<h1>B323 Archive Search</h1>
<div class="toolbar">
  <input id="q" placeholder="Search the indexed transcripts..." autofocus
         onkeydown="if(event.key==='Enter'){doSearch();}">
  <button id="btn" onclick="doSearch()">Search</button>
  <button id="sumBtn" onclick="doSummarize()" disabled>Summarize</button>
</div>
<div id="summary" style="display:none; background:#1c2027; border:1px solid #2f6fed; border-radius:10px; padding:14px 16px; margin-bottom:16px; font-size:14px; line-height:1.55; white-space:pre-wrap;"></div>
<div id="results"><div class="empty">Dense retrieval (bge-m3 + FAISS) reranked by bge-reranker-v2-m3. Any language works.</div></div>
<script>
const STOP = new Set(["the","and","for","are","was","were","you","your","how","what","which","who","when","where","why","does","did","can","could","should","would","will","that","this","these","those","there","their","with","from","about","into","over","after","not","but","der","die","das","und","ist","nicht","ein","eine","einer","eines","für","auf","von","mit","wie","was","wer","wann","warum","welche","welcher","welches"]);
function esc(s){const d=document.createElement('div');d.textContent=s;return d.innerHTML;}
function terms(q){const out=[];for(const t of q.toLowerCase().split(/[^\\w]+/)){if(t.length>=3&&!STOP.has(t)&&!out.includes(t))out.push(t);}return out;}
function highlight(escaped, ts){
  if(!ts.length) return escaped;
  const p = ts.map(t=>t.replace(/[.*+?^${}()|[\\]\\\\]/g,'\\\\$&')).join('|');
  try { return escaped.replace(new RegExp('(?<![\\\\p{L}\\\\p{N}])('+p+')(?![\\\\p{L}\\\\p{N}])','giu'),'<mark>$1</mark>'); }
  catch(e){ return escaped; }
}
async function doSearch(){
  const query = document.getElementById('q').value.trim();
  if(!query) return;
  const btn = document.getElementById('btn');
  const sumBtn = document.getElementById('sumBtn');
  btn.disabled = true; sumBtn.disabled = true;
  document.getElementById('summary').style.display = 'none';
  document.getElementById('results').innerHTML = '<div class="empty">Searching...</div>';
  try {
    const resp = await fetch('/api/search', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({query})});
    const data = await resp.json();
    if(!resp.ok) throw new Error(data.detail || 'Search failed');
    const hits = data.results || [];
    window._lastResults = hits; window._lastQuery = query;
    sumBtn.disabled = !hits.length;
    const ts = terms(query);
    document.getElementById('results').innerHTML = hits.length ? '' :
      '<div class="empty">No matches.</div>';
    for(const h of hits){
      const card = document.createElement('div');
      card.className = 'result-card';
      card.innerHTML = '<div class="result-head"><span class="result-file">'+esc(h.file)+
        '</span><span class="result-score">'+Number(h.score).toFixed(4)+'</span></div>'+
        '<div class="result-text">'+highlight(esc(h.text), h.match_terms)+'</div>';
      document.getElementById('results').appendChild(card);
    }
  } catch(e) {
    document.getElementById('results').innerHTML = '<div class="empty">Search failed: '+esc(e.message)+'</div>';
  } finally { btn.disabled = false; }
}
async function doSummarize(){
  const btn = document.getElementById('sumBtn');
  btn.disabled = true;
  const box = document.getElementById('summary');
  box.style.display = 'block';
  box.textContent = 'Summarizing...';
  try {
    const resp = await fetch('/api/summarize', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({query: window._lastQuery, results: window._lastResults})});
    const data = await resp.json();
    if(!resp.ok) throw new Error(data.detail || 'Summarize failed');
    box.textContent = data.summary || '(empty summary)';
  } catch(e) {
    box.textContent = 'Summarize failed: ' + e.message;
  } finally { btn.disabled = false; }
}
</script>
</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
def home():
    return PAGE


@app.get("/favicon.ico")
def favicon():
    return HTMLResponse("", status_code=204)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT)
