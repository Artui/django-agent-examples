from __future__ import annotations

from typing import Any

from django.db.models import QuerySet

from board.acting import board_owner
from board.models import Event, Membership


def list_events(*, user: Any) -> QuerySet[Event]:
    """Every event belonging to the acting user, in board order."""
    return Event.objects.filter(owner=board_owner(user))


def list_team_events(*, user: Any) -> QuerySet[Event]:
    """What is scheduled by anyone in the acting user's organisation; nothing without one."""
    return Event.objects.filter(
        owner__membership__organisation__memberships__user=board_owner(user), day__isnull=False
    ).select_related("owner")


def list_colleagues(*, user: Any) -> QuerySet[Membership]:
    """The people active in the acting user's organisation, themself included, and no agent."""
    return (
        Membership.objects.filter(
            organisation__memberships__user=user,
            user__is_active=True,
            user__agent_profile__isnull=True,
        )
        .select_related("user", "organisation")
        .order_by("user__first_name", "user__username")
    )
