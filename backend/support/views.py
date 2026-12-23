from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, HttpResponseBase, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe
from rest_framework.request import Request
from rest_framework.views import APIView

from board.models import EventChange
from support.access import customers, may_impersonate
from support.models import Impersonation
from support.principal import current_impersonation


@require_safe
def support(request: HttpRequest) -> HttpResponseBase:
    """Never a colleague's changes: support may not open that board, so its titles stay out."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("support"))
    if not request.user.is_staff:
        raise PermissionDenied
    seen = Q(owner=request.user) | Q(owner__in=customers())
    changes = EventChange.objects.filter(seen).select_related("owner", "made_by")
    context = {"customers": customers().order_by("username"), "changes": changes[:20]}
    return render(request, "support/support.html", context)


@require_POST
def start(request: HttpRequest, pk: int) -> HttpResponseBase:
    """A missing subject and a refused one answer alike, so the URL tells nobody which ids exist."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("support"))
    subject = get_user_model().objects.filter(pk=pk).first()
    if subject is None or not may_impersonate(request.user, subject):
        raise PermissionDenied
    Impersonation.objects.update_or_create(
        actor=request.user, defaults={"subject": subject, "started_at": timezone.now()}
    )
    return redirect("board")


@require_POST
def stop(request: HttpRequest) -> HttpResponseBase:
    """Asks no policy: someone it now refuses must still be able to stop."""
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("board"))
    Impersonation.objects.filter(actor=request.user).delete()
    return redirect("board")


class ImpersonationState(APIView):
    """`null`, or whom the token's user is viewing as; it answers when the policy refuses."""

    def get(self, request: Request) -> HttpResponse:
        switch = current_impersonation(request.user)
        names = switch and {"actor": switch.actor.username, "subject": switch.subject.username}
        # DRF's own `Response(None)` has an empty body, which is no JSON.
        return JsonResponse(names, safe=False)
