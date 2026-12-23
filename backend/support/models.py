from __future__ import annotations

from django.conf import settings
from django.db import models


class Impersonation(models.Model):
    """A staff member's switch, a row because a session key could not reach their API token."""

    actor = models.OneToOneField(
        settings.AUTH_USER_MODEL, related_name="impersonation", on_delete=models.CASCADE
    )
    subject = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.CASCADE
    )
    started_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"{self.actor} viewing as {self.subject}"


class ImpersonatedRun(models.Model):
    """Whom an agent run acted for, which its thread does not store and an approval must match."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.CASCADE
    )
    subject = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.CASCADE
    )
    run_id = models.CharField(max_length=255)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["actor", "run_id"], name="one_subject_per_run")
        ]

    def __str__(self) -> str:
        return f"{self.run_id}: {self.actor} as {self.subject}"
