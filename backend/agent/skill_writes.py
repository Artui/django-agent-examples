from __future__ import annotations

from django_spec_agents import AgentDeps
from pydantic_ai import RunContext
from pydantic_ai.capabilities import PrepareTools
from pydantic_ai.tools import ToolDefinition

_WRITES = {"create_skill", "update_skill", "enable_skill", "disable_skill"}


def own_skill_writes() -> PrepareTools[AgentDeps]:
    """Keep the skill writes out of an agent's run: `board/skill_policy.py` sees only the person."""
    return PrepareTools(_without_writes)


async def _without_writes(
    ctx: RunContext[AgentDeps], tools: list[ToolDefinition]
) -> list[ToolDefinition]:
    return [tool for tool in tools if not (ctx.deps.chain and tool.name in _WRITES)]
