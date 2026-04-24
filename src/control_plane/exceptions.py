"""Exceptions raised by the control plane client and workflows."""


class ControlPlaneError(Exception):
    """Base class."""


class SkillNotFound(ControlPlaneError):
    """Requested skill id + version is not in the registry."""


class SkillWrongOperationType(ControlPlaneError):
    """Caller attempted to invoke a skill whose operation_type is not
    allowed by the caller's policy (e.g., an L3 agent trying to run a
    mutation skill directly)."""


class PlanRejectedByPolicy(ControlPlaneError):
    """Plan failed the policy gateway (blast radius, approval rule,
    protected path, kill switch, etc.). The message carries the reason."""


class InputValidationError(ControlPlaneError):
    """Plan inputs did not validate against the referenced skill's
    inputs.schema.json."""


class AuditChainBroken(ControlPlaneError):
    """The audit store's hash chain is broken — never raise from normal
    code paths; only the audit verifier raises this."""
