#!/bin/bash
# CI helper: serve the demo from an empty folder and check the page loads.
set -eu
tmp="${RUNNER_TEMP:-$(mktemp -d)}"
export JOBHUNT_HOME="$tmp/jobautopilot-home"
mkdir -p "$tmp/empty" && cd "$tmp/empty"
jobhunt demo --no-open --port 8799 > "$tmp/demo.log" 2>&1 &
for _ in $(seq 1 90); do
  if curl -sf http://127.0.0.1:8799/ -o page.html; then break; fi
  sleep 2
done
if ! grep -q 'id="root"' page.html; then cat "$tmp/demo.log"; echo "demo page did not load"; exit 1; fi
echo "demo page served"
