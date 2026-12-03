from __future__ import annotations

from typing import Self

from django.conf import settings
from django.db import models
from django.db.models import Q
from django_spec_agents.connectors import AbstractConnector, ConnectorPolicy, UrlPolicy

from board.models import Organisation
from connectors.loopback import loopback_url_policy


class Connector(AbstractConnector):
    """A remote MCP server in an organisation: the team's when `owner` is empty, else one
    member's own. Who sees and writes which is `connectors/policy.py`."""

    organisation = models.ForeignKey(
        Organisation, related_name="connectors", on_delete=models.CASCADE
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="connectors",
        on_delete=models.CASCADE,
    )

    @classmethod
    def connector_policy(cls) -> ConnectorPolicy[Self]:
        from connectors.policy import OrganisationConnectorPolicy

        return OrganisationConnectorPolicy()

    @classmethod
    def url_policy(cls) -> UrlPolicy:
        return loopback_url_policy() if settings.CONNECTORS_ALLOW_LOOPBACK else UrlPolicy()


class ConnectorCredential(models.Model):
    """One user's credential for a connector, or its shared one under `user=None`, as Fernet
    ciphertext; a refresh swaps `ciphertext` only where it still holds the value it read."""

    connector = models.ForeignKey(Connector, related_name="credentials", on_delete=models.CASCADE)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="+",
        on_delete=models.CASCADE,
    )
    ciphertext = models.TextField()
    expires_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["connector", "user"],
                condition=Q(user__isnull=False),
                name="connector_credential_one_per_user",
            ),
            models.UniqueConstraint(
                fields=["connector"],
                condition=Q(user__isnull=True),
                name="connector_credential_one_shared",
            ),
        ]


class ConnectorClient(models.Model):
    """The OAuth client a connector registered at its authorization server (RFC 7591), per
    redirect URI, so a second sign-in reuses it; the client secret is ciphertext."""

    connector = models.ForeignKey(Connector, related_name="clients", on_delete=models.CASCADE)
    issuer = models.URLField(max_length=2048)
    redirect_uri = models.URLField(max_length=2048)
    ciphertext = models.TextField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["connector", "issuer", "redirect_uri"], name="connector_client_once"
            )
        ]
