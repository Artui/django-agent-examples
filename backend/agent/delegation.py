from __future__ import annotations

import datetime
from typing import Any

from django_ag_ui import SubAgentObserver
from django_spec_agents import AgentDeps
from pydantic_ai import Agent, RunContext
from pydantic_ai_harness import SubAgent, SubAgents

from agent.board_events import board_events
from agent.model import build_planner_model

# The hours the board's grid draws. A slot outside them cannot be dropped on,
# so calling it free would offer the user something the page cannot show.
BOARD_HOURS = range(8, 19)


def free_hours(ctx: RunContext[AgentDeps], day: str) -> dict[str, Any]:
    """The hours on `day` (an ISO date) where nothing on the acting user's board starts."""
    held = set(
        board_events(ctx)
        .filter(day=datetime.date.fromisoformat(day))
        .exclude(start_hour=None)
        .values_list("start_hour", flat=True)
    )
    return {"day": day, "free": [hour for hour in BOARD_HOURS if hour not in held]}


planner: Agent[AgentDeps, str] = Agent(
    build_planner_model(),
    name="planner",
    description="Finds the free hours on one day of the user's board.",
    deps_type=AgentDeps,
    instructions=(
        "You find free hours on a scheduling board. Call `free_hours` for the day "
        "the task names and answer with the free hours, in one sentence."
    ),
    tools=[free_hours],
)


def planner_subagents() -> SubAgents:
    """The bare delegation, with no observer: what `delegation()` wraps."""
    return SubAgents(agents=[SubAgent(planner)])


def delegation() -> SubAgentObserver:
    """A delegation capability for one mount: the planner, observed."""
    return SubAgentObserver(planner_subagents())
