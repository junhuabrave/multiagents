"""
IncidentResponder tool surface.

Exactly five tools, all read-only or plan-producing. Every tool call is
hashed into the session's audit chain via the AuditHook wrapping the
agent runtime — not inside these tools themselves.

These tools are thin adapters over the control plane's HTTP API. They do
not talk to hosts. They do not SSH. They do not shell out. They do not
write anywhere except to the plan-submission endpoint.
"""
from __future__ import annotations

from typing import Any, Literal
from dataclasses import dataclass
from claude_agent_sdk import tool  # type: ignore

from control_plane.client import (
    ControlPlaneClient,
    SkillNotFound,
    SkillWrongOperationType,
    PlanRejectedByPolicy,
)


@dataclass
class AlertContext:
    alert_id: str
    raised_at: str
    severity: Literal["warn", "critical"]
    source: str                         # e.g. "prometheus", "datadog"
    rule: str
    affected_hosts: list[str]
    labels: dict[str, str]
    correlated_alert_ids: list[str]
    recent_mutations_touching_hosts: list[dict]   # last 24h from audit store


class IncidentResponderTools:
    def __init__(self, cp: ControlPlaneClient, session_id: str):
        self._cp = cp
        self._session = session_id

    @tool
    def query_alert_context(self, alert_id: str) -> AlertContext:
        """Return the full context around an alert: affected hosts, labels,
        correlated alerts, and mutations from the audit store that touched
        the affected hosts in the last 24 hours."""
        return self._cp.get_alert_context(alert_id)

    @tool
    def run_diagnostic_skill(
        self,
        skill_id: str,
        skill_version: str,
        inputs: dict,
        target_hosts: list[str],
    ) -> dict:
        """Submit a diagnostic-type child workflow and wait for its result.

        Enforced: the skill's `operation_type` must be `diagnostic`.
        Attempts to call a mutation skill through this tool raise
        SkillWrongOperationType, which the agent sees as an error response.
        """
        skill = self._cp.load_skill(skill_id, skill_version)
        if skill.metadata["operation_type"] != "diagnostic":
            raise SkillWrongOperationType(
                f"{skill_id} is {skill.metadata['operation_type']}, "
                "only diagnostic skills may be invoked by L3 agents")
        job_id = self._cp.submit_child_workflow(
            kind="ExecuteSkill",
            skill_id=skill_id,
            skill_version=skill_version,
            inputs=inputs,
            target_hosts=target_hosts,
            parent_session=self._session,
        )
        return self._cp.wait_for_job_result(job_id)

    @tool
    def query_audit(self, filter: dict) -> list[dict]:
        """Search recent audit events.

        Supported filter keys: host, skill_id, time_range_hours, outcome.
        Returns at most 50 most-recent matching job summaries.
        """
        return self._cp.query_audit(filter, limit=50)

    @tool
    def query_metrics(self, query: str, range_minutes: int = 60) -> dict:
        """Execute a metrics query against the configured telemetry backend.

        Read-only. Returns time series and alert state. Optional — if the
        deployment has no metrics backend configured, this tool is absent
        from the tool surface entirely.
        """
        return self._cp.query_metrics(query, range_minutes)

    @tool
    def propose_remediation_plan(self, plan: dict) -> dict:
        """The only output path. Submits a proposed plan to the control plane.

        The plan is validated in this order:
        1. Referenced skill exists at the pinned version with a valid signature.
        2. `inputs` validates against the skill's `inputs.schema.json`.
        3. Policy envelope check (blast radius, env, approval rules).
        4. Auto-execution policy (only diagnostic or dev+host-scope may
           auto-execute without human approval; everything else enqueues
           an approval request).

        Returns the proposal's control-plane ID and whether it was auto-executed,
        enqueued for approval, or rejected.
        """
        try:
            return self._cp.submit_proposal(
                plan,
                submitter_kind="orchestration_agent",
                submitter_id=self._session,
            )
        except PlanRejectedByPolicy as e:
            # Bubble the rejection back to the agent as a structured error
            # so it can adjust and try again OR escalate.
            return {"ok": False, "rejected_by_policy": str(e)}
