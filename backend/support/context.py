from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user
from django.http import HttpRequest

from support.principal import current_impersonation


def impersonation(request: HttpRequest) -> dict[str, Any]:
    """The login's switch for a page no spec serves, where `request.user` may be the subject."""
    return {"impersonation": lambda: current_impersonation(get_user(request))}
