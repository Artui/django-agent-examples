from __future__ import annotations

from typing import Any

from django_admin_agent import bind_acting_request
from django_admin_agent.tools.shell.query_model import query_model as admin_query_model
from django_service_specs import Impersonating
from django_spec_agents import AgentDeps
from pydantic_ai import FunctionToolset, ModelRetry, RunContext
from pydantic_ai.toolsets import AbstractToolset

from board.models import Event

# A relation is left out, since a path through one leads to other people's rows.
_OWN_FIELDS = {field.name for field in Event._meta.concrete_fields if not field.is_relation}


def query_model(
    ctx: RunContext[AgentDeps],
    app_label: str,
    model: str,
    filter: dict[str, Any] | None = None,
    order_by: list[str] | None = None,
    fields: list[str] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Read the user's own `board.event` rows through the admin; `filter` takes Django lookups."""
    if (app_label.lower(), model.lower()) != ("board", "event"):
        raise ModelRetry("This agent reads board.event only.")
    named = [*(fields or []), *(key.lstrip("-") for key in order_by or [])]
    if not {*named, *(key.split("__")[0] for key in filter or {})} <= _OWN_FIELDS:
        raise ModelRetry(f"Name an event's own fields only: {', '.join(sorted(_OWN_FIELDS))}.")
    own = {**(filter or {}), "owner": ctx.deps.user.pk}
    with bind_acting_request(ctx.deps.call_context["request"]):
        return admin_query_model(
            app_label, model, filter=own, order_by=order_by, fields=fields, limit=limit
        )


def staff_reads() -> AbstractToolset[AgentDeps]:
    """The admin agent's `query_model`, kept to the user's own events and offered only to staff."""
    tools: FunctionToolset[AgentDeps] = FunctionToolset(id="staff-reads")
    tools.add_function(query_model, metadata={"annotations": {"readOnlyHint": True}})
    return tools.filtered(lambda ctx, tool_def: _staff_request(ctx.deps))


def _staff_request(deps: AgentDeps) -> bool:
    """Not an impersonated run: these reads are the staff member's, whatever the board shown."""
    if isinstance(deps.principal, Impersonating):
        return False
    return "request" in deps.call_context and bool(getattr(deps.user, "is_staff", False))
