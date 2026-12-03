from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

import httpx2
from django.conf import settings
from django.db import IntegrityError
from django_spec_agents.connectors import Credential, connector_http_client

from connectors.fernet import seal, unseal
from connectors.models import Connector, ConnectorClient, ConnectorCredential
from connectors.oauth_client import OAuthGrantError, refresh, revoke
from connectors.oauth_credential import OAuthCredential

logger = logging.getLogger(__name__)

WINNER_POLLS = 20
WINNER_POLL_SECONDS = 0.1


class FernetCredentialStore:
    """Credentials as Fernet ciphertext, one row per (connector, user); `get` refreshes a token
    near expiry by compare-and-swap, so two runs refreshing at once keep one winner's token."""

    async def get(self, connector: Connector, user: Any) -> Credential | None:
        row = await _row(connector, user)
        if row is None:
            return None
        payload = unseal(row.ciphertext)
        if payload["kind"] == "bearer":
            return payload["token"]
        credential = OAuthCredential.from_payload(payload)
        if not credential.expires_within(settings.CONNECTOR_REFRESH_LEEWAY_SECONDS):
            return credential.access_token
        return await self._refreshed(connector, row, credential)

    async def save(self, connector: Connector, user: Any, credential: Credential) -> None:
        payload = (
            credential.to_payload()
            if isinstance(credential, OAuthCredential)
            else {"kind": "bearer", "token": _bearer(credential)}
        )
        fields = {"ciphertext": seal(payload), "expires_at": _expiry(payload)}
        try:
            await ConnectorCredential.objects.aupdate_or_create(
                connector=connector, user_id=_user_id(user), defaults=fields
            )
        except IntegrityError:
            await ConnectorCredential.objects.filter(
                connector=connector, user_id=_user_id(user)
            ).aupdate(**fields)

    async def revoke(self, connector: Connector, user: Any) -> None:
        row = await _row(connector, user)
        if row is not None:
            await _revoke_upstream(connector, row)
            await ConnectorCredential.objects.filter(pk=row.pk).adelete()
        await _forget_clients(connector)

    async def revoke_all(self, connector: Connector) -> None:
        async for row in ConnectorCredential.objects.filter(connector=connector):
            await _revoke_upstream(connector, row)
        await ConnectorCredential.objects.filter(connector=connector).adelete()
        await _forget_clients(connector)

    async def _refreshed(
        self, connector: Connector, row: ConnectorCredential, credential: OAuthCredential
    ) -> str | None:
        client = connector_http_client(type(connector).url_policy())
        try:
            fresh = await refresh(client, credential)
        except OAuthGrantError as error:
            if error.code == "invalid_grant":
                return await self._lost_grant(row)
            logger.warning("Connector %s: refresh refused (%s).", connector.pk, error.code)
            if error.code == "invalid_client":
                await _forget_clients(connector)
                await ConnectorCredential.objects.filter(
                    pk=row.pk, ciphertext=row.ciphertext
                ).adelete()
            return None
        except httpx2.HTTPError:
            logger.warning("Connector %s: token endpoint unreachable.", connector.pk)
            return None
        payload = fresh.to_payload()
        swapped = await ConnectorCredential.objects.filter(
            pk=row.pk, ciphertext=row.ciphertext
        ).aupdate(ciphertext=seal(payload), expires_at=_expiry(payload))
        if swapped:
            return fresh.access_token
        return await self._winner(row)

    async def _lost_grant(self, row: ConnectorCredential) -> str | None:
        """Another run rotated the token first (wait for its write), or the grant is gone."""
        for _ in range(WINNER_POLLS):
            winner = await self._winner(row)
            if winner is not None:
                return winner
            await asyncio.sleep(WINNER_POLL_SECONDS)
        logger.warning("Connector %s: refresh refused, signing out.", row.connector_id)
        await ConnectorCredential.objects.filter(pk=row.pk, ciphertext=row.ciphertext).adelete()
        return None

    async def _winner(self, row: ConnectorCredential) -> str | None:
        current = await ConnectorCredential.objects.filter(pk=row.pk).afirst()
        if current is None or current.ciphertext == row.ciphertext:
            return None
        payload = unseal(current.ciphertext)
        return payload["token"] if payload["kind"] == "bearer" else payload["access_token"]


async def _row(connector: Connector, user: Any) -> ConnectorCredential | None:
    return await ConnectorCredential.objects.filter(
        connector=connector, user_id=_user_id(user)
    ).afirst()


async def _revoke_upstream(connector: Connector, row: ConnectorCredential) -> None:
    payload = unseal(row.ciphertext)
    if payload["kind"] != "oauth":
        return
    client = connector_http_client(type(connector).url_policy())
    try:
        await revoke(client, OAuthCredential.from_payload(payload))
    except Exception:
        logger.warning("Connector %s: upstream revocation failed.", connector.pk, exc_info=True)


async def _forget_clients(connector: Connector) -> None:
    """A sign-out or a refused client registers anew next time: a restarted server forgets it."""
    await ConnectorClient.objects.filter(connector=connector).adelete()


def _user_id(user: Any) -> Any:
    return None if user is None else user.pk


def _bearer(credential: Credential) -> str:
    if not isinstance(credential, str):
        raise TypeError("This store keeps a bearer string or an OAuthCredential.")
    return credential


def _expiry(payload: dict[str, Any]) -> datetime | None:
    expires_at = payload.get("expires_at")
    return None if expires_at is None else datetime.fromtimestamp(expires_at, UTC)
