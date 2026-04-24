"""
Temporal workflow that drives IncidentResponder.

Key property: the agent's reasoning is NOT a single long-lived Python
process. Each reasoning step is a Temporal activity. The workflow holds the
durable session state — accumulated diagnostics, hypotheses, decisions.
If the agent service restarts, the workflow resumes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from temporalio import workflow, activity
from temporalio.common import RetryPolicy


@dataclass
class Alert:
    id: str
    raised_at: str
    severity: str
    source: str
    rule: str
    affected_hosts: list[str]
    labels: dict[str, str]


@dataclass
class SessionState:
    alert: Alert
    reason_steps: int = 0
    diagnostics_run: int = 0
    gathered_context: list[dict] = field(default_factory=list)
    proposed_plan: dict | None = None
    plan_outcome: dict | None = None
    closure_report: dict | None = None
    final: dict | None = None


# --- Activities (each is its own unit of durable work) ---

@activity.defn
async def run_agent_reason_step(state: SessionState) -> dict:
    """Invoke the agent once. The agent returns a structured step result:
    either `{"tool_calls": [...], "done": false}` or
    `{"plan": {...}, "done": true}` or
    `{"escalate": {...}, "done": true}`.
    """
    # See agent_runtime.py for the actual agent invocation that
    # binds allowed_tools per metadata.yaml. Keeping this sketch terse.
    ...


@activity.defn
async def execute_tool_call(session_id: str, call: dict) -> dict:
    """Run one tool call from the agent (query_alert_context,
    run_diagnostic_skill, etc.) and return its structured result.

    Diagnostic skill invocations are themselves child workflows —
    the activity awaits them via the control plane client.
    """
    ...


@activity.defn
async def submit_remediation(plan: dict, session_id: str) -> dict:
    """Submit the agent's proposed plan to the policy gateway.
    Returns the proposal outcome: auto_executed, awaiting_approval, rejected.
    """
    ...


@activity.defn
async def run_closure_diagnostic(alert: Alert, plan: dict) -> dict:
    """Re-run the diagnostic that would have triggered the original alert,
    to confirm the condition cleared. Uses the same health skill the
    IncidentResponder chose during investigation.
    """
    ...


@activity.defn
async def write_incident_report(session_id: str, state: SessionState) -> None:
    """Emit the hash-chained incident report to the audit store."""
    ...


# --- Workflow ---

MAX_REASON_STEPS = 12
MAX_DIAGNOSTICS = 8
SESSION_TIMEOUT = timedelta(minutes=30)


@workflow.defn
class IncidentResponse:
    def __init__(self) -> None:
        self._approval_received = False
        self._human_override: dict | None = None

    @workflow.signal
    def approve(self, approver: str) -> None:
        self._approval_received = True

    @workflow.signal
    def override(self, override: dict) -> None:
        """Human stops the agent and supplies a directive."""
        self._human_override = override

    @workflow.run
    async def run(self, alert: Alert) -> dict:
        state = SessionState(alert=alert)

        # ---- Phase 1: investigation loop ----
        while True:
            if self._human_override:
                state.final = {"outcome": "human_override", **self._human_override}
                break
            if state.reason_steps >= MAX_REASON_STEPS:
                state.final = {"outcome": "escalated", "reason": "max_reason_steps"}
                break

            step = await workflow.execute_activity(
                run_agent_reason_step, state,
                start_to_close_timeout=timedelta(minutes=2),
                retry_policy=RetryPolicy(maximum_attempts=2),
            )
            state.reason_steps += 1

            if step.get("done"):
                if "plan" in step:
                    state.proposed_plan = step["plan"]
                elif "escalate" in step:
                    state.final = {"outcome": "escalated",
                                   "reason": step["escalate"]["reason"],
                                   "detail": step["escalate"]}
                break

            # The agent wants to run tool calls. Execute each as its own
            # activity (child-workflow for diagnostic skills) and feed
            # results back.
            for call in step.get("tool_calls", []):
                if call["name"] == "run_diagnostic_skill":
                    if state.diagnostics_run >= MAX_DIAGNOSTICS:
                        state.gathered_context.append({
                            "tool": "run_diagnostic_skill",
                            "error": "max_diagnostics_exceeded",
                        })
                        continue
                    state.diagnostics_run += 1

                result = await workflow.execute_activity(
                    execute_tool_call,
                    args=[workflow.info().workflow_id, call],
                    start_to_close_timeout=timedelta(minutes=15),
                )
                state.gathered_context.append({"call": call, "result": result})

        # ---- Phase 2: submit + approve (if planned) ----
        if state.proposed_plan:
            outcome = await workflow.execute_activity(
                submit_remediation,
                args=[state.proposed_plan, workflow.info().workflow_id],
                start_to_close_timeout=timedelta(minutes=2),
            )
            state.plan_outcome = outcome

            if outcome["status"] == "awaiting_approval":
                try:
                    await workflow.wait_condition(
                        lambda: self._approval_received,
                        timeout=timedelta(hours=2),
                    )
                except TimeoutError:
                    state.final = {"outcome": "escalated",
                                   "reason": "approval_timeout"}

            # When approved / auto-executed, the control plane runs the
            # actual ExecuteSkill / ExecuteComposite child workflow. We
            # wait for its completion by polling the returned job_id.
            if state.plan_outcome.get("job_id") and not state.final:
                final_job = await workflow.execute_activity(
                    "wait_for_job_completion", state.plan_outcome["job_id"],
                    start_to_close_timeout=timedelta(hours=1),
                )
                state.plan_outcome["final"] = final_job

        # ---- Phase 3: closure ----
        if (state.plan_outcome and
                state.plan_outcome.get("final", {}).get("outcome") == "success"):
            state.closure_report = await workflow.execute_activity(
                run_closure_diagnostic,
                args=[state.alert, state.proposed_plan],
                start_to_close_timeout=timedelta(minutes=10),
            )

        # ---- Phase 4: report ----
        if not state.final:
            state.final = {
                "outcome": "resolved" if (
                    state.closure_report and state.closure_report.get("severity") == "ok"
                ) else "executed_not_verified"
            }

        await workflow.execute_activity(
            write_incident_report,
            args=[workflow.info().workflow_id, state],
            start_to_close_timeout=timedelta(minutes=1),
        )
        return state.final
