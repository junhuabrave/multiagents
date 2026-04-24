# Guarded change (composite)

## Intent
Apply any mutation skill on target hosts with automatic health-based rollback.
This is a *composite skill*: it orchestrates other skills rather than executing
anything itself.

Flow:

1. **Baseline.** Run a diagnostic skill (default `top-process-check`) on the
   target hosts and capture the report.
2. **Mutate.** Run the requested mutation skill (any mutation-archetype skill
   in the registry) with its own inputs, waves, and verify.
3. **Post-check.** Run the same diagnostic skill again.
4. **Decide.** Compare baseline vs. post-check under the caller's
   `regression_policy`. If the post-check is meaningfully worse than baseline,
   trigger rollback of the mutation. Otherwise commit.
5. **Finalize.** Attach baseline, post-check, and the decision to the composite
   audit trail.

This pattern is the "self-monitoring change" primitive. It's also the base
shape for year-2 proactive remediation: replace the operator's intent with a
telemetry-sourced trigger and you have closed-loop self-healing — with the
same approval gate and audit discipline as a human-initiated run.

## Inputs
- `inner_skill_id` (string, required): the mutation skill to wrap.
  Must be `operation_type: mutation`.
- `inner_skill_version` (string, required): pinned semver of the inner skill.
- `inner_skill_inputs` (object, required): inputs passed to the inner skill.
  Validated against that skill's `inputs.schema.json` at submission time.
- `health_skill_id` (string, optional, default `top-process-check`): the
  diagnostic skill used for baseline and post-check. Must be
  `operation_type: diagnostic`.
- `health_skill_version` (string, optional): pinned version of the health
  skill. Defaults to the registry's latest signed version.
- `health_skill_inputs` (object, optional): inputs to the health skill.
- `regression_policy` (enum, optional, default `strict`):
  - `strict` — any *new* alert in post-check that was not in baseline → rollback.
  - `lenient` — rollback only if post-check severity is strictly worse
    (ok → warn → critical) or if *more* alerts of the same type appear.

## Preconditions
- Both the inner and health skills exist in the registry at the requested
  versions with valid signatures.
- `inner_skill` and `health_skill` share at least the declared target hosts.
- Inputs to both child skills validate against their respective schemas.

## Apply plan
See `compose.yaml` — this skill is defined as a step graph, not a playbook.
The control plane's composite executor (a Temporal parent workflow) runs the
graph, spawning a child workflow per step.

## Verify
Composite verification passes when all three artifacts are present in the
audit store for this job:
- baseline report (every target host)
- post-check report (every target host)
- decision record (rolled_back | committed, with rationale)

The *correctness* of the mutation itself is the inner skill's verify.sh —
this composite does not re-verify that.

## Rollback
Composites do not define their own `rollback.yml`. On mutation regression,
the composite coordinator triggers `RollbackSkill(inner_job_id)`, which
invokes the inner skill's own `rollback.yml` through the standard saga path.
The composite remains responsible for recording the rollback decision in the
composite audit trail.

## Idempotency
The mutation's idempotency is the inner skill's concern. The composite itself
is idempotent in that re-running produces the same baseline + post-check +
decision sequence for the same inputs at a point in time.

## Notes for the agent
- Reject when `inner_skill_id` resolves to a non-mutation skill
  (composites wrapping diagnostics is meaningless).
- Reject when `health_skill_id` resolves to a non-diagnostic skill
  (composites that wrap mutations with mutations are not this skill — use
  a different composite designed for that).
- The composite's blast radius at submission is computed as the max of
  inner and health blast radii. Approval rules are the union.
- Do not nest `guarded-change` inside itself; nested composites up to depth 3
  are allowed but nesting the same composite is refused by policy.
