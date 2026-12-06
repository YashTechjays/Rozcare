#!/usr/bin/env bash
# Run scripted test calls, each against a fresh isolated backend (port 8001, empty store), so
# runs do not see each other's care-log entries and the demo store on :8000 is never touched.
#
#   scripts/test_caller/run_matrix.sh                 # the full matrix
#   scripts/test_caller/run_matrix.sh hi-quiet-web    # just the named runs
#
# Results: scripts/test_caller/results/<label>.json. Traces: $RUN_DIR/<label>/logs/calls/.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$HERE/../../backend"
RUN_DIR="${RUN_DIR:-${TMPDIR:-/tmp}/rozcare-test-runs}"
PORT="${PORT:-8001}"
SNR="${SNR:-10}"

# label            elder clips          lang noise line
MATRIX="
hi-quiet-web       kamla kamla_hi       hi   none  web
hi-tv-web          kamla kamla_hi       hi   tv    web
hinglish-quiet-web mary  mary_hinglish  en   none  web
hinglish-tv-web    mary  mary_hinglish  en   tv    web
hi-quiet-pstn      kamla kamla_hi       hi   none  pstn
hi-tv-pstn         kamla kamla_hi       hi   tv    pstn
hinglish-quiet-pstn mary mary_hinglish  en   none  pstn
hinglish-tv-pstn   mary  mary_hinglish  en   tv    pstn
"

cd "$BACKEND"
echo "$MATRIX" | while read -r label elder clips lang noise line; do
  [ -z "$label" ] && continue
  if [ $# -gt 0 ] && [[ " $* " != *" $label "* ]]; then continue; fi
  dir="$RUN_DIR/$label"; rm -rf "$dir"; mkdir -p "$dir"
  DATA_DIR="$dir/data" LOG_DIR="$dir/logs" STORE_BACKEND=memory \
    uv run uvicorn app.main:app --port "$PORT" >"$dir/backend.out" 2>&1 &
  pid=$!
  for _ in $(seq 1 60); do curl -sf "http://localhost:$PORT/api/health" >/dev/null && break; sleep 0.5; done
  echo "=== $label"
  uv run python "$HERE/caller.py" --label "$label" --elder "$elder" --clips "$clips" \
    --lang "$lang" --noise "$noise" --snr "$SNR" --line "$line" --base "http://localhost:$PORT" --max-call "${MAX_CALL:-240}" \
    >"$dir/caller.log" 2>&1 || echo "caller failed: see $dir/caller.log"
  tail -n 3 "$dir/caller.log"
  kill "$pid"; wait "$pid" 2>/dev/null || true
done
