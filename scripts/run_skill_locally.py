#!/usr/bin/env python3
"""
Invoke a skill locally against a target inventory without going through
Temporal. Intended for skill development and debugging only — not for prod.

For mutation skills, always runs in --check (dry-run) mode first. To actually
apply, pass --apply.

Usage:
  python scripts/run_skill_locally.py --skill top-process-check \\
      --inputs '{"cpu_threshold_pct": 15}' --target-hosts localhost

  python scripts/run_skill_locally.py --skill duplicate-matching-lines-with-suffix \\
      --inputs '{"target_file": "/tmp/test.conf", "match_string": "foo"}' \\
      --target-hosts localhost --apply
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import uuid
from pathlib import Path

import yaml


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", required=True, help="skill id (folder name)")
    ap.add_argument("--inputs", default="{}", help="JSON inputs")
    ap.add_argument("--target-hosts", required=True,
                    help="comma-separated hostnames, or 'localhost'")
    ap.add_argument("--apply", action="store_true",
                    help="actually apply (mutations only; default is --check)")
    ap.add_argument("--skills-root", default="skills")
    args = ap.parse_args()

    skill_dir = Path(args.skills_root) / args.skill
    if not skill_dir.is_dir():
        print(f"ERROR: skill not found: {skill_dir}", file=sys.stderr)
        return 2

    meta = yaml.safe_load((skill_dir / "metadata.yaml").read_text())
    op_type = meta.get("operation_type")
    inputs = json.loads(args.inputs)

    job_id = f"local-{uuid.uuid4().hex[:8]}"
    target_hosts = args.target_hosts.split(",")

    if op_type == "composite":
        print("ERROR: composite skills cannot be run locally — "
              "they need the control plane. Run their child skills instead.",
              file=sys.stderr)
        return 2

    playbook = skill_dir / "apply.yml"
    if not playbook.exists():
        print(f"ERROR: {playbook} missing", file=sys.stderr)
        return 2

    # Build extra-vars
    extra_vars = {
        "job_id": job_id,
        "target_hosts": ",".join(target_hosts),
        "wave_size": len(target_hosts),
        **inputs,
    }

    # Build inventory — for localhost use an implicit inline inventory
    inv_args: list[str] = []
    if target_hosts == ["localhost"]:
        inv_args = ["-i", "localhost,", "--connection=local"]
    else:
        inv_args = ["-i", ",".join(h + "," for h in target_hosts) + ","]

    cmd = [
        "ansible-playbook",
        *inv_args,
        "-e", json.dumps(extra_vars),
        str(playbook),
    ]
    if op_type == "mutation" and not args.apply:
        cmd.append("--check")
        cmd.append("--diff")
        print(f">> DRY RUN (pass --apply to actually execute)")

    print(f">> Running: {' '.join(cmd)}")
    result = subprocess.run(cmd)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
