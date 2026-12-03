from __future__ import annotations

import json
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, RequestFactory
from django_spec_agents.connectors import connector_toolsets
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from board.management.commands.seed_board import MEMBER_TOKEN
from connectors.models import Connector, ConnectorClient, ConnectorCredential
from connectors.oauth_mcp_server import InMemoryOAuthProvider
from connectors.store import FernetCredentialStore
from tests.connectors_server import notes_server
from tests.wire import AUTH

MEMBER = {"authorization": f"Token {MEMBER_TOKEN}"}
EDITOR = "/agent/connectors/"


@pytest.fixture
def seeded(transactional_db: Any, settings: Any) -> None:
    settings.CONNECTOR_FERNET_KEYS = [Fernet.generate_key().decode()]
    call_command("seed_board", verbosity=0)


@pytest.fixture
def notes(seeded: None) -> Iterator[tuple[str, InMemoryOAuthProvider]]:
    with notes_server(access_ttl=30) as served:
        yield served


def _add(origin: str, auth: dict[str, str] = AUTH, **fields: Any) -> dict[str, Any]:
    body = json.dumps({"name": "Notes", "url": f"{origin}/mcp", **fields})
    response = Client(headers=auth).post(EDITOR, body, content_type="application/json")
    assert response.status_code == 201, response.content
    return response.json()


def _browser(username: str) -> Client:
    """A browser with a session and no token: what a sign-in popup is."""
    client = Client()
    client.force_login(get_user_model().objects.get(username=username))
    return client


def sign_in(browser: Client, connector_id: str, subject: str) -> Any:
    """Connect through the popup: authorize, the provider's consent page, then the callback."""
    begin = browser.get(f"{EDITOR}{connector_id}/authorize/")
    assert begin.status_code == 302, begin.content
    with httpx2.Client(follow_redirects=False) as provider:
        consent = provider.get(begin["Location"])
        assert consent.status_code == 302, consent.text
        pending = parse_qs(urlsplit(consent.headers["location"]).query)["pending"][0]
        assert provider.get(consent.headers["location"]).status_code == 200
        allowed = provider.post(
            consent.headers["location"].split("?")[0],
            data={"pending": pending, "subject": subject},
        )
    assert allowed.status_code == 302, allowed.text
    back = urlsplit(allowed.headers["location"])
    return browser.get(f"{back.path}?{back.query}")


def _tools(auth: dict[str, str], connector_id: str) -> list[str]:
    response = Client(headers=auth).post(
        f"{EDITOR}{connector_id}/test/", "{}", content_type="application/json"
    )
    assert response.status_code == 200, response.content
    return sorted(tool["name"] for tool in response.json()["tools"])


def test_a_user_connects_an_oauth_protected_server_end_to_end(notes: Any) -> None:
    origin, provider = notes
    entry = _add(origin)

    callback = sign_in(_browser("demo"), entry["id"], "alice")

    assert callback.status_code == 200, callback.content
    assert b'"ok": true' in callback.content
    assert _tools(AUTH, entry["id"]) == ["add_note", "list_notes", "whoami"]
    row = ConnectorCredential.objects.get(connector_id=entry["id"])
    assert row.user.username == "demo"
    access = next(iter(provider.access))
    assert access not in row.ciphertext and "alice" not in row.ciphertext
    assert ConnectorClient.objects.filter(connector_id=entry["id"]).count() == 1


def test_a_token_expired_between_runs_is_refreshed_by_the_store(
    seeded: None, settings: Any
) -> None:
    settings.CONNECTOR_REFRESH_LEEWAY_SECONDS = 0
    with notes_server(access_ttl=2) as (origin, provider):
        entry = _add(origin)
        sign_in(_browser("demo"), entry["id"], "alice")
        first = ConnectorCredential.objects.get(connector_id=entry["id"]).ciphertext
        time.sleep(3.2)

        tools = _tools(AUTH, entry["id"])

        assert tools == ["add_note", "list_notes", "whoami"]
        assert provider.refreshes == 1
        assert ConnectorCredential.objects.get(connector_id=entry["id"]).ciphertext != first


def test_the_callback_refuses_another_users_state(notes: Any) -> None:
    origin, _ = notes
    entry = _add(origin, sharedCredential=False)
    begin = _browser("demo").get(f"{EDITOR}{entry['id']}/authorize/")
    state = parse_qs(urlsplit(begin["Location"]).query)["state"][0]

    stolen = _browser("member").get(f"{EDITOR}{entry['id']}/callback/?code=x&state={state}")

    assert stolen.status_code == 400
    assert b'"ok": false' in stolen.content
    assert not ConnectorCredential.objects.exists()


def test_a_member_signs_in_to_a_team_connector_as_themself(notes: Any) -> None:
    origin, _ = notes
    entry = _add(origin)

    sign_in(_browser("member"), entry["id"], "bob")

    listed = Client(headers=MEMBER).get(f"{EDITOR}available/").json()["connectors"]
    assert [(c["name"], c["editable"], c["authorized"]) for c in listed] == [("Notes", False, True)]
    row = ConnectorCredential.objects.get(connector_id=entry["id"])
    assert row.user.username == "member"


def test_a_shared_credential_connected_by_an_admin_serves_a_member(notes: Any) -> None:
    origin, _ = notes
    entry = _add(origin, sharedCredential=True)

    refused = _browser("member").get(f"{EDITOR}{entry['id']}/authorize/")
    sign_in(_browser("demo"), entry["id"], "company")

    assert refused.status_code == 403
    listed = Client(headers=MEMBER).get(f"{EDITOR}available/").json()["connectors"]
    assert [(c["sharedCredential"], c["authorized"]) for c in listed] == [(True, True)]
    assert ConnectorCredential.objects.get(connector_id=entry["id"]).user is None


def test_the_session_stands_in_only_on_sign_in_routes(notes: Any) -> None:
    origin, _ = notes
    entry = _add(origin)
    browser = _browser("demo")

    assert browser.get(EDITOR).status_code == 401
    assert browser.delete(f"{EDITOR}{entry['id']}/authorize/").status_code == 401
    assert browser.post(f"{EDITOR}{entry['id']}/test/").status_code == 401
    assert browser.get(f"{EDITOR}{entry['id']}/authorize/").status_code == 302


def test_sign_out_revokes_upstream(notes: Any) -> None:
    origin, provider = notes
    entry = _add(origin)
    sign_in(_browser("demo"), entry["id"], "alice")

    response = Client(headers=AUTH).delete(f"{EDITOR}{entry['id']}/authorize/")

    assert response.status_code == 204
    assert not ConnectorCredential.objects.exists()
    assert provider.refresh == {}


def approve_all(auth: dict[str, str], connector_id: str) -> None:
    """The editor's review: every listed tool approved and on, as the panel's Turn all on."""
    listed = Client(headers=auth).post(
        f"{EDITOR}{connector_id}/test/", "{}", content_type="application/json"
    )
    reviewed = [
        {"name": t["name"], "schemaHash": t["schemaHash"], "allowed": True, "alwaysAllowed": False}
        for t in listed.json()["tools"]
    ]
    body = json.dumps({"name": "Notes", "tools": reviewed})
    put = Client(headers=auth).put(
        f"{EDITOR}{connector_id}/", body, content_type="application/json"
    )
    assert put.status_code == 200, put.content


def offered_in_a_run(username: str) -> list[str]:
    """The tool names one agent run is offered, built as the mount builds a run's connectors."""
    seen: list[str] = []

    def model(messages: Any, info: AgentInfo) -> ModelResponse:
        seen.extend(tool.name for tool in info.function_tools)
        return ModelResponse(parts=[TextPart("done")])

    request = RequestFactory().post("/agent/")
    request.user = get_user_model().objects.get(username=username)
    toolsets = connector_toolsets(
        Connector.connector_policy(), request, FernetCredentialStore(), claimed=()
    )
    Agent(FunctionModel(model), toolsets=toolsets).run_sync(
        "hi", deps=SimpleNamespace(user=request.user)
    )
    return sorted(seen)


def test_a_run_refreshes_a_token_that_expired_since_the_last_run(
    seeded: None, settings: Any
) -> None:
    settings.CONNECTOR_REFRESH_LEEWAY_SECONDS = 0
    with notes_server(access_ttl=2) as (origin, provider):
        entry = _add(origin)
        sign_in(_browser("demo"), entry["id"], "alice")
        approve_all(AUTH, entry["id"])
        first = offered_in_a_run("demo")
        refreshes = provider.refreshes
        time.sleep(3.2)

        second = offered_in_a_run("demo")

    assert first == second == ["notes__add_note", "notes__list_notes", "notes__whoami"]
    assert provider.refreshes == refreshes + 1
