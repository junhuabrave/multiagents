# Duplicate matching lines with suffix

## Intent
For every line in a target file that contains an exact match of `match_string`,
append a new line immediately after it with identical content except the matched
string is replaced by `match_string + suffix` (default suffix: `new`).

Example, with `match_string=api.example.com` and `suffix=new`:

Before:
```
server_name api.example.com;
listen 80;
```

After:
```
server_name api.example.com;
server_name api.example.comnew;
listen 80;
```

## Inputs
- `target_file` (string, required): absolute path on target hosts.
- `match_string` (string, required): the exact substring to match. Not a regex.
- `suffix` (string, optional, default `new`): appended to matched string in duplicate line.
- `max_lines_changed` (int, optional, default 100): refuse to proceed if the proposed
  change would add more than this many lines. Safety hard cap.

## Preconditions
- `target_file` exists and is writable by the service account.
- File is under 10 MB (larger files go through a separate bulk-edit skill).
- No other job is currently editing this file (file-lock advisory check).

## Apply plan
1. Snapshot the current file content to the audit store (content-addressed).
2. Run `scripts/transform.py` with inputs; it emits the transformed content to stdout.
3. Compare line-count delta against `max_lines_changed`. Abort if exceeded.
4. Atomically replace the file (write to temp, fsync, rename).
5. No service reload is performed — this is a pure text skill. If the file is a
   config for a live service, chain with the appropriate reload skill.

## Verify
For every line containing `match_string` (and not containing `match_string + suffix`
already), the immediately-following line must equal the same content with
`match_string` replaced by `match_string + suffix`. Line counts must match the
predicted delta.

## Rollback
Restore the snapshotted file atomically (write-to-temp + rename).

## Idempotency
Running the skill twice with the same inputs produces the same file. The transform
detects lines where the suffix-duplicate already follows and skips them.

## Notes for the agent
- Reject inputs where `match_string` is empty or shorter than 2 characters.
- Reject inputs where `match_string` contains only whitespace.
- If `target_file` is listed in the protected-paths policy (e.g., `/etc/passwd`,
  `/etc/shadow`, `/boot/*`), fail fast; route via a different, approval-heavy skill.
- This skill is deliberately *scoped to one file at a time*. For fleet-wide
  multi-file edits, compose this skill from a higher-order skill rather than
  expanding its surface.
