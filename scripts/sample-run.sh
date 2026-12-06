#!/usr/bin/env bash
# The sample migration end to end, as CI runs it for the Pages site: a full load, the day-2 sync, the report and
# the eval. Every command's output goes to .carryover/transcript.txt for the site's Run page.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf .carryover
mkdir -p .carryover
run() {
  echo "\$ carryover $*" >> .carryover/transcript.txt
  uv run --quiet carryover "$@" 2>&1 | tee -a .carryover/transcript.txt
  echo >> .carryover/transcript.txt
}
run plan --show 0
run apply
run plan --delta data/sample/day2 --show 3
run apply
run apply
run report --check
run eval
