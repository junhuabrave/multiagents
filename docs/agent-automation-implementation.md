# Agent Automation — Implementation Plan (Path C → Path A)

**The commit:** build Path C (agent-authored Ansible) for phases 1–3, migrate specific skills to Path A (per-host Agent SDK workers) only when Ansible's model breaks down. One control plane, one audit store, one skills registry — the execution substrate evolves underneath.

**The invariant:** *Agents reason. Ansible mutates. Temporal orchestrates. Skills are the unit of change.* Every implementation decision below serves that line.

---

## 1. The stack

| Layer | Choice | Why |
|---|---|---|
| Reasoning | Claude Agent SDK (Python), one central service | Small dependency footprint, programmable tool surface, native skills, hooks at every tool call. Not on hosts. |
| Orchestration | Temporal | Durable workflows, saga rollback, human-in-the-loop signals, automatic retries, replayable executions. The control-plane problem is a durable-workflow problem, not an agent problem. |
| Execution | Ansible | Idempotent modules, check mode, inventory, rolling updates, Vault integration. Native answers to most of the "how do we safely touch bare metal" questions. |
| Skills | Git repo, signed tags, CI-promoted | The real product. Each skill wraps an Ansible role with agent-facing metadata. |
| Audit | Postgres (hash-chained events) + S3 (snapshots, Ansible logs) | Append-only, tamper-evident, replayable. |
| Secrets | HashiCorp Vault, dynamic job-scoped creds | Nothing persisted on disk; credentials die with the job. |
| Entry points | Chat surface / CLI / CI, all calling one Intent API | Single funnel, uniform audit. |

Path A — a per-host Claude Agent SDK daemon — drops in later at the Execution layer without disturbing anything else.

---

## 2. End-to-end job flow

A concrete example traces the whole system:

> *"Push nginx config `client_max_body_size=50m` to prod web hosts in EU, canary first."*

1. Chat surface calls **Intent API**, which starts Temporal workflow `ExecuteSkill(intent)`.
2. Workflow activity `ResolveIntent` invokes the Claude agent (no mutation tools, only introspection):
   - Lists available skills, picks `update-nginx-client-body-size` v1.3.0.
   - Resolves inventory by tags (`env=prod, role=web, region=eu`) → 128 hosts.
   - Renders a plan document: skill version, target hosts, wave pattern `[1, 10%, 50%, 100%]`, expected Ansible extra-vars, predicted diff summary.
3. Workflow activity `PolicyCheck` evaluates blast radius against skill metadata. `env=prod` + `blast_radius=service_level` → approval required. Workflow waits on a Temporal signal.
4. On approval, the workflow enters its wave loop. For each wave:
   - `AnsibleCheck` → `ansible-playbook --check --diff` on this wave's hosts. Dry-run only.
   - `RecordDiff` → audit store receives the check-mode diff, per host, content-hashed.
   - `AnsibleApply` → real apply.
   - `Verify` → runs `verify.sh` (in this case, hits `/healthz` and greps `nginx -T` output).
   - If verify fails, Temporal's saga pattern triggers `AnsibleRollback` on completed waves and halts.
5. `Finalize` writes a signed audit summary, closes the job, notifies the operator.

No step of this flow is the agent editing files on hosts. The agent proposes; Ansible applies; Temporal orchestrates; every touchpoint is auditable.

---

## 3. Skill folder — the unit of change

```
skills/
  update-nginx-client-body-size/
    SKILL.md                   # agent-facing intent, preconditions, plan
    metadata.yaml              # blast radius, waves, approvals, inverse
    inputs.schema.json         # JSON schema for extra-vars the agent fills
    apply.yml                  # ansible playbook (forward)
    rollback.yml               # ansible playbook (inverse)
    verify.sh                  # post-condition check
    tests/
      molecule/default/        # Molecule tests run in CI
```

### `SKILL.md` — what the agent reads

```markdown
# Update nginx client_max_body_size

## Intent
Change the `client_max_body_size` directive on nginx web hosts and reload nginx safely.

## Inputs
- `size`: the new value (e.g., "50m"). Required. Hard cap at 100m in non-dev envs.
- `env`: target environment. Required.
- `region`: region filter. Optional.

## Preconditions
- All target hosts have `role=web` tag.
- nginx is running on every target (preflight check).
- Current `client_max_body_size` value is captured in the snapshot.

## Apply plan (human-readable)
Set `client_max_body_size` in `/etc/nginx/conf.d/app.conf`, run `nginx -t`,
reload via systemd. Snapshot the prior config before any change.

## Verify
`/healthz` returns 200 AND `nginx -T | grep client_max_body_size` matches
the new value on every host in the wave.

## Rollback
Restore the snapshotted `/etc/nginx/conf.d/app.conf` and reload nginx.

## Notes for the agent
- Reject plans where `size > 100m` and `env != dev` — this is enforced by
  `inputs.schema.json`, do not try to bypass.
- If preflight shows nginx is not running on any target, fail fast; do not
  attempt to "fix" nginx as part of this skill.
```

### `metadata.yaml` — where safety lives

```yaml
id: update-nginx-client-body-size
version: 1.3.0
author: sre@company
signed_by: keyring:sre-skills-key

blast_radius: service_level          # host | service_level | cluster | region | global
required_tags: [role=web]
required_vault_paths:
  - kv/nginx/reload-token

max_parallel_hosts: 50
wave_pattern: [1, "10%", "50%", "100%"]
wave_delay_min: 5

inverse: rollback.yml
auto_rollback_on:
  - verify_failed
  - error_rate_spike

approval_required_if:
  - env: prod
    blast_radius_gte: service_level
  - blast_radius_gte: region          # always approval for region+

kill_switch_group: nginx-config       # one switch pauses all skills in this group
```

### `apply.yml` — Ansible does the work

```yaml
- name: Update nginx client_max_body_size
  hosts: "{{ target_hosts }}"
  become: true
  serial: "{{ wave_size }}"          # Temporal sets this per wave
  vars_files:
    - "{{ vault_extra_vars_file }}"  # ephemeral, job-scoped
  tasks:
    - name: Preflight — nginx must be running
      ansible.builtin.systemd:
        name: nginx
      register: svc
      failed_when: svc.status.ActiveState != 'active'

    - name: Snapshot current config for audit + rollback
      ansible.builtin.fetch:
        src: /etc/nginx/conf.d/app.conf
        dest: "/var/audit/jobs/{{ job_id }}/{{ inventory_hostname }}/pre/"
        flat: no

    - name: Set client_max_body_size
      ansible.builtin.lineinfile:
        path: /etc/nginx/conf.d/app.conf
        regexp: '^\s*client_max_body_size\s+'
        line: "    client_max_body_size {{ size }};"
        validate: 'nginx -t -c %s'
      notify: reload nginx

  handlers:
    - name: reload nginx
      ansible.builtin.systemd:
        name: nginx
        state: reloaded
```

Ansible's `validate:` hook runs `nginx -t` against the proposed change *before* the file is written. The module is idempotent. `serial:` + Temporal's wave loop together give real canary discipline.

### `verify.sh`

```bash
#!/usr/bin/env bash
set -euo pipefail
HOST="$1"
EXPECTED="$2"

# Health check
curl --fail --max-time 5 "http://${HOST}/healthz" > /dev/null

# Configuration check
actual=$(ssh -o StrictHostKeyChecking=yes "${HOST}" \
  "sudo nginx -T 2>/dev/null | awk '/client_max_body_size/ {print \$2}' | tr -d ';'" \
  | head -1)

if [[ "${actual}" != "${EXPECTED}" ]]; then
  echo "MISMATCH on ${HOST}: expected=${EXPECTED} actual=${actual}" >&2
  exit 1
fi
```

---

## 4. The agent — what it can and cannot do

The central agent service is a Claude Agent SDK instance with **four tools, all read-only or plan-producing**. This is the single most important safety property of Path C: the agent physically cannot mutate anything.

```python
from claude_agent_sdk import Agent, tool
from pydantic import BaseModel
import yaml, json

class Plan(BaseModel):
    skill_id: str
    skill_version: str
    inputs: dict
    target_hosts: list[str]
    wave_pattern: list
    estimated_diff_summary: str

class SkillTools:
    @tool
    def list_skills(self) -> list[dict]:
        """Return available skills: id, version, description, tags, blast_radius."""
        return skill_registry.index()

    @tool
    def load_skill(self, skill_id: str) -> dict:
        """Return SKILL.md, metadata.yaml, and inputs.schema.json for one skill."""
        return skill_registry.load(skill_id)

    @tool
    def resolve_inventory(self, tag_filter: dict) -> list[str]:
        """Return hostnames matching tags, sorted. Read-only against inventory."""
        return inventory.query(tag_filter)

    @tool
    def submit_plan(self, plan: Plan) -> str:
        """Submit the final plan for Temporal to execute. Returns plan_id.
        Validation: skill version must be signed, inputs must match schema,
        wave_pattern must be subset of skill's allowed waves."""
        return plan_store.submit(plan)

agent = Agent(
    system_prompt=load_prompt("agent_system_prompt.md"),
    tools=[SkillTools()],
    model="claude-sonnet-4-6",
    hooks=AuditHooks(),   # every tool call → append-only audit event
)

def resolve_intent(intent: str, context: dict) -> str:
    """Called by Temporal activity. Returns plan_id."""
    return agent.run(intent, context=context)
```

What the agent cannot do: no `run_shell`, no `edit_file`, no SSH, no direct inventory writes, no network egress outside the control plane. Its maximum possible mistake is *proposing a bad plan* — which the policy layer, check-mode diff, approval gate, and verify step all exist to catch.

**Agent system prompt** (abbreviated — full version in `skills/_system_prompt.md`):

```markdown
You are the integration agent. Your job is to translate operator intent into
a signed execution plan. You never execute anything — you only propose plans
that Temporal will run through Ansible.

For every request:

1. Use `list_skills` to find the right skill. If no skill matches, stop and
   return `{"error": "no_matching_skill", "suggestion": "..."}`.
2. Use `load_skill` to read SKILL.md, metadata.yaml, inputs.schema.json.
3. Map the operator's intent to concrete inputs. Validate every input
   against the schema. Refuse to guess when inputs are ambiguous.
4. Use `resolve_inventory` with the tag filter to get target hosts.
5. Call `submit_plan` with a complete, validated Plan. Include a one-sentence
   `estimated_diff_summary` for the audit log and the approval UI.

Never invent skill IDs. Never fabricate inventory. Never bypass input schema
limits. If something seems wrong, return an error — do not compensate.
```

---

## 5. Control plane — Temporal workflow

```python
from temporalio import workflow, activity
from datetime import timedelta

@workflow.defn
class ExecuteSkill:
    def __init__(self):
        self.approved = False

    @workflow.signal
    def approve(self, by: str):
        self.approved = True

    @workflow.run
    async def run(self, intent: Intent) -> JobResult:
        plan_id = await workflow.execute_activity(
            resolve_intent, intent,
            schedule_to_close_timeout=timedelta(minutes=5),
        )
        plan = await workflow.execute_activity(load_plan, plan_id)

        # Policy gate
        if policy.requires_approval(plan):
            await workflow.execute_activity(notify_approvers, plan)
            try:
                await workflow.wait_condition(
                    lambda: self.approved,
                    timeout=timedelta(hours=4),
                )
            except TimeoutError:
                return JobResult.rejected(plan.id, "approval_timeout")

        # Wave loop with saga rollback
        applied_waves = []
        try:
            for wave in plan.waves:
                diff = await workflow.execute_activity(
                    ansible_check, wave,
                    start_to_close_timeout=timedelta(minutes=10),
                )
                await workflow.execute_activity(record_audit, diff)

                await workflow.execute_activity(
                    ansible_apply, wave,
                    start_to_close_timeout=timedelta(minutes=30),
                    retry_policy=RetryPolicy(maximum_attempts=2),
                )
                applied_waves.append(wave)

                verify = await workflow.execute_activity(
                    verify_wave, wave,
                    start_to_close_timeout=timedelta(minutes=5),
                )
                if not verify.ok:
                    raise VerifyFailed(verify.details)

                if wave is not plan.waves[-1]:
                    await workflow.sleep(plan.wave_delay)

            return JobResult.success(plan.id)

        except (VerifyFailed, ActivityError) as e:
            # Saga: inverse each applied wave in reverse order.
            for wave in reversed(applied_waves):
                await workflow.execute_activity(
                    ansible_rollback, wave,
                    start_to_close_timeout=timedelta(minutes=30),
                    retry_policy=RetryPolicy(maximum_attempts=5),
                )
            return JobResult.rolled_back(plan.id, str(e))
```

Why Temporal earns its keep here: approval waits survive worker restarts; every activity has automatic retry with exponential backoff; the saga pattern makes rollback a first-class construct rather than a tangle of try/except; every execution is replayable and queryable from the Temporal UI.

---

## 6. Audit — the non-negotiable part

Two stores, one contract:

**Postgres (hot path):** every event is a row. Events are hash-chained per job: `event.hash = sha256(prev_hash || canonical_json(event))`. The job's final event is signed by the finalizer's key. Any tampering breaks the chain.

Event types: `plan_submitted`, `policy_checked`, `approval_requested`, `approval_granted`, `wave_started`, `check_mode_diff`, `apply_started`, `apply_completed`, `verify_started`, `verify_completed`, `rollback_triggered`, `rollback_completed`, `job_finalized`.

Every event carries `job_id`, `skill_id`, `skill_version`, `wave_id`, `host` (when relevant), `actor` (agent vs. human), `hash`, `prev_hash`.

**S3 (cold path + large blobs):** pre-apply file snapshots (content-addressed), Ansible's full `stdout`/`stderr` per wave, check-mode diffs (raw), verify.sh outputs. Object-lock enabled (WORM).

Every 15 minutes, a cron signs the Postgres log's tip hash and anchors it into an S3 object-lock bucket. If the DB is ever tampered with, the anchors prove the tampering.

---

## 7. Phase plan

**Phase 0 — Foundations (1–2 weeks).** Stand up Temporal (cloud or self-host), Postgres, S3 with object lock, Vault, the skills git repo with CI (signing, Molecule tests, promotion to staging tag → prod tag). Pick 3 "starter skills" from your team's most-run manual procedures.

**Phase 1 — First end-to-end (2–3 weeks).** Build the Intent API, the Agent SDK service with its 4 tools, the Temporal workflow, the Ansible executor activity. Ship one skill (`update-nginx-client-body-size` or similar) end-to-end in staging. Prove rollback by inducing a verify failure on purpose.

**Phase 2 — Production rings (4–6 weeks).** Build the approvals gateway (Slack bot + web UI sending Temporal signals). Wire the kill switch (workflow worker respects a "paused" flag). Ship 5–10 skills covering the majority of weekly manual work. First real prod rollouts, one region at a time.

**Phase 3 — Scale and authoring (ongoing).** Ship the skill-authoring UX: a desktop tool (Cowork or similar) where an operator records a manual procedure and an authoring agent drafts the skill folder as a PR. This is where DeepAgents earns its place — planning + subagent pattern is ideal for exploratory authoring work, and the stakes are low because the output is a PR, not a prod mutation.

**Phase 4 — Path A migration (only as needed).** For skills where Ansible's model genuinely breaks down (long-lived stateful scripts, interactive debugging flows, procedures that require in-process state across steps), ship a per-host Claude Agent SDK daemon. It joins the same Temporal workflows, writes to the same audit store, loads from the same skills registry — just as a different executor backend. Existing Ansible-backed skills keep running unchanged.

---

## 8. What "done" looks like for Phase 2

An integration engineer anywhere in the world types

> *"push nginx config `client_max_body_size=50m` to all prod web hosts in EU, canary first"*

into your chat surface. Within 30 seconds a plan appears with 128 target hosts and a one-line diff summary. An on-call SRE clicks Approve in Slack. Wave 1 (one host) runs check mode, real apply, verify — complete in 90 seconds. Wave 2 (12 hosts) runs. Wave 3 (64 hosts). Wave 4 (51 hosts). Total rollout: 12 minutes. Every step is linked in the audit UI, every diff is viewable, every host has a snapshot of its prior config one click away.

If Wave 2's verify had failed, Wave 1 would have rolled back automatically and the job page would explain exactly which host returned which error, with a link to the Ansible stdout and the snapshotted pre-apply config.

At that point you are no longer a team that SSHes into boxes. You are a team that writes and reviews skills — and the skills repo is the institutional memory.

---

## 9. Vision — where this leads over 1, 3, and 5 years

Every phase above is a step toward a specific long-term picture. Name the destination up front so every near-term decision can be tested against it.

### The invariant that survives every horizon
*Agents reason. Execution substrate mutates. Control plane orchestrates. Skills are the unit of change.* This sentence is the guardrail: if a future proposal violates it, reject or reshape the proposal, not the invariant.

### Year 1 — "automated execution"
Roughly 80% of the weekly manual work the team does today is now executed by agents through signed skills. A typical day: engineers review skill PRs, approve prod rollouts in Slack, and investigate the 20% tail of genuinely novel work. Metrics to watch: share of manual runbook hours replaced by skills, mean time from intent to completed rollout, rollback-triggered rate, skill authoring throughput (PRs per week). Success looks like: nobody SSHes into a box to change a config value anymore.

### Year 2 — "composable skills and proactive agents"
Skills compose. A high-level skill like `rotate-regional-tls-fleet` calls `rotate-tls-cert-one-host` in waves across a region with its own policy envelope. The skills library grows past 100 entries; a search/discovery UX matters. The agent gains *proactive* capability: it subscribes to telemetry streams (disk, memory, error-rate, cert-expiry) and proposes skill runs before humans ask (e.g., "cert on 14 hosts expires in 7 days, propose `rotate-tls-cert` run, approve?"). Policy evolves from YAML metadata to a proper policy language (OPA/Rego) so guardrails can express cross-skill rules ("no more than one region-scope skill in flight at a time"). This is the first horizon where the agent is an active participant in operations, not just a translator of typed commands.

### Year 3 — "skills as organizational IP"
Other teams — security, platform, data — contribute skills into the same registry under their own signing keys. The integration team becomes the *skills platform team*: they own the runtime, the registry schema, the audit store, the review process. Skills are internal-visible (with appropriate RBAC) and searchable; onboarding a new engineer means "read the skills index" rather than "read the wiki and hope." Tenant-scoped self-service appears: customer-success engineers trigger `provision-tenant` skills from their own UI, with blast radius constrained to the tenant's hosts. Incident response is restructured around skills — when a page fires, the agent searches for a matching runbook skill and proposes execution within the first minute.

### Year 5 — "skills platform as a product"
The architecture from year one is still visible. The substrate is broader: Ansible is one executor of many (per-host Agent SDK workers for stateful procedures, Kubernetes operators for cluster-scoped change, Terraform activities for infra, vendor-specific SDKs for SaaS integrations). The Temporal control plane is the uniform coordinator across all of them. The skills registry is the uniform vocabulary across all of them. The audit store is the uniform truth across all of them. Multi-cloud, multi-region, multi-substrate — same workflow, same approval gates, same hash-chained audit.

The agent itself is more capable: continuous evaluation against real outcomes drives skill quality (every rollback is a training signal); cross-skill planning lets the agent decompose "resolve this incident" into a sequence of existing skills; scoped tool learning lets the agent propose *new* skills to the authoring pipeline when it notices repeated manual workarounds.

At this horizon the integration team's job isn't "integrate" in the old sense. It's *"define, review, and evolve the skills that run our global infrastructure,"* and the agents are the always-on execution workforce. A team of 15 runs what previously required 60.

### How this horizon shapes near-term decisions
Several choices in phases 0–2 only make sense once the long vision is explicit:

- **One uniform skill folder schema from day one,** even though the first 5 skills all wrap Ansible. Future executors (Agent SDK, k8s, Terraform) slot into the same schema.
- **Temporal in phase 0,** not a naive queue. The year-2 "proactive agent with telemetry-driven triggers" is a Temporal workflow pattern; building it on a queue and migrating later would cost a full quarter.
- **Signed skills + hash-chained audit in phase 1,** not phase 4. The year-3 "cross-team skills contribution" model requires trust primitives that are hard to retrofit.
- **Policy as metadata now, policy as code later.** YAML in phase 1 is fine; but keep the policy-check activity isolated behind one function call so it can be swapped for OPA/Rego in year 2 without touching workflows.
- **Skill authoring as a first-class product, not an afterthought.** Every future horizon depends on the team's ability to turn tacit knowledge into skills faster than new work arrives. Invest in the authoring UX in phase 3 even if it feels like a luxury.

### Leading indicators that tell you when to invest in the next horizon
Treat these as promotion criteria, not a schedule:

- Move to year-2 proactive agent when: 80% of manual runbook hours are skill-executed, and operators are spending measurable time *watching dashboards to decide when to run a skill* (the agent should do that).
- Move to year-3 platform mode when: at least one adjacent team has informally asked to contribute skills, OR the skills registry crosses ~50 entries and discovery becomes a friction point.
- Move to year-5 multi-substrate when: Ansible's coverage ceiling becomes the bottleneck on new skill adoption — typically when the long tail of stateful/interactive/in-cluster procedures dominates the authoring backlog.

### What the team's role becomes at each horizon
Today: SSH into boxes, run scripts, edit files. Year 1: review skill PRs, approve rollouts, investigate exceptions. Year 2: design composable skills, curate telemetry-to-skill mappings, write policy. Year 3: run a platform — schema, review process, SLOs, documentation, onboarding. Year 5: define organizational operational strategy, encoded as skills. The team grows in leverage, not headcount.

---

## 10. Worked examples — two skill archetypes

Two concrete skills are shipped alongside this doc to validate the design
against real manual tasks and to serve as templates.

### `duplicate-matching-lines-with-suffix` (mutation archetype)

A text-transform skill: find every line in a target file containing an exact
match of a string, and append a duplicate line with that string suffixed.

This skill exercises every safety primitive of the mutation path:

- Idempotent transform (re-running is a no-op; detected by checking for the
  suffixed duplicate already following the match).
- Pre-apply snapshot to the audit store.
- Dry-run produces a predicted summary (lines-to-be-added) which is recorded
  before any mutation.
- Hard cap on lines changed (`max_lines_changed`); exceeded → abort.
- Protected-path allowlist in metadata and input schema (`/etc/shadow`,
  `/boot/*`, etc., refused outright).
- Atomic replace (tmp + fsync + rename).
- `verify.sh` checks every match line has its suffixed duplicate.
- `rollback.yml` restores the snapshot.

Files: `skills/duplicate-matching-lines-with-suffix/`:
SKILL.md, metadata.yaml, inputs.schema.json, apply.yml, rollback.yml,
verify.sh, scripts/transform.py.

Key design insight this example reveals: **skills should wrap a tight,
testable script rather than inline logic in YAML**. The Python transform
is ~100 lines, unit-testable, and version-pinned. Ansible orchestrates
(snapshot → dry-run → cap check → apply → post-snapshot); the script
does the one thing that actually mutates. This keeps the mutation surface
small and the skill's correctness provable.

### `top-process-check` (diagnostic archetype)

A read-only skill: run `/usr/bin/top`, parse, average across samples,
extract top-5 CPU and top-5 MEM processes, emit a structured report with
alerts when thresholds are exceeded.

This skill exercises the diagnostic path:

- `operation_type: diagnostic` in metadata — no inverse required.
- `approval_required_if: []` — read-only is safe to run anywhere.
- `max_parallel_hosts: 200` — fan out wide, no blast radius concern.
- Structured JSON output schema documented in SKILL.md.
- Self-verification: the report is the skill's output and verifies itself
  (well-formed JSON + valid severity + valid alert entries).

Files: `skills/top-process-check/`:
SKILL.md, metadata.yaml, inputs.schema.json, apply.yml,
verify.sh, scripts/analyze_top.py.

Key design insight this example reveals: **diagnostic skills are where the
year-2 proactive-agent vision plugs in**. The metadata declares
`alert_topics: [host-health-alerts]`; in phase 1–2 alerts go to operators
only, but in year 2 a proactive subscriber can react — e.g., a
`cpu_high` alert on `python worker.py` for 10+ minutes triggers a
proposed `restart-worker-pool` skill run, gated through the approval
policy. The architecture is future-compatible with telemetry-driven
automation because diagnostic skills are first-class citizens from
day one, not bolted on later.

### `guarded-change` (composite archetype)

A higher-order skill that wraps any mutation skill with pre- and post-change
diagnostic health checks and automatic rollback on regression. Composition is
the year-2 vision's core primitive: once the registry has 20+ mutation skills
and 5+ diagnostic skills, composites multiply them without writing new
execution code.

This skill exercises the composite path:

- `operation_type: composite` — no `apply.yml`, no `rollback.yml`.
- A new file type: `compose.yaml`, a declarative step graph. Composites are
  workflow definitions, not playbooks.
- Steps reference *other skills by id + version + inputs*, or small script
  steps for local decisions (`compare_health.py`).
- Cross-step data flow via `store_as` and `{{ steps.<id>.output }}`.
- Blast radius is computed as `max(children)` at submission time, subject to
  a ceiling declared in metadata.
- Approval rules are the **union** of the composite's own rules and every
  child's rules. Composites never weaken a child's approval requirements.
- Rollback is *cascading*, not local: on regression, the composite coordinator
  calls `RollbackSkill(inner_job_id)` and the inner skill's own `rollback.yml`
  runs as a standard child workflow. The composite records the cascade, not
  the mechanics.
- Nesting depth is capped (`max_nesting_depth: 3`) and self-nesting is
  refused, so composites cannot infinitely recurse.

Files: `skills/guarded-change/`:
SKILL.md, metadata.yaml, inputs.schema.json, compose.yaml,
verify.sh, scripts/compare_health.py.

**Composites introduce a second Temporal workflow shape** — the parent
`ExecuteComposite` that spawns a child `ExecuteSkill` per step:

```python
@workflow.defn
class ExecuteComposite:
    @workflow.run
    async def run(self, plan: CompositePlan) -> JobResult:
        step_outputs: dict[str, Any] = {}
        applied_steps: list[str] = []

        for step in plan.compose.steps:
            if step.kind == "skill":
                # Spawn a standard ExecuteSkill workflow as a child.
                child_plan = await resolve_child_plan(step, plan, step_outputs)
                child_result = await workflow.execute_child_workflow(
                    ExecuteSkill.run, child_plan,
                    id=f"{plan.job_id}/{step.id}",
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
                if not child_result.ok:
                    if step.on_fail == "abort_composite":
                        await cascade_rollback(applied_steps)
                        return JobResult.rolled_back(plan.job_id, f"{step.id}_failed")
                    # rollback_step <id>: inverse that step only, then continue/abort
                    await cascade_rollback_one(step.on_fail.target, applied_steps)
                    return JobResult.rolled_back(plan.job_id, f"{step.id}_failed")
                step_outputs[step.id] = child_result.output
                applied_steps.append(step.id)

            elif step.kind == "script":
                # Run the composite's own decision script inside an activity.
                result = await workflow.execute_activity(
                    run_script_step, step, step_outputs,
                    start_to_close_timeout=timedelta(minutes=5),
                )
                step_outputs[step.id] = result
                # Map result → next action via step.on_result
                action = step.on_result.get(result.verdict, "continue")
                if action.startswith("rollback_step "):
                    target = action.split()[1]
                    await cascade_rollback_one(target, applied_steps)
                    return JobResult.rolled_back(plan.job_id, f"{step.id}:{result.verdict}")

            elif step.kind == "composite_event":
                await workflow.execute_activity(write_composite_event, step, step_outputs)

        return JobResult.success(plan.job_id)


async def cascade_rollback_one(target_step: str, applied: list[str]) -> None:
    """Invoke the target child's rollback via its own workflow id."""
    if target_step not in applied:
        return
    await workflow.execute_activity(
        rollback_child_skill, target_step,
        retry_policy=RetryPolicy(maximum_attempts=5),
    )
```

Key design insight this example reveals: **composites expand the surface
without expanding the mutation surface.** Every new composite is just a new
step graph; no new Ansible, no new bash, no new agent tools. The control
plane grows combinatorially in capability but linearly in code — and
critically, every composite execution still produces a hash-chained audit
trail made up of standard child-workflow events, so "what did the system
do?" has the same answer regardless of whether the job was a single skill
or a 5-step composite.

### What the three examples together imply for the architecture

- **One skill folder schema handles all three archetypes without branching.**
  Mutation skills ship `apply.yml` + `rollback.yml` + `verify.sh`.
  Diagnostic skills ship `apply.yml` + self-verifying `verify.sh` and leave
  `inverse: null`. Composite skills ship `compose.yaml` + `verify.sh` and no
  playbooks of their own. One registry, one signing path, one audit contract.
- **Two Temporal workflow shapes cover all cases.** `ExecuteSkill` runs
  mutation and diagnostic skills (with conditional saga). `ExecuteComposite`
  runs composites by spawning child `ExecuteSkill` invocations. Both write
  into the same hash-chained audit store.
- **The agent's four-tool surface handles all three.** No new tools for
  diagnostics. No new tools for composites — the agent just picks a
  composite skill and fills in the nested `inner_skill_id` + inputs; the
  control plane does the child resolution.
- **Composites are how year-1 infrastructure delivers year-2 vision.**
  The *same* agent, *same* control plane, *same* registry — once composites
  exist, you can wrap every mutation skill with `guarded-change`, subscribe
  composites to telemetry topics, and you have proactive self-healing
  without rewriting anything.

---

## 11. Orchestration agent layer

Everything described so far uses a single reasoning agent — the **intent
resolver** from section 4. That agent is *task-scoped*: intent → one plan →
submit. It holds no conversation, no investigation state, no memory of past
incidents. That's the correct shape for its job.

Several year-2+ capabilities need a different shape: reasoning *across* many
skill invocations over a session, an incident, an authoring task. That is
the orchestration agent layer — **L3** in the layered model.

### The four-layer stack

- **L0 — Execution substrate (Ansible, later also per-host Agent SDK
  workers, k8s operators, Terraform).** The only layer that mutates.
- **L1 — Control plane (Temporal).** Durable workflows, saga rollback,
  approvals, policy, hash-chained audit.
- **L2 — Intent resolver.** One agent, four read-only tools, one plan per
  call. Stateless.
- **L3 — Orchestration agents.** Session-scoped. Multi-skill. Subagent-
  capable. Their only output is a plan or a report — they never mutate.

Plans flow downward. Audit events flow upward. The invariant from section 1
— *agents reason, execution substrate mutates, control plane orchestrates,
skills are the unit of change* — still holds: L3 agents reason *harder*, but
they still don't mutate.

### Agent archetypes

Each has its own tool surface, its own Temporal driver workflow, its own
audit contract. Multiple archetypes share the same runtime; they differ in
prompt, tools, and workflow shape.

**Planner.** High-level intent → decomposed skill sequence. *"Migrate our EU
web tier to cert v2."* Decomposes into: snapshot current, rotate on canary,
health-check, rotate remainder, verify. Presents the decomposition for
approval before executing. Tools: `list_skills`, `load_skill`,
`resolve_inventory`, `query_audit`, `submit_composite_plan`.

**IncidentResponder.** Alert → gather context → hypothesize → propose
remediation → execute on approval → verify closure. Covered in full below
and shipped as the canonical L3 template at `agents/incident-responder/`.

**Advisor.** Pending approval → structured summary for the human reviewer.
Surfaces what the plan actually does, compares to historical similar jobs
from the audit store, flags anomalies (*"this is 3× the blast radius of the
last 5 runs of this skill"*). Tools: `load_plan`, `query_audit`,
`load_skill`, `emit_approval_summary`. Purely supplementary to human
judgment — cannot approve or reject on its own.

**SkillAuthor.** Terminal recording + operator intent → draft skill folder
as a git PR. Tools: `read_recording`, `list_skills` (for pattern matching),
`scaffold_skill_folder`, `open_git_pr`. The low-stakes agent: its output is
a PR, not a mutation, reviewed by humans before it enters the registry.

**Curator (year 3).** Periodic review agent. Reads recent skill runs,
failure rates, drift; proposes deprecations, version bumps, or new
composites. Tools: `query_audit`, `list_skills`, `query_skill_versions`,
`draft_skill_change_pr`. Runs on a schedule, not on intent.

### Coordination model — no agent-to-agent chat

Multi-agent chat is where reasoning goes to die. This architecture forbids
it. L3 agents coordinate through exactly three shared surfaces:

1. **Temporal workflows** — state, signals, child workflows.
2. **The audit store** — a read-only history of what other agents did.
3. **The skills registry** — the shared vocabulary.

A Planner that needs a diagnostic does not message an IncidentResponder. It
submits a child `ExecuteSkill` workflow for a diagnostic skill, which is
itself a standard primitive. The boundary between agents is always a
workflow — durable, auditable, replayable, kill-switchable.

### Durability — every agent decision is a Temporal activity

Orchestration agents are not long-lived Python processes holding session
state. Each reasoning step is a `run_agent_reason_step` activity inside a
Temporal driver workflow. The workflow holds the durable state: accumulated
diagnostics, hypotheses, proposed plan, execution outcome, closure report.
The agent service can restart mid-incident; the workflow resumes from its
last completed activity.

This single design choice buys enormous things:
- Session state survives restarts, crashes, deploys.
- Humans can intervene via signals (`approve`, `override`, `pause`).
- Every reasoning step is a replayable activity — you can re-run an
  incident response against a new model version for evaluation.
- Cost and wall-clock caps (`max_reason_steps`, `max_diagnostics`,
  `session_timeout`) are enforced by the workflow, not by prompt
  discipline.

### Safety at L3 — layered, not trust-based

Four independent safety properties stack:

1. **L3 cannot mutate.** Enforced by tool surface, not prompt. Tool-surface
   enforcement is declarative — `metadata.yaml` lists `allowed_tools` and
   `disallowed_tool_classes`; the loader refuses to start if the runtime
   exposes a tool class that is not allowlisted.
2. **L3 outputs are L2 inputs.** A proposed remediation goes through the
   same plan-submission path as a human or intent-resolver submission. It
   re-validates against the skill's `inputs.schema.json` and the policy
   gateway. L3's judgment is not trusted; the policy layer is.
3. **Approvals at every escalation threshold.** The agent's `metadata.yaml`
   declares an `auto_execute_policy` — when, if ever, the agent's plan may
   skip human approval. For IncidentResponder the default is `never_if:
   env=prod` and `never_if: blast_radius_gte=service_level`.
4. **Scoped kill switch.** Pausing `kill_switch_group:
   orchestration-agents` pauses all L3 agents without touching human-
   submitted jobs.

No single property is load-bearing. An agent that hallucinates a skill name
is caught by (2). An agent whose tool surface is accidentally widened is
caught by (1). An agent proposing a prod mutation is caught by (3). An
entire agent class misbehaving is caught by (4).

### Subagents — narrow delegation, not collaboration

Some incidents benefit from specialized reasoning — log summarization,
alert correlation, trace analysis. L3 agents may spawn subagents via the
Agent SDK's native mechanism. Each subagent has its own narrower tool
surface (often just one tool) and returns a summary to the parent.

Subagents are delegation, not collaboration. A subagent never starts
another subagent of its own kind. Subagents are listed explicitly in the
parent's `metadata.yaml` under `allowed_subagents` with pinned versions.

### Walked example — IncidentResponder end-to-end

An alert fires: *"CPU > 80% sustained on web-eu-03 for 10 minutes."*

1. `IncidentResponse` workflow starts. `run_agent_reason_step` activity
   invokes the agent with the initial alert.
2. Agent calls `query_alert_context(alert_id)` → affected hosts, recent
   deploys, correlated alerts.
3. Agent decides: "need to see what's eating CPU." Calls
   `run_diagnostic_skill(top-process-check, {sample_count: 3},
   [web-eu-03])`. The activity spawns a child `ExecuteSkill` workflow,
   awaits result.
4. Agent receives report: process `python worker.py` at 87% CPU sustained.
5. Agent calls `query_audit({host: web-eu-03, skill_id:
   deploy-worker-service, time_range_hours: 6})` → finds a deploy 4 hours
   ago that coincides with when CPU climbed.
6. Agent forms top hypothesis: "worker deploy introduced a regression,
   propose rollback of that deploy."
7. Agent calls `propose_remediation_plan`:
   - `skill_id: deploy-worker-service`
   - `skill_version: previous-signed-version-from-audit`
   - `target_hosts: [web-eu-03]` (start small)
   - wrapped in `guarded-change` composite with `top-process-check` as
     health guard.
8. Policy gateway: `env=prod, blast_radius=service_level` → approval
   required. Slack bot pings on-call with Advisor-agent-generated summary.
9. On-call approves. Temporal signal `approve` fires. Control plane starts
   the `guarded-change` composite workflow (child of the IncidentResponse).
10. Composite runs: baseline top-check → rollback deploy → post top-check
    → compare_health decides *no regression, severity improved ok→ok* →
    commit. Everything hash-chained into audit.
11. IncidentResponse workflow runs `run_closure_diagnostic` — top-check
    shows CPU normal. Closure verified.
12. `write_incident_report` emits the full hash-chained report: original
    alert, every diagnostic, reasoning trace, proposed plan, approval
    record, child workflow outcomes, closure verification.
13. Workflow closes with `outcome: resolved`. Slack updated.

Total wall clock: ~15 minutes. Zero human actions between "approve" click
and "resolved." Every reasoning step, tool call, and child workflow is
inspectable in the Temporal UI and replayable.

### When to introduce the orchestration layer

Phase 3, tied to the year-1-to-year-2 transition. Introduce in this order:

1. **Advisor first.** Lowest risk — purely supplementary to human approval.
   Starts teaching the team to trust agent-generated summaries before any
   agent proposes mutations.
2. **Planner second.** Reuses the existing human-intent → plan path, just
   for multi-step intents. No new safety surface beyond what composites
   already introduced.
3. **IncidentResponder third.** Requires telemetry integration and mature
   diagnostic skill library. Deploy behind `auto_execute_policy:
   never_if: env=prod` for the first quarter; measure time-to-resolution
   and hypothesis precision against on-call baseline. Promote to auto-
   execute scopes incrementally.
4. **SkillAuthor fourth.** Quality-of-life, not critical path. Ship once
   the skills library crosses ~20 entries and authoring bandwidth becomes
   the bottleneck.
5. **Curator (year 3).** Scheduled, low-stakes, PR-only output.

### Canonical L3 template

A complete IncidentResponder is shipped at `agents/incident-responder/`:

- `README.md` — responsibility boundaries, session lifecycle, safety model.
- `metadata.yaml` — allowed tools, disallowed tool classes, skill-
  invocation restrictions, model pin, reasoning caps, auto-execute policy,
  subagents.
- `system_prompt.md` — the six core rules (cannot mutate, ground claims,
  one hypothesis at a time, prefer existing skills, minimal blast radius,
  propose-don't-persuade) and the expected output shape.
- `tools.py` — the five tool definitions as thin adapters over the control
  plane client, enforcing `operation_type: diagnostic` at
  `run_diagnostic_skill`.
- `workflow.py` — the Temporal driver with the four phases (investigation
  loop, submit+approve, closure, report) and durable session state.

Every future L3 agent follows the same folder shape. Signing, versioning,
registry, and kill-switch behavior are uniform across agents and skills.

---

## 12. What this design deliberately *doesn't* do

- **No per-host daemon in Phase 1–3.** You gain that only when the work demands it (Path A migration).
- **No agent on hosts.** The agent reasons in one central service. Hosts never receive LLM-generated shell.
- **No "LLM writes playbooks on the fly."** Skills are human-reviewed, signed, version-pinned. The agent *selects and parameterizes* signed playbooks; it does not synthesize them at runtime for prod use.
- **No framework lock-in on the agent.** The agent is 300 lines of Python wrapping Claude Agent SDK. Swap to OpenAI Agents SDK or raw LangGraph if needed; the tool contract is the only thing downstream cares about.
- **No control-plane reliability built on an agent framework.** Temporal owns durability, retries, rollbacks, approvals. The agent is one activity inside one workflow.

---

## The clean line

One more time: **agents reason, Ansible mutates, Temporal orchestrates, skills are the unit of change.** Every piece of this plan — the tool surface, the skill folder, the workflow, the audit chain — exists to preserve that invariant as the system grows.
