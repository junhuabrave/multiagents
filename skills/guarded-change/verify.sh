#!/usr/bin/env bash
# Composite verification: ensure the audit trail for this job contains
# baseline, post-check, and a decision. The child skills' own verify.sh
# already ran as part of their child workflows.
set -euo pipefail

JOB_ID="$1"
AUDIT_ROOT="/var/audit/jobs/${JOB_ID}"

if [[ ! -d "${AUDIT_ROOT}" ]]; then
  echo "MISSING_AUDIT_DIR ${AUDIT_ROOT}" >&2
  exit 1
fi

required=(
  "baseline/"
  "post_check/"
  "decide/output.json"
  "composite-summary.json"
)

missing=()
for p in "${required[@]}"; do
  if [[ ! -e "${AUDIT_ROOT}/${p}" ]]; then
    missing+=("${p}")
  fi
done

if (( ${#missing[@]} > 0 )); then
  printf 'MISSING_ARTIFACTS: %s\n' "${missing[@]}" >&2
  exit 1
fi

# Validate the composite-summary has either committed or rolled_back outcome.
/usr/bin/python3 - <<PY
import json, sys
s = json.load(open("${AUDIT_ROOT}/composite-summary.json"))
if s.get("outcome") not in ("committed", "rolled_back"):
    print(f"BAD_OUTCOME {s.get('outcome')}", file=sys.stderr)
    sys.exit(1)
if "children" not in s or not isinstance(s["children"], list):
    print("MISSING_CHILDREN_LIST", file=sys.stderr)
    sys.exit(1)
print("OK")
PY
