from __future__ import annotations

import asyncio
from typing import Any

import httpx2
import pytest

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
