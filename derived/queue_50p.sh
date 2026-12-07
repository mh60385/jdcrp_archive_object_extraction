#!/bin/bash
# Queued behind rerun_combos.sh: 50-page deterministic sample with the new
# harness (gemma4-e2b, thinking off). Starts only when the combo queue drains.
cd /home/deadbod/projects/jdcrp || exit 1
while pgrep -f "rerun_combos.sh" > /dev/null; do sleep 60; done
while pgrep -f "harness read" > /dev/null; do sleep 60; done
echo "=== 50-page sample run starting ==="
python3 -m harness read --archive b323 --run 2026-12-03 --temp 0.0 \
    --model gemma4-e2b-instruct --sample 50 --tag v2_s50_off
echo S50_DONE
