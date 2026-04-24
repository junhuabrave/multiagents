#!/usr/bin/env bash
# Verify every match-line is immediately followed by its suffixed duplicate.
# Exits 0 on success, 1 on any mismatch.
set -euo pipefail

HOST="$1"
TARGET_FILE="$2"
MATCH="$3"
SUFFIX="${4:-new}"

ssh -o StrictHostKeyChecking=yes "${HOST}" \
  "sudo /usr/bin/python3 - <<'PY'
import sys

path = '${TARGET_FILE}'
match = '${MATCH}'
suffix = '${SUFFIX}'

with open(path) as f:
    lines = f.read().splitlines(keepends=True)

i = 0
errors = []
while i < len(lines):
    line = lines[i]
    bare = match in line
    already_suffixed = (match + suffix) in line
    if bare and not already_suffixed:
        expected = line.replace(match, match + suffix)
        nxt = lines[i+1] if i+1 < len(lines) else ''
        if nxt != expected:
            errors.append({'line_number': i+1, 'content': line.rstrip()})
        else:
            i += 1  # skip the duplicate line
    i += 1

if errors:
    for e in errors:
        print(f'MISSING_DUPLICATE line={e[\"line_number\"]} content={e[\"content\"]}',
              file=sys.stderr)
    sys.exit(1)
print('OK')
PY"
