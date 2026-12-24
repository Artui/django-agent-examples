from __future__ import annotations

import pytest
from pydantic_ai.models.test import TestModel
from pydantic_ai.tools import RunContext
from pydantic_ai.usage import RunUsage

from agent.server import agent
from board.specs import descriptions

TOOLS = ["create_event", "list_events", "list_team_events", "move_event", "reorder_event"]


@pytest.mark.parametrize("name", TOOLS)
async def test_the_served_spec_tool_carries_the_board_description(name: str) -> None:
    """A registry source reaches the model with no description: the served toolset must not."""
    assert agent._spec_capability is not None, "a registry source is built per request, bare"
    toolset = agent._spec_capability.get_toolset()
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())

    served = await toolset.get_tools(ctx)

    assert descriptions[name]
    assert served[name].tool_def.description == descriptions[name]
