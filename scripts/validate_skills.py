#!/usr/bin/env python3
"""
Validate every skill folder under the given root.

This is the executable version of the skill contract described in
docs/agent-automation-implementation.md §3 and §10. The linter is
intentionally strict — a skill that doesn't pass this does not belong in
the registry.

Exit codes:
  0 — all skills valid
  1 — one or more skills failed
  2 — usage error
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

try:
    import yaml
except ImportError:
    print("ERROR: PyYAML not installed. Run: pip install -e '.[dev]'", file=sys.stderr)
    sys.exit(2)

try:
    from jsonschema import Draft202012Validator
except ImportError:
    print("ERROR: jsonschema not installed. Run: pip install -e '.[dev]'", file=sys.stderr)
    sys.exit(2)


REQUIRED_BY_TYPE = {
    "mutation": {"SKILL.md", "metadata.yaml", "inputs.schema.json",
                 "apply.yml", "rollback.yml", "verify.sh"},
    "diagnostic": {"SKILL.md", "metadata.yaml", "inputs.schema.json",
                   "apply.yml", "verify.sh"},
    "composite": {"SKILL.md", "metadata.yaml", "inputs.schema.json",
                  "compose.yaml", "verify.sh"},
}

ALLOWED_METADATA_KEYS = {
    "id", "version", "author", "signed_by", "operation_type",
    "blast_radius", "blast_radius_ceiling", "required_tags",
    "required_vault_paths", "max_parallel_hosts", "wave_pattern",
    "wave_delay_min", "inverse", "auto_rollback_on",
    "approval_required_if", "kill_switch_group", "alert_topics",
    "protected_paths", "inherits_approval_from_children",
    "max_nesting_depth", "disallow_self_nesting",
    "allowed_inner_types", "allowed_health_types",
}


@dataclass
class SkillReport:
    path: Path
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_skill(skill_dir: Path) -> SkillReport:
    r = SkillReport(path=skill_dir)

    meta_path = skill_dir / "metadata.yaml"
    if not meta_path.exists():
        r.errors.append("metadata.yaml missing")
        return r

    try:
        meta = yaml.safe_load(meta_path.read_text()) or {}
    except yaml.YAMLError as e:
        r.errors.append(f"metadata.yaml: {e}")
        return r

    if not isinstance(meta, dict):
        r.errors.append("metadata.yaml: must be a mapping at the top level")
        return r

    # --- Required metadata fields ---
    for key in ("id", "version", "operation_type"):
        if key not in meta:
            r.errors.append(f"metadata.yaml: missing required key '{key}'")

    op_type = meta.get("operation_type")
    if op_type not in REQUIRED_BY_TYPE:
        r.errors.append(
            f"metadata.yaml: operation_type must be one of "
            f"{sorted(REQUIRED_BY_TYPE)}, got {op_type!r}"
        )
        return r  # downstream checks depend on op_type

    if meta.get("id") and meta["id"] != skill_dir.name:
        r.warnings.append(
            f"metadata.yaml: id={meta['id']!r} does not match folder name "
            f"{skill_dir.name!r}"
        )

    ver = meta.get("version", "")
    parts = str(ver).split(".")
    if not (len(parts) == 3 and all(p.isdigit() for p in parts)):
        r.errors.append(f"metadata.yaml: version must be semver X.Y.Z, got {ver!r}")

    unknown = set(meta.keys()) - ALLOWED_METADATA_KEYS
    if unknown:
        r.warnings.append(f"metadata.yaml: unknown keys {sorted(unknown)}")

    # --- Required files by archetype ---
    for fn in REQUIRED_BY_TYPE[op_type]:
        if not (skill_dir / fn).exists():
            r.errors.append(f"missing required file for {op_type}: {fn}")

    # --- Mutation-specific ---
    if op_type == "mutation":
        inverse = meta.get("inverse")
        if inverse in (None, "null"):
            r.errors.append("mutation skills must declare 'inverse' (rollback playbook)")
        if "rollback" not in "".join(REQUIRED_BY_TYPE["mutation"]):
            pass  # sanity

    # --- Diagnostic-specific ---
    if op_type == "diagnostic":
        if meta.get("inverse") not in (None, "null"):
            r.warnings.append(
                "diagnostic skills should have inverse: null (read-only)"
            )
        if meta.get("approval_required_if"):
            r.warnings.append(
                "diagnostic skills normally need no approval rules — they are read-only"
            )

    # --- Composite-specific ---
    if op_type == "composite":
        compose_path = skill_dir / "compose.yaml"
        if compose_path.exists():
            try:
                compose = yaml.safe_load(compose_path.read_text()) or {}
            except yaml.YAMLError as e:
                r.errors.append(f"compose.yaml: {e}")
                compose = {}
            if not isinstance(compose, dict) or compose.get("kind") != "Composite":
                r.errors.append("compose.yaml: top-level must have kind: Composite")
            spec = compose.get("spec", {})
            steps = spec.get("steps") or []
            if not steps:
                r.errors.append("compose.yaml: spec.steps must be non-empty")
            for idx, step in enumerate(steps):
                if "id" not in step:
                    r.errors.append(f"compose.yaml: step[{idx}] missing 'id'")
                if "kind" not in step:
                    r.errors.append(f"compose.yaml: step[{idx}] missing 'kind'")

        if (skill_dir / "apply.yml").exists() or (skill_dir / "rollback.yml").exists():
            r.warnings.append(
                "composite skills should not ship apply.yml or rollback.yml — "
                "they orchestrate other skills via compose.yaml"
            )

    # --- inputs.schema.json ---
    schema_path = skill_dir / "inputs.schema.json"
    if schema_path.exists():
        try:
            schema = json.loads(schema_path.read_text())
            Draft202012Validator.check_schema(schema)
        except json.JSONDecodeError as e:
            r.errors.append(f"inputs.schema.json: invalid JSON: {e}")
        except Exception as e:
            r.errors.append(f"inputs.schema.json: invalid JSON Schema: {e}")

    # --- SKILL.md present, non-empty, has an Intent section ---
    skill_md = skill_dir / "SKILL.md"
    if skill_md.exists():
        body = skill_md.read_text()
        if len(body.strip()) < 50:
            r.errors.append("SKILL.md: too short (<50 chars of content)")
        if "## Intent" not in body and "# " not in body.split("\n", 1)[0]:
            r.warnings.append("SKILL.md: no '## Intent' section found")

    # --- verify.sh executable sanity ---
    verify = skill_dir / "verify.sh"
    if verify.exists():
        first_line = verify.read_text().splitlines()[:1]
        if not (first_line and first_line[0].startswith("#!")):
            r.warnings.append("verify.sh: missing shebang line")

    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path, help="skills/ root directory")
    ap.add_argument("--strict", action="store_true",
                    help="Treat warnings as errors")
    args = ap.parse_args()

    if not args.root.is_dir():
        print(f"ERROR: {args.root} is not a directory", file=sys.stderr)
        return 2

    skill_dirs = [p for p in sorted(args.root.iterdir())
                  if p.is_dir() and not p.name.startswith(".")
                  and not p.name.startswith("_")]

    if not skill_dirs:
        print(f"No skill folders found under {args.root}")
        return 0

    total_errors = 0
    total_warnings = 0

    for d in skill_dirs:
        rep = validate_skill(d)
        status = "OK " if rep.ok else "FAIL"
        print(f"[{status}] {d.name}")
        for e in rep.errors:
            print(f"    error:   {e}")
        for w in rep.warnings:
            print(f"    warning: {w}")
        total_errors += len(rep.errors)
        total_warnings += len(rep.warnings)

    print()
    print(f"Summary: {len(skill_dirs)} skills, "
          f"{total_errors} errors, {total_warnings} warnings")

    if total_errors or (args.strict and total_warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
