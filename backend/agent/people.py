from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from django.db.models import Q, QuerySet
from django.http import HttpRequest
from django_ag_ui import MentionMatch, MentionRef, agent_mention_source
from django_service_specs import NotPermitted, PrincipalUnavailable, dispatch

from agent.impersonation import request_principal
from board.models import Membership, NamedAgent
from board.specs import list_colleagues_spec

_KIND = "person"


def _colleagues(request: HttpRequest) -> QuerySet[Membership]:
    """The people on the board shown, a customer's while viewing as one, if the policy allows."""
    try:
        return dispatch(
            list_colleagues_spec, principal=request_principal(request), arguments={}
        ).value
    except (NotPermitted, PrincipalUnavailable):
        return Membership.objects.none()


# Which agents, and whether this person may ask one, is `board/named_agent_policy.py`.
_agents = agent_mention_source(NamedAgent)


def _search(request: HttpRequest, query: str) -> list[MentionMatch]:
    named = (
        Q(user__username__icontains=query)
        | Q(user__first_name__icontains=query)
        | Q(user__last_name__icontains=query)
    )
    people = [
        MentionMatch(
            id=str(one.user_id), kind=_KIND, label=_name(one), description=_role(one)
        )
        for one in _colleagues(request).filter(named)
    ]
    agents = [replace(one, description="agent") for one in _agents.search(request, query)]
    return [*agents, *people]


def _resolve(request: HttpRequest, refs: Sequence[MentionRef]) -> dict[tuple[str, str], str]:
    # The browser may send any string, and a number of 19 digits can be past what the column holds.
    ids = [ref.id for ref in refs if ref.id.isdecimal() and len(ref.id) < 19]
    found = _colleagues(request).filter(user_id__in=ids)
    people = {
        (_KIND, str(one.user_id)): (
            f"{_name(one)}, {_role(one)} of {one.organisation}; username {one.user.username}"
        )
        for one in found
    }
    return {**_agents.resolve(request, refs), **people}


def _name(membership: Membership) -> str:
    return membership.user.get_full_name() or membership.user.username


def _role(membership: Membership) -> str:
    return "admin" if membership.is_admin else "member"


# Two sources cannot share a trigger. Built from the agents' so that it stays an
# `AgentMentionSource`: only one of those gives a run the agents it may hand work to.
people = replace(
    _agents,
    name="people",
    label="People and agents",
    kinds=(*_agents.kinds, _KIND),
    search=_search,
    resolve=_resolve,
)
