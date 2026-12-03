from __future__ import annotations

import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx2
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import HttpRequest
from django_spec_agents.connectors import connector_http_client
from mcp.client.auth.oauth2 import PKCEParameters
from mcp.shared.auth import OAuthClientInformationFull

from connectors.fernet import seal, unseal
from connectors.models import Connector, ConnectorClient
from connectors.oauth_client import credential_from, discover, register, token_request
from connectors.oauth_credential import OAuthCredential

SESSION_KEY = "connector_oauth"
PENDING_SECONDS = 600


class McpOAuthFlow:
    """Sign-in over the MCP authorization spec: protected-resource and authorization-server
    discovery, dynamic client registration, PKCE and the resource indicator. The pending
    sign-in lives in the session, single use, bound to the user and the connector."""

    async def begin(self, request: HttpRequest, connector: Connector) -> str | None:
        client = connector_http_client(Connector.url_policy())
        discovery = await discover(client, connector.url)
        redirect_uri = request.build_absolute_uri(_callback_path(request.path))
        info = await _client_for(client, connector, discovery, redirect_uri)
        pkce = PKCEParameters.generate()
        state = secrets.token_urlsafe(32)
        metadata = discovery.metadata
        pending = await request.session.aget(SESSION_KEY, {})
        now = time.time()
        pending = {k: v for k, v in pending.items() if v["at"] > now - PENDING_SECONDS}
        pending[state] = {
            "at": now,
            "connector": str(connector.pk),
            "user": str(request.user.pk),
            "verifier": pkce.code_verifier,
            "redirect_uri": redirect_uri,
            "resource": discovery.resource,
            "scope": discovery.scope,
            "issuer": str(metadata.issuer),
            "iss_supported": bool(metadata.authorization_response_iss_parameter_supported),
            "token_endpoint": str(metadata.token_endpoint),
            "revocation_endpoint": _optional(metadata.revocation_endpoint),
            "client": seal(info.model_dump(mode="json", exclude_none=True)),
        }
        await request.session.aset(SESSION_KEY, pending)
        query = {
            "response_type": "code",
            "client_id": info.client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": pkce.code_challenge,
            "code_challenge_method": "S256",
            "resource": discovery.resource,
        }
        if discovery.scope:
            query["scope"] = discovery.scope
        endpoint = str(metadata.authorization_endpoint)
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(query)}"

    async def complete(self, request: HttpRequest, connector: Connector) -> OAuthCredential:
        if request.method != "GET":
            raise PermissionDenied("This connector signs in with OAuth, not a pasted token.")
        pending = await request.session.aget(SESSION_KEY, {})
        sign_in = pending.pop(request.GET.get("state", ""), None)
        await request.session.aset(SESSION_KEY, pending)
        _check(request, connector, sign_in)
        info = OAuthClientInformationFull.model_validate(unseal(sign_in["client"]))
        client = connector_http_client(Connector.url_policy())
        token = await token_request(
            client,
            sign_in["token_endpoint"],
            {
                "grant_type": "authorization_code",
                "code": request.GET["code"],
                "redirect_uri": sign_in["redirect_uri"],
                "code_verifier": sign_in["verifier"],
                "resource": sign_in["resource"],
            },
            client_id=info.client_id,
            client_secret=info.client_secret,
            auth_method=info.token_endpoint_auth_method,
        )
        blank = OAuthCredential(
            access_token="",
            token_endpoint=sign_in["token_endpoint"],
            client_id=info.client_id,
            client_secret=info.client_secret,
            token_endpoint_auth_method=info.token_endpoint_auth_method,
            revocation_endpoint=sign_in["revocation_endpoint"],
            resource=sign_in["resource"],
            scope=sign_in["scope"],
        )
        return credential_from(token, blank)


def _check(request: HttpRequest, connector: Connector, sign_in: dict[str, Any] | None) -> None:
    """Refuse an unknown or stale state, another user's or connector's, an error or no code."""
    if sign_in is None or sign_in["at"] < time.time() - PENDING_SECONDS:
        raise SuspiciousOperation("Unknown or expired OAuth state.")
    if sign_in["user"] != str(request.user.pk) or sign_in["connector"] != str(connector.pk):
        raise SuspiciousOperation(
            "This sign-in was begun by someone else or for another connector."
        )
    if "error" in request.GET or not request.GET.get("code"):
        raise PermissionDenied(f"Not authorized: {request.GET.get('error', 'no code')}.")
    iss = request.GET.get("iss")
    if (iss is not None or sign_in["iss_supported"]) and iss != sign_in["issuer"]:
        raise SuspiciousOperation("The authorization response names another issuer.")


async def _client_for(
    client: httpx2.AsyncClient, connector: Connector, discovery: Any, redirect_uri: str
) -> OAuthClientInformationFull:
    issuer = str(discovery.metadata.issuer)
    row = await ConnectorClient.objects.filter(
        connector=connector, issuer=issuer, redirect_uri=redirect_uri
    ).afirst()
    if row is not None:
        return OAuthClientInformationFull.model_validate(unseal(row.ciphertext))
    info = await register(client, discovery.metadata, redirect_uri, discovery.scope)
    await ConnectorClient.objects.aupdate_or_create(
        connector=connector,
        issuer=issuer,
        redirect_uri=redirect_uri,
        defaults={"ciphertext": seal(info.model_dump(mode="json", exclude_none=True))},
    )
    return info


def _callback_path(path: str) -> str:
    if not path.endswith("/authorize/"):
        raise SuspiciousOperation("A sign-in begins at a connector's authorize/ route.")
    return path.removesuffix("authorize/") + "callback/"


def _optional(value: object) -> str | None:
    return None if value is None else str(value)
