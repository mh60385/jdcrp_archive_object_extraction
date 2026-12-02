#!/usr/bin/env python3
"""Same grep-loop eval on a 10-query subset, across several agent models.
Subset: 5 queries with overlap>=3/5 and 5 with overlap<=1/5 from the qwen3.5-2b
bank run. Models compared by overlap with the pipeline top-5 and mean rounds.
Writes eval_logs/grep_loop_models.{log,json}.
"""
import contextlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import b323_common as bc
import b323_grep_loop as gl
import b323_eval_grep_loop as ev

MODELS = ["granite-4.1-3b-instruct", "ministral-3b-instruct", "smollm3-3b", "qwen3.5-0.8b-instruct"]
LOG = os.path.join(HERE, "eval_logs", "grep_loop_models.log")
OUT = os.path.join(HERE, "eval_logs", "grep_loop_models.json")

pick_subset = bc.pick_subset


def main():
    queries = pick_subset()
    pipe = ev.load_pipeline_top5()
    to_src = ev.aktenzeichen_to_src()
    qnum = {q: k for k, v in pipe.items() for q in [v["q"]]}
    results = {}
    with open(LOG, "w", encoding="utf-8") as log:
        for model in MODELS:
            gl.AGENT_MODEL = model
            log.write(f"\n##### model={model}\n")
            tot_o, tot_n, rounds = 0, 0, []
            for q in queries:
                buf = io.StringIO()
                try:
                    with contextlib.redirect_stdout(buf):
                        ranked = gl.run(q)
                    top5 = [to_src.get(f, f) for f, _ in ranked[:5]]
                    nr = buf.getvalue().count("=== round")
                except Exception as e:
                    top5, nr = [], -1
                    log.write(f"  ERROR {e}\n")
                ref = pipe.get(int(qnum[q]), {}).get("files", [])[:5]
                o = len(set(top5) & set(ref))
                tot_o += o
                tot_n += len(ref)
                rounds.append(nr)
                log.write(f"  overlap={o}/5 rounds={nr}  {q[:70]}\n    grep: {' | '.join(top5)}\n")
                log.flush()
                print(f"{model} | {q[:40]}... overlap={o}/5 rounds={nr}", flush=True)
            results[model] = {"overlap_total": tot_o, "of": tot_n,
                              "mean_rounds": round(sum(rounds) / max(len(rounds), 1), 2)}
            log.write(f"== {model}: overlap {tot_o}/{tot_n} mean_rounds {results[model]['mean_rounds']}\n")
            print(f"== {model}: overlap {tot_o}/{tot_n} ({round(100*tot_o/tot_n)}%) mean_rounds {results[model]['mean_rounds']}", flush=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"queries": queries, "models": results}, f, ensure_ascii=False, indent=1)
    print(f"\njson: {OUT}")


if __name__ == "__main__":
    main()
