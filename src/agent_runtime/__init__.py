"""
Agent runtime — thin wrapper around Claude Agent SDK that enforces
`allowed_tools` and `disallowed_tool_classes` from agent metadata.yaml,
and binds every tool call to an audit hook.
"""
from .registry import AgentRegistry

__all__ = ["AgentRegistry"]
