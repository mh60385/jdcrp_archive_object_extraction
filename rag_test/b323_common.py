#!/usr/bin/env python3
"""Shared helpers for the B 323 search code: router chat with retry, batched
embedding, text normalization, JSON extraction, and eval helpers shared by
the retrieval-loop modules and eval scripts."""
import ast
import json
import os
import re
import time
import unicodedata

import httpx
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CHUNKS_PATH = os.path.join(HERE, "chunks.jsonl")
EVAL_LOGS = os.path.join(HERE, "eval_logs")


def chat(server_url, prompt, max_tokens=300, model=None):
    """Chat completion against the llama.cpp router, 3x retry with backoff —
    the router's slot eviction breaks in-flight requests while it swaps models."""
    last_error = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
                resp = client.post(
                    f"{server_url}/v1/chat/completions",
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": max_tokens,
                        "chat_template_kwargs": {"enable_thinking": False},
                    },
                )
                resp.raise_for_status()
                msg = resp.json()["choices"][0]["message"]
                return (msg.get("content") or msg.get("reasoning_content") or "").strip()
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
            last_error = e
            time.sleep(8.0)
    raise last_error


def embed_texts(server_url, texts, model=None):
    """Embed texts in one batched call, L2-normalized for cosine/IP search."""
    vectors = []
    with httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
        last_error = None
        for attempt in range(3):
            try:
                resp = client.post(
                    f"{server_url}/v1/embeddings",
                    json={"model": model, "input": texts},
                )
                resp.raise_for_status()
                data = sorted(resp.json().get("data", []), key=lambda d: d.get("index", 0))
                vectors = [item["embedding"] for item in data]
                last_error = None
                break
            except (httpx.HTTPError, ValueError) as e:
                last_error = e
                time.sleep(8.0)
        if last_error is not None:
            raise last_error
    arr = np.asarray(vectors, dtype=np.float32)
    faiss_normalize(arr)
    return arr


def faiss_normalize(arr):
    import faiss
    faiss.normalize_L2(arr)
    return arr


def normalize_text(text):
    """De-hyphenate, strip accents, lowercase; keeps ß->ss (same as b323_rag)."""
    text = re.sub(r"(\w)-[ \t]*\n[ \t]*(\w)", r"\1\2\n", text)
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower().replace("ß", "ss")


def extract_json(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def load_pipeline_top5():
    """Parse the '30-query bank' section of mtrack_final.log:
    'Q12: <query>' followed by '  file(score,ev=1) | ...'"""
    top5 = {}
    cur = None
    in_bank = False
    for line in open(os.path.join(EVAL_LOGS, "mtrack_final.log"), encoding="utf-8"):
        if "30-query bank" in line:
            in_bank = True
            continue
        if in_bank:
            m = re.match(r"^Q(\d+): (.*)$", line)
            if m:
                cur = int(m.group(1))
                top5[cur] = {"q": m.group(2).strip(), "files": []}
                continue
            m = re.match(r"^  (\S+)", line)
            if m and cur:
                for tok in line.split("|"):
                    f = tok.strip().split("(")[0]
                    if f:
                        top5[cur]["files"].append(f)
                cur = None
    return top5


def aktenzeichen_to_src():
    """'B 323/510 Bl. 224' -> 'B_323_510_0224' via chunks.jsonl source_file."""
    m = {}
    with open(CHUNKS_PATH, encoding="utf-8") as f:
        for line in f:
            c = json.loads(line)
            src = c.get("source_file", "").replace(".json", "")
            if src and c.get("aktenzeichen"):
                m[c["aktenzeichen"]] = src
    return m


def bank_queries():
    """The 30-query bank, parsed out of b323_eval_hybrid.py QUERIES."""
    src = open(os.path.join(HERE, "b323_eval_hybrid.py"), encoding="utf-8").read()
    m = re.search(r"^QUERIES\s*=\s*(\[.*?\])\s*$", src, re.S | re.M)
    return ast.literal_eval(m.group(1))


def pick_subset(bank_path=os.path.join(EVAL_LOGS, "grep_loop_bank.json")):
    """10-query eval subset: 5 with overlap>=3/5 and 5 with overlap<=1/5
    from the qwen3.5-2b bank run."""
    bank = json.load(open(bank_path, encoding="utf-8"))
    good = sorted((k for k, v in bank.items() if v["overlap"] >= 3),
                  key=lambda k: -bank[k]["overlap"])[:5]
    bad = sorted((k for k, v in bank.items() if v["overlap"] <= 1),
                 key=lambda k: bank[k]["overlap"])[:5]
    return [bank[k]["q"] for k in sorted(good + bad, key=int)]
