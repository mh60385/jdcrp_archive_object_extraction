#!/bin/bash
# Re-run all morning model combos on the same 10 pages with the new harness
# (verbatim to_text gate + MAX_TOKENS 2048), sequentially, after v2_on lands.
cd /home/deadbod/projects/jdcrp || exit 1
DOCS="B_323_509_0005,B_323_509_0043,B_323_510_0071,B_323_510_0194,B_323_510_0202,B_323_510_0366,B_323_511_0082,B_323_511_0109,B_323_511_0241,B_323_511_0436"

# wait for the in-flight v2_on run to write all 17 segments
while [ "$(grep -c . derived/phase2_b323_2026-12-03_v2_on.jsonl 2>/dev/null || echo 0)" -lt 17 ]; do
  sleep 20
done
sleep 30   # let the writer exit cleanly

run() {
  echo "=== $* ==="
  python3 -m harness read --archive b323 --run 2026-12-03 --temp 0.0 \
      --docs "$DOCS" "$@"
}

run --model granite-4.1-3b-instruct --tag v2_gr_off
run --model llama-3.2-3b --tag v2_l3_off
run --model smollm3-3b --tag v2_sm_off
run --model smollm3-3b --think --tag v2_sm_on
run --model ministral-3b-instruct --tag v2_mi_off
run --model llama-3.2-1b-instruct --model-b gemma4-e2b-instruct --think --tag v2_combo_1bA_g4Bon
echo ALL_DONE
