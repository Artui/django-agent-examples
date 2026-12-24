from __future__ import annotations

from typing import Any

from django.db.models import QuerySet

from board.models import Event, Membership


def list_events(*, user: Any) -> QuerySet[Event]:
    """Every event belonging to the acting user, in board order."""
    return Event.objects.filter(owner=user)


def list_colleagues(*, user: Any) -> QuerySet[Membership]:
    """Everyone active in the acting user's organisation, themself included; none without one."""
    return (
        Membership.objects.filter(organisation__memberships__user=user, user__is_active=True)
        .select_related("user", "organisation")
        .order_by("user__first_name", "user__username")
    )
