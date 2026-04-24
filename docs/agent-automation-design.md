# Agent-Based Automation for a Global Integration Team

**Goal:** Replace manual SSH, config edits, and script runs across a global fleet of bare-metal hosts with a set of Claude agents that execute *skills* (versioned runbooks) end-to-end, with full audit trails and automatic rollback.

**Chosen shape (based on your inputs):**

- Scope: config edits on hosts + script runs & deploys
- Access model: an agent worker installed on each host
- Autonomy: full auto with audit + reversibility
- Platform: **Claude Agent SDK (Python)** as the host runtime, with a central control plane

---

## 1. Architecture at a glance

Three layers:

1. **Control plane** — central service that owns the skills registry, the job queue, the audit store, blast-radius policy, approvals for high-risk ops, and the rollback coordinator.
2. **Host agent** — a long-lived Claude Agent SDK daemon on each bare-metal box. Pulls jobs, loads the skill, executes with tightly scoped tools, streams structured audit events back.
3. **Skills library** — a git repo of versioned, signed runbooks. Each skill is a folder with `SKILL.md`, apply / verify / rollback scripts, and metadata describing blast radius and required credentials.

Everything the agent does is addressable: a job ID points to a skill version, the host it ran on, every tool call it made, the before/after diff of any file it touched, and the verification result.

---

## 2. Host agent (worker)

One Python process per host, running as a non-root service user under systemd.

**Runtime:** Claude Agent SDK (Python). It gives you first-class support for skills, a programmable tool surface, subagents for complex multi-step work, and hooks you can use to capture every tool call as an audit event. It is purpose-built for long-lived, constrained agents — more appropriate here than Claude Code (a developer CLI) or Cowork (a desktop tool).

**Responsibilities:**

- Register with the control plane on startup; advertise host tags (region, role, env, OS, installed software).
- Long-poll the job queue for jobs targeted at this host.
- On receiving a job: fetch the pinned skill version, verify its signature, hydrate secrets from Vault (short-lived), execute.
- Emit a structured event stream (JSON lines over mTLS) to the audit store for every tool call, file diff, and decision.
- Enforce local guardrails: path allowlist for edits, binary allowlist for bash, max job duration, CPU/memory caps.

**Tool surface exposed to the agent (deliberately narrow):**

- `read_file(path)` — scoped to allowed paths per skill
- `edit_file(path, patch)` — produces a unified diff; agent must apply the diff, not arbitrary rewrites
- `run_shell(cmd, args)` — binaries allowlisted per skill (e.g., `systemctl`, `nginx`, `psql`)
- `snapshot(path)` — write a content-addressed blob to the audit store before any mutation
- `http_call(url, method, body)` — internal endpoints only
- `verify(check_id)` — runs the skill's declared post-condition checks

Notice: no generic `exec` and no network egress beyond the control plane and declared internal endpoints. Full auto only works if the blast radius is bounded by the tool set, not by the model's good judgment.

**Service hardening:**

- Runs as `coworker` user, not root.
- `sudo` restricted via sudoers to the exact commands the allowlisted skills need.
- Filesystem: read-only root, writable tmpfs for working dir.
- Network egress: only control plane + internal service endpoints.
- Credentials: never on disk. Fetched per job from Vault, scoped to the job ID, expire in minutes.

---

## 3. Control plane

A small set of services, deployable on k8s or a few VMs. All stateful components are highly available and backed up.

**Components:**

- **Job dispatcher** — accepts job requests (from humans, CI, chat, scheduled), resolves target hosts from tags, enforces blast-radius policy (e.g., "nginx-config on prod: canary 1 → 10% → 50% → 100%, 10 min between waves"), writes jobs to the queue.
- **Skills registry** — git-backed. CI signs each tagged skill version. The registry exposes pinned versions to agents and blocks unsigned skills.
- **Audit store** — append-only. Hot path in Postgres (events, diffs, verifications); cold path + file snapshots in object storage (S3/MinIO). Events are per-job, tamper-evident via a hash chain.
- **Rollback coordinator** — every skill declares an inverse. On verify failure or error-rate spike, the coordinator queues the rollback skill automatically.
- **Approval gateway** — even under "full auto," a small set of ops demand a human (e.g., prod DB migrations, cross-region config). Policy-driven; Slack/web approval with a hard TTL.
- **Observability bridge** — ships job metrics to Prometheus/Datadog; links every alert to the originating job ID.
- **Kill switch** — global pause, per-skill pause, per-region pause. One button.

---

## 4. Skills — the core asset

A skill is a git-versioned folder. This is where your team's institutional knowledge lives. Every manual runbook the team has today becomes a skill.

**Folder layout:**

```
skills/
  deploy-service/
    SKILL.md              # what the agent reads
    metadata.yaml         # blast radius, required tags, secrets, inverse
    preflight.sh          # precondition checks (fails fast)
    apply/                # idempotent apply logic (scripts or declarative)
    verify.sh             # post-condition checks
    rollback/             # inverse operation
    tests/                # executed in the staging ring before promotion
```

**`SKILL.md` is where design discipline pays off.** It describes:

- The *intent* of the procedure in plain English (what / why / when).
- Preconditions the agent should check before touching anything.
- The step-by-step apply plan — at the level of "edit `/etc/nginx/conf.d/app.conf` to set `client_max_body_size` to the requested value, reload nginx, verify `/healthz` returns 200."
- Failure modes and recovery guidance.
- The rollback procedure.

**`metadata.yaml` is where safety lives.** Machine-readable:

```yaml
blast_radius: service_level       # host | service_level | cluster | region | global
required_tags: [role=web, env=prod]
required_secrets: [nginx_reload_token]
max_parallel_hosts: 5
wave_pattern: [1, 10%, 50%, 100%]
wave_delay_min: 10
inverse_skill: rollback-nginx-config
auto_rollback_on: [verify_failed, error_rate_spike]
approval_required_if: [env=prod, blast_radius=region_or_above]
```

**Skill authoring loop:**

1. An operator does the task manually once while recording their terminal.
2. An authoring tool (itself an agent) converts the recording into a draft skill — preflight, apply, verify, rollback — as a PR to the skills repo.
3. Human reviews, tightens, adds tests.
4. CI runs the skill against the staging ring. Only signed, green skills are promotable to prod.

The skill library is the team's real product. Agents are just the executor.

---

## 5. Safety and audit — what "full auto with audit" actually means

Full autonomy is only defensible if four things are true:

1. **Bounded blast radius.** No skill can affect more hosts/services than its metadata declares. The dispatcher enforces this; the host agent double-checks.
2. **Every mutation is reversible.** Every forward skill ships with an inverse skill. Every file edit is preceded by a content-addressed snapshot. `rollback jobid=X` restores the exact prior state on the exact set of hosts that were touched.
3. **Every action is attributable and inspectable.** Append-only, hash-chained event log. For any past job you can replay: who requested it, which skill version, which hosts, what diffs were applied, what verification said, what (if anything) rolled back.
4. **The system can stop itself.** Error-rate and anomaly monitors auto-pause a skill mid-rollout. A global kill switch stops the dispatcher. A per-host panic button stops that worker.

**Things that still require a human, despite "full auto":**

- First rollout of a new skill to prod.
- Any skill marked `approval_required_if` matching the job.
- Any rollback that fails its own verification (escalation).
- Credential rotations touching shared secrets.

This isn't a contradiction with "full auto" — it just means the policy, not the model, draws the line.

---

## 6. Phased build plan

**Phase 0 — Foundations (1–2 weeks).** Stand up git repo + CI for skills, pick the secret manager, pick the queue (NATS or SQS works), pick the audit store (Postgres + S3). Write one end-to-end "hello world" skill that SSH-lookalike edits a file and verifies it.

**Phase 1 — Single skill, single host (2–4 weeks).** Deploy one host agent to a dev host. Execute one real skill (e.g., "update nginx client body size and reload") end-to-end: preflight, snapshot, edit, reload, verify, audit event stream. Prove rollback works by inducing a verify failure.

**Phase 2 — Control plane MVP (4–8 weeks).** Job dispatcher with tag routing, skills registry with signing, audit store with replay, rollback coordinator, kill switch. Onboard 3–5 real skills picked by your team as highest-leverage (the things they run every week). Staging only.

**Phase 3 — Prod rollout with rings (4–6 weeks).** Canary and wave patterns enforced by the dispatcher. Observability hooks. Approval gateway. Promote agent to prod in one region, one role at a time.

**Phase 4 — Skill authoring UX (ongoing).** Terminal recorder, skill draft agent, review UI. This is what makes the system scale with your team rather than being a bottleneck on a few experts.

---

## 7. Key risks and mitigations

- **Prompt injection from log output or config content** — the agent must treat any content it reads from hosts as untrusted. Structured diffs only, never free-form rewrites; tool allowlists; no "reinterpret and re-run" loops.
- **Skill drift (skill works in staging, fails in prod because hosts drifted)** — preflight checks must be thorough; skills fail closed; host agents export a "facts" inventory the dispatcher uses to pre-filter incompatible hosts.
- **Runaway agent** — bounded tool surface, per-job CPU/memory/time caps, blast-radius caps, error-rate auto-pause, kill switch.
- **Credential sprawl** — ephemeral per-job credentials from Vault; never written to disk; scoped to skill + job.
- **Audit store corruption / tampering** — hash-chained events, periodic anchor to an external WORM store (e.g., S3 with object lock).
- **Agent version skew across hosts** — the host agent self-reports its version; the dispatcher refuses to target mismatched versions for a given skill.

---

## 8. Why Claude Agent SDK vs. alternatives

- **Claude Agent SDK (recommended).** Purpose-built for custom, long-lived agents. Python and TypeScript bindings. First-class skills, subagents, programmable tool surface, hooks for audit at every tool call. Runs happily as a systemd daemon. You control the model, the tools, and the policy.
- **Claude Code headless.** Excellent developer CLI, but its mental model is "developer at a terminal." Running it as a per-host service across hundreds of bare-metal boxes is awkward — the constraints you need (bounded tool surface, hook-based audit, programmatic orchestration) are SDK-shaped, not CLI-shaped.
- **Cowork + skills.** This is a desktop product for operators. Wrong shape for server-side automation on hosts the operator isn't sitting in front of.

Use the SDK for the host agent and control plane. You can still use Cowork or Claude Code on the operator side for skill authoring and job triggering if you want a nice UX without building one.

---

## 9. What "done" looks like for Phase 2

A real integration engineer, sitting anywhere in the world, can type

> *"push nginx config change `client_max_body_size=50m` to all prod web hosts in EU, canary first"*

into a chat surface, watch the dispatcher resolve 400 hosts, see the canary wave complete, see the full rollout complete with a link to the audit trail, and see the verifier confirm that `/healthz` still returns 200 on every host. If the canary failed, the system rolled it back before the engineer finished their coffee, and there is a job page explaining exactly why.

At that point you are no longer a team that SSHes into boxes. You are a team that writes skills.
