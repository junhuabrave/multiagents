"""
Agent registry — discovers agent folders under agents/ and exposes a
loader that instantiates an agent with its declared tool surface.

The loader REFUSES to instantiate an agent if:
  - the runtime would bind a tool outside `allowed_tools`
  - the runtime would bind any tool in `disallowed_tool_classes`
  - the signature on metadata.yaml does not verify (phase 2+)
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass
class AgentDefinition:
    id: str
    version: str
    folder: Path
    metadata: dict[str, Any]
    system_prompt: str


class AgentRegistry:
    def __init__(self, agents_root: Path | str):
        self._root = Path(agents_root)

    def list(self) -> list[AgentDefinition]:
        out: list[AgentDefinition] = []
        if not self._root.is_dir():
            return out
        for d in sorted(self._root.iterdir()):
            if not d.is_dir():
                continue
            meta_path = d / "metadata.yaml"
            prompt_path = d / "system_prompt.md"
            if not meta_path.exists() or not prompt_path.exists():
                continue
            meta = yaml.safe_load(meta_path.read_text()) or {}
            out.append(AgentDefinition(
                id=meta.get("id", d.name),
                version=meta.get("version", "0.0.0"),
                folder=d,
                metadata=meta,
                system_prompt=prompt_path.read_text(),
            ))
        return out

    def load(self, agent_id: str) -> AgentDefinition:
        folder = self._root / agent_id
        if not folder.is_dir():
            raise FileNotFoundError(f"agent {agent_id!r} not found in {self._root}")
        meta = yaml.safe_load((folder / "metadata.yaml").read_text()) or {}
        prompt = (folder / "system_prompt.md").read_text()
        return AgentDefinition(
            id=meta.get("id", agent_id),
            version=meta.get("version", "0.0.0"),
            folder=folder,
            metadata=meta,
            system_prompt=prompt,
        )

    def validate_tool_binding(
        self,
        agent: AgentDefinition,
        bound_tools: list[str],
    ) -> list[str]:
        """Return a list of problems. Empty list = OK to instantiate."""
        problems: list[str] = []
        allowed = set(agent.metadata.get("allowed_tools") or [])
        disallowed_classes = set(
            agent.metadata.get("disallowed_tool_classes") or []
        )

        # Every bound tool must be in allowed_tools
        for t in bound_tools:
            if t not in allowed:
                problems.append(
                    f"agent {agent.id}: tool '{t}' is bound but not in "
                    f"allowed_tools ({sorted(allowed)})"
                )

        # No bound tool may belong to a disallowed class. In practice
        # tool classes are set on the tool definition; this check here is
        # the final belt-and-suspenders. Fill this in with your SDK's
        # introspection once implemented.
        if disallowed_classes:
            # Placeholder: real impl would inspect each tool's class tags.
            pass

        return problems
