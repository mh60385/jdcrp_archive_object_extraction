# Handover — B 323 extraction pipeline

One deterministic pipeline, one evaluation reference, one research folder.
Last updated: 2026-12-02. Rules version in outputs: `2026-12-01.e`.

## The pipeline (what ships)

```
archive B323/ (read-only, 834 OCR pages)
   │
   ▼  b323_objectid.py      deterministic regex → derived/object_refs_*.jsonl
   ▼  b323_shipments.py     deterministic regex → derived/shipments_*.jsonl
   │                          (movement events, destinations, places, owners,
   │                           all with spans + snippets)
   ▼  b323_audit.py         independent process, no imports from the extractors:
   │                        every snippet re-verified against source text,
   │                        fuzzy threshold 0.85; failures flagged, none silently
   ▼  b323_check.py         25 integrity checks (archive untouched, layers agree,
                            byte-identical reruns, sheet intact)
```

Evaluation reference (how we know it's right):

```
b323_recon.py --prep      → derived/recon_input_*.jsonl  (50-page stratified sample)
   agent reads the pages  → derived/recon_agent_*.jsonl (per-page judgments + quotes)
b323_recon.py --compare   → derived/recon_compare_*.jsonl (field-level agreement)
   50 pages vs rules .e: movement 90%, place 96%, destination 54% (exact-list),
   owner 52% (beta field, name-level judgment needs page-level baseline)
b323_validate.py          → 50-page TSV with blank human columns (human check
                            still not done — out of scope for the POC)
```

## Rules of the road

- Archive is read-only; derived data lives only in `derived/`.
- Every claim carries a verbatim span + snippet; the audit re-verifies all of them.
- Changes are rules-versioned commits (`2026-12-01.a` → `.e`); reruns byte-identical.
- Say plainly that the patterns were AI-drafted and hand-corrected; the tool is
  offline and deterministic.

## Commands

```
python3 b323_objectid.py && python3 b323_shipments.py   # rebuild layers
python3 b323_validate.py                               # rebuild the 50-page sheet
python3 b323_check.py                                  # expect 25/25 PASS
python3 b323_audit.py                                  # expect 834/834 PASS
python3 b323_recon.py --prep / --compare               # agent reference pass
```

## research/

Parked experiments, kept for the record (all in git history and `research/BENCHMARKS.md`):

- Model passes over the sample via local llama.cpp (gemma4-e2b, granite-4.1-3b,
  llama-3.2-1b, qwen3.5-0.8b). Best measured model configuration: gemma two-stage
  (passage → page fallback), string-level destination F1 0.61 vs rules-alone 0.51.
  Tiny models (1B/0.8B) cannot decline and hallucinate destinations (P 0.29-0.30) —
  disqualified for provenance work.
- Three-stage rules→judge→reader harness (F1 0.47): the mechanical acceptance gate
  (quote must contain destination-prep + candidate, no origin-prep) is the useful
  part; full loop not yet better than two-stage.

Open directions if the model is revisited: file-level (Akte) aggregation for
cross-page recall; error-driven rule mining from the recon layer; per-field
routing (destinations = rules+gate, owners = page-level model); retrieval over
labeled sentences as candidate generator; grammar-constrained output.
