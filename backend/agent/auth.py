from __future__ import annotations

import re
from typing import Any

from django.http import HttpRequest
from rest_framework.authtoken.models import Token


def token_user(request: HttpRequest) -> Any:
    """The active user of the board API's token, since AG-UI views run no DRF authentication."""
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "token" or not key.strip():
        return None
    active = Token.objects.select_related("user").filter(user__is_active=True)
    token = active.filter(key=key.strip()).first()
    return None if token is None else token.user


# A connector's sign-in popup opens `authorize/`, and the provider redirects to
# `callback/`: plain browser navigations, so no token header can ride on them.
_SIGN_IN_PATH = re.compile(r"/connectors/[^/]+/(authorize|callback)/$")


def token_or_sign_in_session_user(request: HttpRequest) -> Any:
    """The token's user, else on a connector's sign-in GET the session's (CSRF-safe: a GET)."""
    user = token_user(request)
    if user is not None:
        return user
    if request.method != "GET" or not _SIGN_IN_PATH.search(request.path):
        return None
    session_user = getattr(request, "user", None)
    return session_user if getattr(session_user, "is_authenticated", False) else None
