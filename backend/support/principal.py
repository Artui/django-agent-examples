from __future__ import annotations

from typing import Any

from django_service_specs import Impersonating

from support.models import Impersonation


def current_impersonation(user: Any) -> Impersonation | None:
    """The user's switch, whether or not the policy still allows it."""
    if not getattr(user, "is_authenticated", False):
        return None
    return Impersonation.objects.select_related("actor", "subject").filter(actor=user).first()


def runs_as(user: Any) -> Any:
    """Whom a signed-in user's calls run as; the kernel asks the policy on each of them."""
    switch = current_impersonation(user)
    return user if switch is None else Impersonating(actor=user, subject=switch.subject)


class ImpersonationMixin:
    """The hook of both HTTP packages; list it before their view, or it is never asked."""

    def get_principal(self, request: Any) -> Any:
        return runs_as(request.user)
