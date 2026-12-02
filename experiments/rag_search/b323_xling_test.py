#!/usr/bin/env python3
"""Cross-lingual bias test: same question in EN/DE/FR, bge-m3 dense + rerank only."""
from b323_rag import search

QS = {
    "EN": "Which paintings were restituted to France in 1946 and 1947?",
    "DE": "Welche Gemälde wurden 1946 und 1947 nach Frankreich restituiert?",
    "FR": "Quels tableaux ont été restitués à la France en 1946 et 1947 ?",
    "EN2": "paintings returned to the former owner Max Brings Wiesbaden",
    "DE2": "Bilder an den früheren Besitzer Max Brings Wiesbaden zurückgegeben",
}

results = {}
for name, q in QS.items():
    print(f"### {name}: {q}", flush=True)
    hits = search(q, top_k=5, use_rerank=True, use_keywords=False)
    results[name] = [h["file"] for h in hits]
    for h in hits:
        s = h.get("rerank_score", h.get("dense_score"))
        print(f"  {round(s, 3)} {h['file']}: {' '.join(h['text'].split())[:70]}", flush=True)

def jaccard(a, b):
    a, b = set(a), set(b)
    return round(len(a & b) / max(len(a | b), 1), 2)

print("\noverlap EN/DE:", jaccard(results["EN"], results["DE"]), flush=True)
print("overlap EN/FR:", jaccard(results["EN"], results["FR"]), flush=True)
print("overlap DE/FR:", jaccard(results["DE"], results["FR"]), flush=True)
print("overlap EN2/DE2:", jaccard(results["EN2"], results["DE2"]), flush=True)
print("DONE", flush=True)
