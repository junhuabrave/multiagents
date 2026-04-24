"""
Control plane HTTP client — the surface agents and operators call.

This is a STARTER STUB. Each method raises NotImplementedError with a clear
pointer to the Phase-1 build task. Fill in incrementally; the method
signatures and return shapes are the contract your agents and workflows
depend on.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import yaml
from pathlib import Path

from .exceptions import (
    SkillNotFound,
    SkillWrongOperationType,
    PlanRejectedByPolicy,
    InputValidationError,
)


@dataclass
class LoadedSkill:
    id: str
    version: str
    metadata: dict[str, Any]
    inputs_schema: dict[str, Any]
    skill_md: str
    folder: Path


class ControlPlaneClient:
    """Thin client over the control plane's HTTP API.

    In phase 1 (local dev) this may read directly from the skills/ folder
    on disk. In phase 2+ it talks HTTP to the control plane service.
    """

    def __init__(self, base_url: str, skills_root: Path | str):
        self._base = base_url.rstrip("/")
        self._skills = Path(skills_root)

    # ---- Skills registry ----

    def list_skills(self) -> list[dict]:
        """Return an index of skills. Source of truth: signed registry.
        Phase-1 stub reads local skills/ folder."""
        out = []
        if not self._skills.is_dir():
            return out
        for d in sorted(self._skills.iterdir()):
            meta_path = d / "metadata.yaml"
            if not meta_path.exists():
                continue
            meta = yaml.safe_load(meta_path.read_text()) or {}
            out.append({
                "id": meta.get("id", d.name),
                "version": meta.get("version"),
                "operation_type": meta.get("operation_type"),
                "blast_radius": meta.get("blast_radius")
                                 or meta.get("blast_radius_ceiling"),
                "folder": str(d),
            })
        return out

    def load_skill(self, skill_id: str, version: str | None = None) -> LoadedSkill:
        """Load a skill from the registry. Phase-1 reads from disk;
        phase-2+ verifies signatures."""
        folder = self._skills / skill_id
        if not folder.is_dir():
            raise SkillNotFound(f"skill {skill_id!r} not in registry")

        meta = yaml.safe_load((folder / "metadata.yaml").read_text()) or {}
        if version and meta.get("version") != version:
            raise SkillNotFound(
                f"skill {skill_id} version {version} not found "
                f"(registry has {meta.get('version')})"
            )
        import json
        schema_path = folder / "inputs.schema.json"
        schema = json.loads(schema_path.read_text()) if schema_path.exists() else {}
        skill_md = (folder / "SKILL.md").read_text() if (folder / "SKILL.md").exists() else ""

        return LoadedSkill(
            id=meta.get("id", skill_id),
            version=meta.get("version", "0.0.0"),
            metadata=meta,
            inputs_schema=schema,
            skill_md=skill_md,
            folder=folder,
        )

    # ---- Inventory ----

    def query_inventory(self, tag_filter: dict) -> list[str]:
        """Return hostnames matching tags. TODO: wire to inventory source."""
        raise NotImplementedError(
            "Phase-1 task: wire to your inventory source (Ansible inventory, "
            "Netbox, AWS resource tags, etc.). See docs §2."
        )

    # ---- Alerts / audit ----

    def get_alert_context(self, alert_id: str) -> Any:
        raise NotImplementedError(
            "Phase-3 task: wire to Prometheus/Datadog/Alertmanager. "
            "Not needed for phases 1-2."
        )

    def query_audit(self, filter: dict, limit: int = 50) -> list[dict]:
        raise NotImplementedError(
            "Phase-1 task: query Postgres audit store. See docs §6."
        )

    def query_metrics(self, query: str, range_minutes: int = 60) -> dict:
        raise NotImplementedError(
            "Phase-3 task: wire to metrics backend. Not needed for phases 1-2."
        )

    # ---- Plan submission ----

    def submit_proposal(
        self,
        plan: dict,
        submitter_kind: str,
        submitter_id: str,
    ) -> dict:
        """Submit a plan to the policy gateway.

        This is where schema validation, policy checks, blast-radius
        enforcement, and approval routing happen. Returns:

          {"ok": True, "job_id": "...", "status": "auto_executed" |
           "awaiting_approval" | "started"}

        On failure raises PlanRejectedByPolicy or InputValidationError.
        """
        raise NotImplementedError(
            "Phase-1 task: implement the plan submission pipeline. "
            "Order: (1) schema validate, (2) policy check, "
            "(3) approval routing, (4) start Temporal workflow. See docs §5."
        )

    def submit_child_workflow(
        self,
        kind: str,
        skill_id: str,
        skill_version: str,
        inputs: dict,
        target_hosts: list[str],
        parent_session: str,
    ) -> str:
        raise NotImplementedError(
            "Phase-1 task: start a child ExecuteSkill workflow from an "
            "orchestration-agent session. Use Temporal's child workflow API."
        )

    def wait_for_job_result(self, job_id: str) -> dict:
        raise NotImplementedError(
            "Phase-1 task: poll Temporal / audit store for workflow result."
        )
