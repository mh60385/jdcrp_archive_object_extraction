#!/usr/bin/env python3
"""Cross-lingual abstraction probe for embedding servers.

    python3 b323_probe.py <base_url> <model> [query_prefix] [doc_prefix]

Measures: (a) cosine between the SAME question in EN/DE/FR (want ~1.0);
(b) cross-language question->doc ranking against relevant vs irrelevant docs.
"""
import json
import math
import sys
import urllib.request


def embed(base, model, texts, prefix=""):
    body = json.dumps({"model": model, "input": [prefix + t for t in texts]}).encode()
    req = urllib.request.Request(f"{base}/v1/embeddings", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.load(r)
    embs = sorted(d["data"], key=lambda x: x["index"])
    return [e["embedding"] for e in embs]


def cos(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


Q = {
    "EN": "Which paintings were restituted to France in 1946 and 1947?",
    "DE": "Welche Gemälde wurden 1946 und 1947 nach Frankreich restituiert?",
    "FR": "Quels tableaux ont été restitués à la France en 1946 et 1947 ?",
}
# real archive texts: German restitution list, French list, irrelevant bank letter
DOC_DE_REL = 'Anlage zu: 457-09-22 (53) E TVK 527/53 1.) Burkmair "Herrenportrait" Öl/Holz, 27 x 18 cm = Mü. 32323 (25.3.1947 nach Frankreich restituiert) 2.) W. Mieris "Der Zwiebelverkäufer" Öl/Holz 39x32 cm = Mü. 32324 (30.10.1946 nach Frankreich restituiert)'
DOC_FR_REL = "Ces derniers tableaux ne sont pas ceux qui furent acquis par le Walraff-Richartz-Museum. Les oeuvres d'art restituées à la France en 1946 comprenaient des tableaux de maîtres anciens"
DOC_IRREL = "Norddeutsche Kreditbank Aktiengesellschaft Telegr.-Adresse: Nordkredit Konto: Landeszentralbank Nr. 21/38 Postscheck-Konto: Hamburg"

base, model = sys.argv[1], sys.argv[2]
qprefix = sys.argv[3] if len(sys.argv) > 3 else ""
dprefix = sys.argv[4] if len(sys.argv) > 4 else ""

qv = embed(base, model, list(Q.values()), qprefix)
dv = embed(base, model, [DOC_DE_REL, DOC_FR_REL, DOC_IRREL], dprefix)

print(f"### {model}")
pairs = [("EN", "DE"), ("EN", "FR"), ("DE", "FR")]
for a, b in pairs:
    print(f"  cos({a},{b}): {round(cos(qv[list(Q).index(a)], qv[list(Q).index(b)]), 3)}")

for lang in Q:
    q = qv[list(Q).index(lang)]
    scores = [round(cos(q, d), 3) for d in dv]
    ranked = ["DE_rel", "FR_rel", "IRREL"]
    order = [x for _, x in sorted(zip(scores, ranked), reverse=True)]
    print(f"  q_{lang} ranks: {order}  scores={scores}")
