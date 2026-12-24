from __future__ import annotations

from typing import Any

from django_service_specs import PermissionCheck


class MayViewEvents(PermissionCheck):
    """The Django permission to view any event, which a superuser has and a member is not given."""

    message = "You may not see the team's events."

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return principal.has_perm("board.view_event")
