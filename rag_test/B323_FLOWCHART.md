# B323 search — pipeline flow chart

```mermaid
flowchart TD
    Q["Researcher question<br/>(any language)"]

    Q --> EXP["Language model 'granite'<br/>1 call: translate into<br/>DE / EN / FR"]

    EXP --> TR_DE["DE question"]
    EXP --> TR_EN["EN question"]
    EXP --> TR_FR["FR question"]

    Q --> KW["Extract keywords<br/>(names, years, IDs like 'Mü. 32323')"]
    EXP --> KW

    subgraph T1["Track 1 — German"]
        TD_D["Dense search (Qwen3 embedding)<br/>top 20"]
        TD_K["Keyword search (BM25 + gazetteer)<br/>top 20"]
        TD_R["RRF merge"]
        TD_D --> TD_R
        TD_K --> TD_R
    end

    subgraph T2["Track 2 — English"]
        TE_D["Dense search (Qwen3 embedding)<br/>top 20"]
        TE_K["Keyword search (BM25 + gazetteer)<br/>top 20"]
        TE_R["RRF merge"]
        TE_D --> TE_R
        TE_K --> TE_R
    end

    subgraph T3["Track 3 — French"]
        TF_D["Dense search (Qwen3 embedding)<br/>top 20"]
        TF_K["Keyword search (BM25 + gazetteer)<br/>top 20"]
        TF_R["RRF merge"]
        TF_D --> TF_R
        TF_K --> TF_R
    end

    TR_DE --> T1
    TR_EN --> T2
    TR_FR --> T3
    KW --> T1
    KW --> T2
    KW --> T3

    TD_R -->|"top 10"| POOL
    TE_R -->|"top 10"| POOL
    TF_R -->|"top 10"| POOL
    POOL["Cross-track RRF fusion<br/>→ candidate pool (top 20)"]

    POOL --> RR1["Rerank vs DE question"]
    POOL --> RR2["Rerank vs EN question"]
    POOL --> RR3["Rerank vs FR question"]

    RR1 --> MAX["Merge: best rerank score per file"]
    RR2 --> MAX
    RR3 --> MAX

    MAX --> TOP5["Top 5 documents<br/>(bge-reranker-v2-m3 scores)"]
    TOP5 --> UI["Search results / Summarize"]
```

Same question typed in DE, EN or FR: the three tracks are retranslated to the
identical DE/EN/FR set, so the top 4 results come out identical regardless of
input language (measured 2026-11-19; see B323_MTRACK.md).
