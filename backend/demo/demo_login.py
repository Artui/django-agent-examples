from __future__ import annotations

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme

#: Who `?as=` may name: the seeded admin and the seeded member, so a connector's
#: sign-in popup, which carries no token header, has a session for either.
DEMO_USERNAMES = frozenset({"demo", "member"})

#: Where a sign-in with no `?next=` lands: the board, through the admin.
DEFAULT_DESTINATION = "/admin/board/event/"


def demo_login(request: HttpRequest) -> HttpResponse:
    """Demo only: it signs the visitor in with no password. Do not copy it."""
    if not (settings.DEBUG and settings.DEMO_AUTOLOGIN):
        return HttpResponseNotFound("Demo login is off.")
    username = request.GET.get("as", "demo")
    if username not in DEMO_USERNAMES:
        return HttpResponseNotFound("Only the seeded demo users sign in here.")
    user = get_user_model().objects.filter(username=username).first()
    if user is None:
        return HttpResponseNotFound("Run `manage.py seed_board` first.")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect(_destination(request))


def _destination(request: HttpRequest) -> str:
    """`?next=` only when it stays on this host: followed unchecked, it is an open redirect."""
    target = request.GET.get("next") or ""
    allowed = url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    )
    return target if allowed else DEFAULT_DESTINATION
