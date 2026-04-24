"""
Control plane — the durable workflow orchestration layer.

Public surface:
  - client.ControlPlaneClient    (the API agents and operators call)
  - workflows.ExecuteSkill       (Temporal workflow for atomic skills)
  - workflows.ExecuteComposite   (Temporal workflow for composite skills)

Everything in this package is a starter stub. Real implementations live in
the Phase 1/2 build plan (see docs/agent-automation-implementation.md §7).
"""
from __future__ import annotations

from .exceptions import (
    SkillNotFound,
    SkillWrongOperationType,
    PlanRejectedByPolicy,
    InputValidationError,
)

__all__ = [
    "SkillNotFound",
    "SkillWrongOperationType",
    "PlanRejectedByPolicy",
    "InputValidationError",
]
