"""
Every skill in the registry must pass the linter. This test is the canary:
if CI fails here, don't merge.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_all_skills_lint_clean() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/validate_skills.py", "skills/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, (
        "Skill linter failed. Output:\n" + output
    )
    # Sanity: at least the three starter skills are present.
    for expected in (
        "duplicate-matching-lines-with-suffix",
        "top-process-check",
        "guarded-change",
    ):
        assert expected in output, f"expected skill {expected!r} not seen"


def test_all_skills_have_semver_version() -> None:
    import yaml
    for d in (ROOT / "skills").iterdir():
        if not d.is_dir():
            continue
        meta = yaml.safe_load((d / "metadata.yaml").read_text())
        v = str(meta.get("version", ""))
        parts = v.split(".")
        assert len(parts) == 3 and all(p.isdigit() for p in parts), (
            f"{d.name} version {v!r} is not semver"
        )


def test_agents_declare_allowed_tools() -> None:
    """L3 agents must declare an allowed_tools list. Missing the list is
    the same as giving the agent the kitchen sink — forbidden by design."""
    import yaml
    agents_dir = ROOT / "agents"
    if not agents_dir.is_dir():
        return
    for d in agents_dir.iterdir():
        if not d.is_dir():
            continue
        meta = yaml.safe_load((d / "metadata.yaml").read_text())
        assert isinstance(meta.get("allowed_tools"), list) and meta["allowed_tools"], (
            f"agent {d.name} has no allowed_tools list — refuse to load"
        )
        assert isinstance(meta.get("disallowed_tool_classes"), list), (
            f"agent {d.name} missing disallowed_tool_classes (defense in depth)"
        )
