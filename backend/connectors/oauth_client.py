from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

import httpx2
from mcp.client.auth.utils import (
    build_oauth_authorization_server_metadata_discovery_urls,
    build_protected_resource_metadata_discovery_urls,
    create_client_registration_request,
    create_oauth_metadata_request,
    extract_resource_metadata_from_www_auth,
    extract_scope_from_www_auth,
    handle_auth_metadata_response,
    handle_protected_resource_response,
    handle_registration_response,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthMetadata
from mcp.shared.auth import OAuthToken as OAuthTokenResponse
from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url

from connectors.oauth_credential import OAuthCredential

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "gallery-connectors", "version": "0"},
    },
}


class OAuthDiscoveryError(Exception):
    """The server is not an OAuth-protected MCP server this flow can sign in to."""


@dataclass(frozen=True)
class Discovery:
    """What a sign-in needs from the MCP authorization spec: the resource, its authorization
    server's metadata, and the scope the server asked for."""

    resource: str
    metadata: OAuthMetadata
    scope: str | None


async def discover(client: httpx2.AsyncClient, server_url: str) -> Discovery:
    """RFC 9728 resource metadata (else the 2025-03-26 origin fallback), then RFC 8414."""
    probe = await client.post(
        server_url,
        json=_INITIALIZE,
        headers={"Accept": "application/json, text/event-stream"},
    )
    if probe.status_code != 401:
        raise OAuthDiscoveryError(f"The server answered {probe.status_code}, not 401.")
    www_auth = extract_resource_metadata_from_www_auth(probe)
    scope = extract_scope_from_www_auth(probe)
    prm = None
    for url in build_protected_resource_metadata_discovery_urls(www_auth, server_url):
        prm = await handle_protected_resource_response(
            await client.send(create_oauth_metadata_request(url))
        )
        if prm is not None:
            break
    resource, issuer = resource_url_from_server_url(server_url), None
    if prm is not None:
        resource, issuer = str(prm.resource), str(prm.authorization_servers[0])
        if not check_resource_allowed(server_url, resource):
            raise OAuthDiscoveryError("The server's metadata names another resource.")
        if scope is None and prm.scopes_supported:
            scope = " ".join(prm.scopes_supported)
    for url in build_oauth_authorization_server_metadata_discovery_urls(issuer, server_url):
        found, metadata = await handle_auth_metadata_response(
            await client.send(create_oauth_metadata_request(url))
        )
        if found and metadata is not None:
            expected = issuer or _origin(server_url)
            if str(metadata.issuer).rstrip("/") != expected.rstrip("/"):
                raise OAuthDiscoveryError("The authorization server's metadata names another.")
            return Discovery(resource=resource, metadata=metadata, scope=scope)
    raise OAuthDiscoveryError("The authorization server publishes no metadata.")


async def register(
    client: httpx2.AsyncClient, metadata: OAuthMetadata, redirect_uri: str, scope: str | None
) -> OAuthClientInformationFull:
    """Dynamic client registration (RFC 7591) for one redirect URI."""
    if metadata.registration_endpoint is None:
        raise OAuthDiscoveryError("The authorization server offers no client registration.")
    client_metadata = OAuthClientMetadata.model_validate(
        {
            "redirect_uris": [redirect_uri],
            "client_name": "Agent gallery connectors",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": _auth_method(metadata),
            "scope": scope,
        }
    )
    request = create_client_registration_request(metadata, client_metadata, str(metadata.issuer))
    return await handle_registration_response(await client.send(request))


async def token_request(
    client: httpx2.AsyncClient,
    endpoint: str,
    data: dict[str, str],
    *,
    client_id: str,
    client_secret: str | None,
    auth_method: str | None,
) -> OAuthTokenResponse:
    """A token endpoint call; an `OAuthGrantError` carries the server's `error` code."""
    headers = {"Accept": "application/json"}
    data = {**data, "client_id": client_id}
    if auth_method == "client_secret_basic" and client_secret:
        pair = f"{quote(client_id, safe='')}:{quote(client_secret, safe='')}"
        headers["Authorization"] = f"Basic {base64.b64encode(pair.encode()).decode()}"
    elif client_secret:
        data["client_secret"] = client_secret
    response = await client.post(endpoint, data=data, headers=headers)
    if response.status_code != 200:
        code = _error_code(response)
        raise OAuthGrantError(code, response.status_code)
    return OAuthTokenResponse.model_validate_json(await response.aread())


class OAuthGrantError(Exception):
    """A token endpoint refused a grant; `code` is its RFC 6749 `error`, such as invalid_grant."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(f"The token endpoint answered {status}: {code}.")
        self.code = code
        self.status = status


def credential_from(
    token: OAuthTokenResponse, previous: OAuthCredential, *, now: float | None = None
) -> OAuthCredential:
    """`previous` with a new token; a response without a refresh token keeps the old one."""
    issued = time.time() if now is None else now
    return OAuthCredential(
        access_token=token.access_token,
        refresh_token=token.refresh_token or previous.refresh_token,
        expires_at=None if token.expires_in is None else issued + token.expires_in,
        token_endpoint=previous.token_endpoint,
        client_id=previous.client_id,
        client_secret=previous.client_secret,
        token_endpoint_auth_method=previous.token_endpoint_auth_method,
        revocation_endpoint=previous.revocation_endpoint,
        resource=previous.resource,
        scope=token.scope or previous.scope,
    )


async def refresh(client: httpx2.AsyncClient, credential: OAuthCredential) -> OAuthCredential:
    if credential.refresh_token is None:
        raise OAuthGrantError("invalid_grant", 400)
    token = await token_request(
        client,
        credential.token_endpoint,
        {
            "grant_type": "refresh_token",
            "refresh_token": credential.refresh_token,
            "resource": credential.resource,
        },
        client_id=credential.client_id,
        client_secret=credential.client_secret,
        auth_method=credential.token_endpoint_auth_method,
    )
    return credential_from(token, credential)


async def revoke(client: httpx2.AsyncClient, credential: OAuthCredential) -> None:
    """RFC 7009 revocation of the refresh token, else the access token, where it is offered."""
    if credential.revocation_endpoint is None:
        return
    data = {
        "token": credential.refresh_token or credential.access_token,
        "client_id": credential.client_id,
    }
    if credential.client_secret:
        data["client_secret"] = credential.client_secret
    await client.post(credential.revocation_endpoint, data=data)


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def _auth_method(metadata: OAuthMetadata) -> str:
    supported = metadata.token_endpoint_auth_methods_supported or ["client_secret_basic"]
    for method in ("client_secret_post", "client_secret_basic", "none"):
        if method in supported:
            return method
    return supported[0]


def _error_code(response: httpx2.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return "unknown"
    return str(body.get("error", "unknown")) if isinstance(body, dict) else "unknown"
