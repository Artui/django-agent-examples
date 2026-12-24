from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.db.models import QuerySet
from django.http import HttpRequest

from board.models import Membership, Routine


class OwnRoutinesPolicy:
    """Each member sees and writes their own routines, in the organisation they belong to.

    An agent's standing duty is left to the package's default: its sponsor alone."""

    def visible(self, request: HttpRequest) -> QuerySet[Routine]:
        membership = _membership(request.user)
        if membership is None:
            return Routine.objects.none()
        return Routine.objects.filter(
            organisation_id=membership.organisation_id, requester_id=request.user.pk
        )

    def can_write(self, request: HttpRequest, routine: Routine) -> bool:
        membership = _membership(request.user)
        if membership is None or routine.organisation_id != membership.organisation_id:
            return False
        return routine.requester_id == request.user.pk

    def can_run(self, chain: Sequence[Any], routine: Routine) -> bool:
        """A firing has no request: each link must still be active and in the organisation."""
        return all(_belongs(one, routine.organisation_id) for one in chain)

    def new_routine(self, request: HttpRequest) -> Routine:
        membership = _membership(request.user)
        if membership is None:
            return Routine()
        return Routine(organisation_id=membership.organisation_id)


def _belongs(user: Any, organisation_id: int) -> bool:
    membership = _membership(user)
    return (
        user.is_active and membership is not None and membership.organisation_id == organisation_id
    )


def _membership(user: Any) -> Membership | None:
    if user is None or not user.is_authenticated:
        return None
    return Membership.objects.filter(user=user).first()
