from __future__ import annotations

from django.db.models import QuerySet
from django_service_specs import Impersonating, NotPermitted, PrincipalUnavailable, dispatch
from django_spec_agents import AgentDeps
from pydantic_ai import RunContext, ToolFailed

from board.models import Event
from board.specs import list_events_spec


def board_events(ctx: RunContext[AgentDeps]) -> QuerySet[Event]:
    """The run's board through its spec, so the policy is asked before a customer's row is read."""
    principal = ctx.deps.principal
    if not isinstance(principal, Impersonating):
        principal = ctx.deps.user
    try:
        return dispatch(list_events_spec, principal=principal, arguments={}).value
    except (NotPermitted, PrincipalUnavailable) as refused:
        raise ToolFailed(str(refused)) from refused
