from __future__ import annotations

from typing import Any

from django_admin_agent import bind_acting_request
from django_admin_agent.tools.shell.query_model import query_model as admin_query_model
from django_spec_agents import AgentDeps
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.toolsets import AbstractToolset


def query_model(
    ctx: RunContext[AgentDeps],
    app_label: str,
    model: str,
    filter: dict[str, Any] | None = None,
    order_by: list[str] | None = None,
    fields: list[str] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Read a model's rows as the user's own admin shows them; `filter` takes Django lookups."""
    with bind_acting_request(ctx.deps.call_context["request"]):
        return admin_query_model(
            app_label, model, filter=filter, order_by=order_by, fields=fields, limit=limit
        )


def staff_reads() -> AbstractToolset[AgentDeps]:
    """The admin agent's `query_model` on another mount, offered only to staff."""
    tools: FunctionToolset[AgentDeps] = FunctionToolset(id="staff-reads")
    tools.add_function(query_model, metadata={"annotations": {"readOnlyHint": True}})
    return tools.filtered(lambda ctx, tool_def: _staff_request(ctx.deps))


def _staff_request(deps: AgentDeps) -> bool:
    """Whether the run has a request to read as, and a staff user behind it."""
    return "request" in deps.call_context and bool(getattr(deps.user, "is_staff", False))
