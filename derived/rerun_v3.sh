#!/bin/bash
# v3: re-run the 10 benchmark pages with the transfer-keyword prompt.
cd /home/deadbod/projects/jdcrp || exit 1
DOCS="B_323_509_0005,B_323_509_0043,B_323_510_0071,B_323_510_0194,B_323_510_0202,B_323_510_0366,B_323_511_0082,B_323_511_0109,B_323_511_0241,B_323_511_0436"
run() {
  echo "=== $* ==="
  python3 -m harness read --archive b323 --run 2026-12-03 --temp 0.0 \
      --model gemma4-e2b-instruct --docs "$DOCS" "$@"
}
run --tag v3_off
run --think --tag v3_on
echo V3_DONE
