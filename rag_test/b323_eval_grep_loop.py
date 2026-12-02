#!/usr/bin/env python3
"""Run the agentic grep loop over the 30-query bank and compare its top-5
files against the recorded multitrack pipeline top-5 (eval_logs/mtrack_final.log,
the hand-judged bank). No gold labels exist, so agreement with the established
pipeline + keyword-evidence is the comparison metric.

Writes eval_logs/grep_loop_bank.log and eval_logs/grep_loop_bank.json.
"""
import ast
import contextlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import b323_common as bc
import b323_grep_loop as gl
from b323_common import aktenzeichen_to_src, load_pipeline_top5

LOG = os.path.join(HERE, "eval_logs", "grep_loop_bank.log")
OUT = os.path.join(HERE, "eval_logs", "grep_loop_bank.json")


def main():
    queries = bc.bank_queries()
    pipe = load_pipeline_top5()
    to_src = aktenzeichen_to_src()
    results = {}
    n_overlap = 0
    n_pipe = 0
    with open(LOG, "w", encoding="utf-8") as log:
        log.write(f"grep-loop bank vs multitrack pipeline, model={gl.AGENT_MODEL}\n\n")
        for i, q in enumerate(queries, 1):
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    ranked = gl.run(q)
                top5 = [to_src.get(f, f) for f, _ in ranked[:5]]
                rounds_log = buf.getvalue()
                n_rounds = rounds_log.count("=== round")
            except Exception as e:
                top5 = []
                n_rounds = -1
                log.write(f"Q{i}: ERROR {e}\n")
            ref = pipe.get(i, {}).get("files", [])[:5]
            overlap = len(set(top5) & set(ref))
            n_overlap += overlap
            n_pipe += len(ref)
            results[i] = {"q": q, "grep_top5": top5, "pipe_top5": ref,
                          "overlap": overlap, "rounds": n_rounds}
            log.write(f"Q{i}: rounds={n_rounds} overlap={overlap}/5\n  q: {q}\n"
                      f"  grep: {' | '.join(top5)}\n  pipe: {' | '.join(ref)}\n\n")
            log.flush()
            print(f"Q{i}/{len(queries)} rounds={n_rounds} overlap={overlap}/5", flush=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    print(f"\nTOTAL overlap with pipeline top-5: {n_overlap}/{n_pipe} "
          f"({round(100*n_overlap/max(n_pipe,1))}%)")
    print(f"log: {LOG}\njson: {OUT}")


if __name__ == "__main__":
    main()
