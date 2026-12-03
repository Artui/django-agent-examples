from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.core.management import call_command
from django.test import RequestFactory

from board.models import Organisation
from connectors import oauth_flow
from connectors.models import Connector
from connectors.oauth_client import OAuthDiscoveryError, discover

SERVER = "https://notes.example/mcp"


def _metadata(issuer: str) -> dict[str, Any]:
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "registration_endpoint": f"{issuer}/register",
        "response_types_supported": ["code"],
        "code_challenge_methods_supported": ["S256"],
    }


def _discover(routes: dict[str, dict[str, Any]]) -> Any:
    def handle(request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        if request.method == "POST" and url == SERVER:
            return httpx2.Response(401, headers={"WWW-Authenticate": 'Bearer realm="OAuth"'})
        if url in routes:
            return httpx2.Response(200, json=routes[url])
        return httpx2.Response(404)

    async def run() -> Any:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
            return await discover(client, SERVER)

    return asyncio.run(run())


def test_metadata_naming_another_resource_is_refused() -> None:
    prm = {
        "resource": "https://victim.example/mcp",
        "authorization_servers": ["https://victim.example"],
    }
    routes = {
        "https://notes.example/.well-known/oauth-protected-resource/mcp": prm,
        "https://victim.example/.well-known/oauth-authorization-server": _metadata(
            "https://victim.example"
        ),
    }

    with pytest.raises(OAuthDiscoveryError):
        _discover(routes)


def test_a_parent_resource_on_the_same_origin_is_accepted() -> None:
    prm = {"resource": "https://notes.example/", "authorization_servers": ["https://notes.example"]}
    routes = {
        "https://notes.example/.well-known/oauth-protected-resource/mcp": prm,
        "https://notes.example/.well-known/oauth-authorization-server": _metadata(
            "https://notes.example"
        ),
    }

    assert _discover(routes).resource == "https://notes.example/"


def test_a_server_without_resource_metadata_falls_back_to_its_origin() -> None:
    routes = {
        "https://notes.example/.well-known/oauth-authorization-server": _metadata(
            "https://notes.example"
        ),
    }

    found = _discover(routes)

    assert found.resource == SERVER
    assert str(found.metadata.registration_endpoint) == "https://notes.example/register"


def test_metadata_naming_another_issuer_is_refused() -> None:
    prm = {"resource": SERVER, "authorization_servers": ["https://notes.example"]}
    routes = {
        "https://notes.example/.well-known/oauth-protected-resource/mcp": prm,
        "https://notes.example/.well-known/oauth-authorization-server": _metadata(
            "https://evil.example"
        ),
    }

    with pytest.raises(OAuthDiscoveryError):
        _discover(routes)


def _begin(monkeypatch: Any, metadata: dict[str, Any], session: SessionStore) -> str:
    call_command("seed_board", verbosity=0)
    routes = {
        "https://notes.example/.well-known/oauth-protected-resource/mcp": {
            "resource": SERVER,
            "authorization_servers": ["https://notes.example"],
        },
        "https://notes.example/.well-known/oauth-authorization-server": metadata,
    }

    def handle(request: httpx2.Request) -> httpx2.Response:
        if str(request.url) == "https://notes.example/register":
            return httpx2.Response(201, json={"client_id": "c1", "redirect_uris": ["http://x/"]})
        if request.method == "POST":
            return httpx2.Response(401)
        url = str(request.url)
        return httpx2.Response(200, json=routes[url]) if url in routes else httpx2.Response(404)

    monkeypatch.setattr(
        oauth_flow,
        "connector_http_client",
        lambda policy: httpx2.AsyncClient(transport=httpx2.MockTransport(handle)),
    )
    (connector,) = Connector.objects.bulk_create(
        [Connector(organisation=Organisation.objects.get(), name="Notes", url=SERVER)]
    )
    request = RequestFactory().get(f"/agent/connectors/{connector.pk}/authorize/")
    request.user = get_user_model().objects.get(username="demo")
    request.session = session
    return asyncio.run(oauth_flow.McpOAuthFlow().begin(request, connector))


@pytest.mark.django_db(transaction=True)
def test_an_authorize_endpoint_with_a_query_keeps_it(monkeypatch: Any, settings: Any) -> None:
    settings.CONNECTOR_FERNET_KEYS = [Fernet.generate_key().decode()]
    metadata = {
        **_metadata("https://notes.example"),
        "authorization_endpoint": "https://notes.example/authorize?tenant=t1",
    }

    url = _begin(monkeypatch, metadata, SessionStore())

    query = parse_qs(urlsplit(url).query)
    assert url.startswith("https://notes.example/authorize?tenant=t1&")
    assert query["tenant"] == ["t1"] and query["client_id"] == ["c1"]


@pytest.mark.django_db(transaction=True)
def test_a_new_sign_in_drops_the_stale_pending_ones(monkeypatch: Any, settings: Any) -> None:
    settings.CONNECTOR_FERNET_KEYS = [Fernet.generate_key().decode()]
    session = SessionStore()
    now = time.time()
    session[oauth_flow.SESSION_KEY] = {
        "stale": {"at": now - oauth_flow.PENDING_SECONDS - 1},
        "recent": {"at": now - oauth_flow.PENDING_SECONDS + 60},
    }

    url = _begin(monkeypatch, _metadata("https://notes.example"), session)

    state = parse_qs(urlsplit(url).query)["state"][0]
    assert set(session[oauth_flow.SESSION_KEY]) == {"recent", state}
