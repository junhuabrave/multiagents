#!/usr/bin/env python3
"""
Idempotent transform for duplicate-matching-lines-with-suffix skill.

Reads args from argparse, operates on a file path, writes transformed content
to stdout (or --in-place). Emits a JSON summary on stderr for the calling
Ansible task to capture.

Idempotency: a match-line is only duplicated if the immediately-following line
is NOT already the suffixed copy. Running twice produces the same output.
"""

import argparse
import json
import sys
from pathlib import Path


def transform(content: str, match_string: str, suffix: str) -> tuple[str, dict]:
    if not match_string or len(match_string) < 2 or not match_string.strip():
        raise ValueError("match_string must be non-trivial (len>=2, non-whitespace)")
    if not suffix:
        raise ValueError("suffix must be non-empty")

    # Preserve line endings exactly.
    lines = content.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    added = 0
    skipped_already_present = 0

    while i < len(lines):
        line = lines[i]
        out.append(line)

        # Only consider match_string; ignore lines that already look like
        # the suffixed duplicate (contain match_string + suffix but not a bare match).
        bare_match = match_string in line
        already_suffixed = (match_string + suffix) in line

        if bare_match and not already_suffixed:
            expected_duplicate = line.replace(match_string, match_string + suffix)
            nxt = lines[i + 1] if i + 1 < len(lines) else None

            if nxt == expected_duplicate:
                # Idempotent: the duplicate is already there. Preserve and skip.
                out.append(nxt)
                i += 2
                skipped_already_present += 1
                continue

            # Need to insert the duplicate. Make sure the original line had a
            # terminating newline so the new line starts cleanly.
            if not line.endswith(("\n", "\r\n", "\r")):
                out[-1] = line + "\n"
                expected_duplicate = expected_duplicate + "\n"
            out.append(expected_duplicate)
            added += 1

        i += 1

    return "".join(out), {
        "lines_added": added,
        "lines_already_present": skipped_already_present,
    }


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--path", required=True)
    p.add_argument("--match-string", required=True)
    p.add_argument("--suffix", default="new")
    p.add_argument("--max-lines-changed", type=int, default=100)
    p.add_argument("--in-place", action="store_true",
                   help="If set, rewrite file atomically; else write to stdout.")
    args = p.parse_args()

    path = Path(args.path)
    if not path.is_file():
        print(json.dumps({"error": "target_file_missing", "path": str(path)}),
              file=sys.stderr)
        return 2

    size = path.stat().st_size
    if size > 10 * 1024 * 1024:
        print(json.dumps({"error": "file_too_large", "bytes": size}),
              file=sys.stderr)
        return 2

    try:
        original = path.read_text()
    except UnicodeDecodeError:
        print(json.dumps({"error": "binary_file_refused"}), file=sys.stderr)
        return 2

    try:
        new_content, summary = transform(original, args.match_string, args.suffix)
    except ValueError as e:
        print(json.dumps({"error": "invalid_input", "detail": str(e)}),
              file=sys.stderr)
        return 2

    if summary["lines_added"] > args.max_lines_changed:
        print(json.dumps({
            "error": "max_lines_changed_exceeded",
            "would_add": summary["lines_added"],
            "cap": args.max_lines_changed,
        }), file=sys.stderr)
        return 3

    changed = new_content != original
    summary["changed"] = changed
    summary["bytes_before"] = len(original)
    summary["bytes_after"] = len(new_content)

    if args.in_place and changed:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(new_content)
        # fsync the tmp file before rename for durability.
        with open(tmp, "rb") as f:
            import os
            os.fsync(f.fileno())
        tmp.replace(path)
    elif not args.in_place:
        sys.stdout.write(new_content)

    print(json.dumps(summary), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
