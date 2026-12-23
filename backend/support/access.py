from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import QuerySet


def customers() -> QuerySet[Any]:
    """Everyone support may log in as."""
    return get_user_model().objects.filter(is_active=True, is_staff=False, is_superuser=False)


def may_impersonate(actor: Any, subject: Any) -> bool:
    """Reads both people again, since an agent run holds them as they were when it began."""
    support = get_user_model().objects.filter(pk=actor.pk, is_active=True, is_staff=True)
    return support.exists() and customers().filter(pk=subject.pk).exists()
