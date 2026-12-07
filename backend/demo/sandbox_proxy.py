from __future__ import annotations

from pathlib import Path

from django.contrib.staticfiles import finders
from django.http import HttpRequest, HttpResponse
from django.views.decorators.http import require_safe

PAGE = "django_admin_agent/sandbox-proxy.html"


@require_safe
def sandbox_proxy(request: HttpRequest) -> HttpResponse:
    """The component's proxy page, from the admin's vendored copy, which pins the same release."""
    found = finders.find(PAGE)
    if not isinstance(found, str):
        raise LookupError(f"{PAGE} is not among the static files; is django-admin-agent installed?")
    return HttpResponse(Path(found).read_text(encoding="utf-8"), content_type="text/html")
