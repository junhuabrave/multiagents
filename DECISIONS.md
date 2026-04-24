# Architecture & Configuration Decisions

## 1. Portable Python Interpreter Configuration (2026-04-23)

### Decision
Removed hardcoded `python.defaultInterpreterPath` from `.vscode/settings.json` in favor of VS Code's auto-detection of the `.venv/` virtual environment.

### Rationale
- **Team Portability**: Each team member checks out the repo and runs `./scripts/bootstrap.sh` to create their own `.venv/`. No need for machine-specific configuration.
- **Modern Best Practice**: VS Code now auto-detects virtual environments without explicit configuration. This reduces friction and maintenance.
- **Shared Settings**: The `.vscode/settings.json` file remains portable and can be committed without path conflicts.

### Implementation
- Removed: `"python.defaultInterpreterPath": "${workspaceFolder}/.venv/bin/python"`
- Kept: `"ansible.python.interpreterPath": "${workspaceFolder}/.venv/bin/python"` (Ansible needs explicit path due to how it invokes Python)
- Result: Each team member's environment works automatically after bootstrap

### How it Works for Teams
1. Clone the repo
2. Run `./scripts/bootstrap.sh` to create `.venv/` and install dependencies
3. Open in VS Code → automatically detects `.venv/` interpreter
4. No per-developer configuration needed

---

## 2. Required SKILL.md Documentation (2026-04-23)

### Decision
Keep `SKILL.md` as a mandatory artifact for all skill types (mutation, diagnostic, composite).

### Rationale
Despite the skill logic being implemented in Ansible (`apply.yml`, `rollback.yml`) or orchestration YAML (`compose.yaml`), `SKILL.md` serves purposes beyond the implementation:

#### Safety & Auditing
- The platform enforces reversibility and auditability. `SKILL.md` documents:
  - **Intent**: Why this skill exists and what it does in human terms
  - **Blast Radius**: What resources/hosts it affects
  - **Assumptions**: Preconditions and prerequisites
  - **Rollback Behavior**: How to safely reverse changes
- This becomes part of the signed, immutable skill record for compliance

#### Agent Decision-Making
- L3 orchestration agents (e.g., `incident-responder`) need to understand a skill's high-level behavior before invoking it
- Agents parse `SKILL.md` to reason about intent, constraints, and safety guardrails
- Raw Ansible syntax is not sufficient for autonomous agent reasoning

#### Code Review & Trust
- In a distributed, high-stakes automation platform, reviewers need plain-English context
- Enables approval workflows that require human understanding, not just syntax validation

#### Contract Enforcement
- The validator (`scripts/validate_skills.py`) enforces that every skill ships `SKILL.md`
- This is a lightweight friction point that ensures documentation quality

### Trade-offs
- Requires an extra file per skill (minimal overhead)
- Could be optional for diagnostic skills (read-only, lower risk), but consistency is valuable

### Future Options
If the requirement becomes burdensome:
- Could relax the validator to make it optional for specific `operation_type`s
- Could auto-generate a minimal `SKILL.md` from metadata + Ansible comments
- For now: keep the requirement as designed

---

## References
- See `docs/agent-automation-implementation.md` §3 (Skill Contract) and §10 (Examples)
- See README.md "Safety invariants" section for platform design principles
