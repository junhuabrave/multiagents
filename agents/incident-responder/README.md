# IncidentResponder (orchestration agent)

Session-scoped L3 agent. Entry point: an alert or page. Output: an incident
report and (on approval) a remediation plan submitted to the control plane.

## Responsibility
Given an alert, gather context through read-only diagnostic skills, reason
over that context to produce a ranked set of hypotheses, propose a
remediation plan (usually a composite skill wrapping a mutation), request
approval if policy demands, and after execution run a closure check to
verify the alert condition cleared.

## Non-responsibility
- Does not mutate anything directly. All mutations flow through the standard
  ExecuteSkill / ExecuteComposite workflows, subject to the same approval,
  blast-radius, audit, and saga-rollback discipline as a human-initiated job.
- Does not author new skills. If no existing skill matches the incident,
  returns a "no remediation available" report and escalates to a human.
  The SkillAuthor agent (separate archetype) handles authoring.

## Session lifecycle (Temporal-backed)
1. Workflow `IncidentResponse` starts on alert.
2. Activity `gather_context` invokes diagnostic skills via child workflows.
3. Activity `reason_step` runs the agent with accumulated context; the agent
   either requests more diagnostics (loop) or produces a plan.
4. Activity `submit_remediation_plan` hands off to `ExecuteSkill` /
   `ExecuteComposite`.
5. Activity `verify_closure` re-runs the triggering diagnostic after the
   remediation to confirm the alert condition cleared.
6. Activity `write_incident_report` emits a structured report and closes
   the workflow.

Every `reason_step` is a durable activity; the workflow holds session state.
Agent service restarts do not lose the incident.

## Tool surface
Exactly five tools, all read-only or plan-producing:

- `query_alert_context(alert_id)` — returns the originating alert payload,
  affected hosts, recent deploys in scope, correlated alerts.
- `run_diagnostic_skill(skill_id, inputs, target_hosts)` — submits a
  diagnostic-type child workflow, waits, returns the structured report.
  Validated: skill must have `operation_type: diagnostic`.
- `query_audit(filter)` — search recent jobs: "what mutations touched these
  hosts in the last 24 hours?"
- `query_metrics(promql_or_equivalent)` — optional, used when telemetry
  integration exists.
- `propose_remediation_plan(plan)` — the only output path. Submits a plan
  to the control plane; plan is validated against the referenced skill's
  `inputs.schema.json` and the caller's policy envelope before any further
  action.

Notice: no `run_mutation`. No `edit`. No shell. The agent cannot make a
situation worse by acting; it can only produce wrong *proposals*, which
the standard policy + approval + check-mode + verify chain catches.

## Safety — layered, not trust-based
- **L3 cannot mutate.** Enforced by tool surface, not by prompt discipline.
- **L3 outputs are L2 inputs.** A proposed remediation goes through the
  intent resolver's plan-submission path, which re-validates against the
  skill's schema and the policy gateway.
- **Approvals at every escalation threshold.** Even if operator-configured
  auto-remediate mode is on, any plan crossing `blast_radius_gte:
  service_level` or `env: prod` still requires human approval via Temporal
  signal.
- **Scoped kill switch.** Disabling `kill_switch_group: orchestration-agents`
  pauses all L3 agents without affecting human-submitted jobs.

## Subagents (optional, scoped)
Some incidents benefit from specialized reasoning:

- `log_analyzer` subagent — reads a sample of recent logs (read-only) and
  summarizes. Tool surface: `sample_logs(host, path, lines)`.
- `correlation` subagent — given a set of alerts, identifies whether they
  likely share a root cause.

Subagents are invoked through the Agent SDK's native subagent mechanism;
each runs with its own narrower tool surface; the parent IncidentResponder
sees only the subagent's final summary.

## What "handled" looks like
An ok outcome:
- `severity: resolved`, `resolution_type: automated | human-approved-auto |
  escalated-to-human`.
- Attached artifacts: initial alert, every diagnostic report, reasoning
  trace (the sequence of reason_step outputs), remediation plan + its child
  workflow IDs, post-remediation closure report.
- Hash-chained into the audit store like any other job.

A not-ok outcome:
- `severity: escalated`, `escalation_reason: no_matching_skill |
  policy_denied | approval_timeout | verify_failed`.
- Same audit artifacts; on-call engineer picks up with full context.
