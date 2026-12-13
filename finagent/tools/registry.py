"""Tool registry for FinAgent agents (blueprint section 07).

A tool is a plain Python function with a Pydantic model for its arguments.
Agents call tools by name inside the agent loop; the registry validates the
arguments, runs the function, and turns the outcome into a short observation.
A failing tool never crashes the loop: the agent sees the error and can correct itself.
A tool may be registered for some agents only: the same name can then follow a different access policy per agent
(read_artifact: the Tester reads approved artifacts and signatures, the Designer its own design draft). An agent
without its own version of a tool uses the shared one, if any.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from pydantic import BaseModel, ValidationError

from finagent.llm.structured import describe_validation_error

TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
MAX_OBSERVATION_CHARS = 100_000   # a tool result the agent sees; longer output is cut with a visible marker
MAX_ERROR_CHARS = 300


class ToolError(ValueError):
    """Raised for registry misuse (bad name, duplicate, unknown lookup)."""


@dataclass(frozen=True)
class Tool:
    """A named, documented function with validated arguments."""

    name: str
    description: str
    args_model: type[BaseModel]
    function: Callable[[Any], Any]


@dataclass(frozen=True)
class ToolResult:
    """Outcome of one tool call."""

    tool: str
    ok: bool
    output: Any = None
    error: str | None = None

    def observation(self) -> str:
        """Text the agent sees next: the output as JSON, or the error."""
        if not self.ok:
            return f"ERROR: {self.error}"
        text = json.dumps(self.output, default=str, ensure_ascii=False)
        if len(text) > MAX_OBSERVATION_CHARS:
            text = text[:MAX_OBSERVATION_CHARS] + " ... (truncated)"
        return text


class ToolRegistry:
    """All tools available in this FinAgent session."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self._scoped: dict[tuple[str, str], Tool] = {}      # (agent, tool name) -> that agent's version

    def register(self, tool: Tool, agents: Iterable[str] | None = None) -> Tool:
        """Register `tool` for every agent, or only for `agents` (their own version of the tool)."""
        if not TOOL_NAME.match(tool.name):
            raise ToolError(f"invalid tool name {tool.name!r}: use snake_case")
        keys = [(agent, tool.name) for agent in agents] if agents is not None else None
        if (tool.name in self._tools) if keys is None else any(k in self._scoped for k in keys):
            raise ToolError(f"tool {tool.name} is already registered")
        if keys is None:
            self._tools[tool.name] = tool
        else:
            self._scoped.update({key: tool for key in keys})
        return tool

    def _lookup(self, name: str, agent: str | None) -> Tool | None:
        return self._scoped.get((agent, name)) if (agent, name) in self._scoped else self._tools.get(name)

    def get(self, name: str, agent: str | None = None) -> Tool:
        tool = self._lookup(name, agent)
        if tool is None:
            raise ToolError(f"unknown tool '{name}'")
        return tool

    def names(self) -> list[str]:
        return sorted(set(self._tools) | {name for _, name in self._scoped})

    def describe(self, names: Iterable[str] | None = None) -> dict[str, str]:
        """Tool name -> description, used to build agent system prompts."""
        selected = self.names() if names is None else list(names)
        found = {name: self._tools.get(name) or next((t for (_, n), t in self._scoped.items() if n == name), None)
                 for name in selected}
        unknown = [name for name, tool in found.items() if tool is None]
        if unknown:
            raise ToolError(f"unknown tool '{unknown[0]}'")
        return {name: tool.description for name, tool in found.items()}

    def run(self, name: str, args: dict[str, Any] | None, agent: str | None = None) -> ToolResult:
        """Validate arguments and run the tool (the agent's own version, if any); every problem becomes an error."""
        tool = self._lookup(name, agent)
        if tool is None:
            suffix = f" for {agent}" if agent and any(n == name for _, n in self._scoped) else ""
            return ToolResult(tool=name, ok=False, error=f"unknown tool '{name}'{suffix}")
        try:
            parsed = tool.args_model.model_validate(args or {})
        except ValidationError as exc:
            return ToolResult(tool=name, ok=False, error=f"invalid arguments: {describe_validation_error(exc)}")
        try:
            output = tool.function(parsed)
        except Exception as exc:  # a tool bug must not crash the agent loop
            return ToolResult(tool=name, ok=False, error=f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS])
        return ToolResult(tool=name, ok=True, output=output)
    