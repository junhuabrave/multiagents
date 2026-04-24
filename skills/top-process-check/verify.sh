#!/usr/bin/env bash
# Diagnostic skills self-verify: the report JSON must exist and parse,
# and every alert must have a valid type and numeric value.
set -euo pipefail

JOB_ID="$1"
HOST="$2"
REPORT="/var/audit/jobs/${JOB_ID}/${HOST}/top-report.json"

if [[ ! -f "${REPORT}" ]]; then
  echo "MISSING_REPORT ${REPORT}" >&2
  exit 1
fi

/usr/bin/python3 - <<PY
import json, sys
path = "${REPORT}"
try:
    r = json.load(open(path))
except Exception as e:
    print(f"MALFORMED_REPORT {e}", file=sys.stderr)
    sys.exit(1)

required = {"host", "captured_at", "top_cpu", "top_mem", "alerts", "severity"}
missing = required - set(r.keys())
if missing:
    print(f"MISSING_FIELDS {missing}", file=sys.stderr)
    sys.exit(1)

if r["severity"] not in {"ok", "warn", "critical", "unknown"}:
    print(f"BAD_SEVERITY {r['severity']}", file=sys.stderr)
    sys.exit(1)

for a in r["alerts"]:
    if a["type"] not in {"cpu_high", "mem_high"}:
        print(f"BAD_ALERT_TYPE {a}", file=sys.stderr)
        sys.exit(1)
    if not isinstance(a["value"], (int, float)):
        print(f"BAD_ALERT_VALUE {a}", file=sys.stderr)
        sys.exit(1)

print("OK")
PY
