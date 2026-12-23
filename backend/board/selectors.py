from __future__ import annotations

from typing import Any

from django.db.models import QuerySet

from board.models import Event


def list_events(*, user: Any) -> QuerySet[Event]:
    """Every event belonging to the acting user, in board order."""
    return Event.objects.filter(owner=user)
