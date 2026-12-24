from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.db.models import QuerySet
from django.http import HttpRequest
from django_service_specs import Impersonating

from board.models import Membership, NamedAgent


class OrganisationAgentPolicy:
    """An organisation's members address its agents; its admins edit and answer for them."""

    def visible(self, request: HttpRequest) -> QuerySet[NamedAgent]:
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return NamedAgent.objects.none()
        return NamedAgent.objects.filter(organisation__memberships__user=user)

    def can_mention(self, request: HttpRequest, agent: NamedAgent) -> bool:
        """Not while viewing as a customer, whom the agent's work would then be done for."""
        if isinstance(getattr(request, "runs_as", None), Impersonating):
            return False
        return _member(request.user, agent) is not None

    def can_delegate(self, chain: Sequence[Any], agent: NamedAgent) -> bool:
        """Asked again by the worker, so somebody who left since they asked is refused."""
        return all(_member(one, agent) is not None for one in chain)

    def can_write(self, request: HttpRequest, agent: NamedAgent) -> bool:
        return _administers(request.user, agent)

    def sponsor_valid(self, agent: NamedAgent) -> bool:
        return _administers(agent.sponsor, agent)


def _member(user: Any, agent: NamedAgent) -> Membership | None:
    if user is None or not user.is_authenticated:
        return None
    return Membership.objects.filter(user=user, organisation_id=agent.organisation_id).first()


def _administers(user: Any, agent: NamedAgent) -> bool:
    membership = _member(user, agent)
    return membership is not None and membership.is_admin
