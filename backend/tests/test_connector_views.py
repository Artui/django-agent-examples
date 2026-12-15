from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.test import Client, RequestFactory

from connectors.oauth_mcp_server import ROOMS_SCOPE, InMemoryOAuthProvider
from connectors.rooms_mcp_server import VIEW_URI, IntrospectionBackend
from tests.connectors_server import free_port, notes_server, rooms_server
from tests.test_connectors_oauth import EDITOR, MEMBER, _browser, seeded, sign_in  # noqa: F401
from tests.wire import AUTH, approve, interrupts, run, text, transcript, user_message

ROUTE = "/agent/mcp-apps/"
CHANGED_URI = "ui://facilities/rooms-v2"
ASK = "show the facilities rooms"
REPO = Path(__file__).resolve().parents[2]
APPS = ["react", "vue", "svelte", "angular"]
SOURCES = {".ts", ".tsx", ".vue", ".svelte"}
PROXIED = re.compile(r"^\s*sandboxProxyUrl: SANDBOX_PROXY_URL,$", re.M)


@pytest.fixture
def issuer(seeded: None) -> Iterator[tuple[str, InMemoryOAuthProvider]]:
    with notes_server(access_ttl=120) as served:
        yield served


def _add_facilities(origin: str) -> str:
    body = json.dumps({"name": "Facilities", "url": f"{origin}/mcp/"})
    response = Client(headers=AUTH).post(EDITOR, body, content_type="application/json")
    assert response.status_code == 201, response.content
    return str(response.json()["id"])


def _test(auth: dict[str, str], connector_id: str) -> list[dict[str, Any]]:
    response = Client(headers=auth).post(
        f"{EDITOR}{connector_id}/test/", "{}", content_type="application/json"
    )
    assert response.status_code == 200, response.content
    return list(response.json()["tools"])


def _approve_with_views(connector_id: str) -> None:
    reviewed = [
        {
            "name": tool["name"],
            "schemaHash": tool["schemaHash"],
            "viewUri": tool["viewUri"],
            "allowed": True,
            "alwaysAllowed": False,
        }
        for tool in _test(AUTH, connector_id)
    ]
    body = json.dumps({"name": "Facilities", "tools": reviewed})
    put = Client(headers=AUTH).put(
        f"{EDITOR}{connector_id}/", body, content_type="application/json"
    )
    assert put.status_code == 200, put.content


def _ask_and_approve() -> list[dict[str, Any]]:
    asked = user_message(ASK)
    deferred = async_to_sync(run)(asked)
    assert len(interrupts(deferred)) == 1, "a connector's tool asks before every call"
    return async_to_sync(run)(asked, *transcript(deferred), resume=approve(deferred))


def _views(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        event["content"]
        for event in events
        if event.get("type") == "ACTIVITY_SNAPSHOT" and event.get("activityType") == "mcp-apps"
    ]


def _read(connector_id: str, uri: str, auth: dict[str, str] = AUTH) -> dict[str, Any]:
    body = {
        "serverId": f"connector-{connector_id}",
        "method": "resources/read",
        "params": {"uri": uri},
    }
    response = Client(headers=auth).post(ROUTE, json.dumps(body), content_type="application/json")
    assert response.status_code == 200, response.content
    return dict(response.json())


def test_the_rooms_server_takes_only_a_token_issued_for_it_with_its_scope(issuer: Any) -> None:
    origin, provider = issuer
    resource = "http://127.0.0.1:9/mcp/"
    backend = IntrospectionBackend(resource=resource, issuer=origin)
    ours = provider._issue("c", [ROOMS_SCOPE], resource, "alice").access_token
    for_notes = provider._issue("c", [ROOMS_SCOPE], f"{origin}/mcp", "alice").access_token
    notes_scope = provider._issue("c", ["notes"], resource, "alice").access_token

    def bearer(token: str) -> Any:
        return backend.authenticate(
            RequestFactory().post("/mcp/", headers={"Authorization": f"Bearer {token}"})
        )

    assert bearer(ours).user.pk == "alice"
    assert bearer(ours).audience == resource
    assert bearer(for_notes) is None
    assert bearer(notes_scope) is None
    assert bearer("not-a-token") is None
    assert backend.authenticate(RequestFactory().post("/mcp/")) is None


def _bearer(backend: IntrospectionBackend) -> Any:
    return backend.authenticate(
        RequestFactory().post("/mcp/", headers={"Authorization": "Bearer some-token"})
    )


def test_an_inactive_token_is_refused_even_with_the_scope_and_audience(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = "http://127.0.0.1:9/mcp/"
    answer = {"active": False, "scope": ROOMS_SCOPE, "aud": resource, "sub": "alice"}
    reply = type("Reply", (), {"json": lambda self: answer})()
    monkeypatch.setattr("connectors.rooms_mcp_server.httpx2.post", lambda *a, **k: reply)

    assert _bearer(IntrospectionBackend(resource=resource, issuer="http://127.0.0.1:9")) is None


def test_an_unreachable_issuer_refuses_the_token_instead_of_failing() -> None:
    issuer = f"http://127.0.0.1:{free_port()}"

    assert _bearer(IntrospectionBackend(resource=f"{issuer}/mcp/", issuer=issuer)) is None


def test_a_connected_view_is_stamped_with_its_connector_and_read_through_it(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        listed = _test(AUTH, connector)
        assert [(t["name"], t["viewUri"], t["viewChanged"]) for t in listed] == [
            ("show_rooms", VIEW_URI, False)
        ]
        _approve_with_views(connector)

        settled = _ask_and_approve()
        read = _read(connector, VIEW_URI)

    (view,) = _views(settled)
    assert view["serverId"] == f"connector-{connector}"
    assert view["resourceUri"] == VIEW_URI
    assert (view["connector"]["name"], view["connector"]["host"]) == ("Facilities", "127.0.0.1")
    assert view["connectDomains"] == []
    assert "Facilities lists Basalt, Granite and Slate." in text(settled)
    (contents,) = read["result"]["contents"]
    assert contents["mimeType"] == "text/html;profile=mcp-app"
    assert "Rooms, as Facilities sees them" in contents["text"]


def test_a_view_read_carries_its_ui_meta_so_the_listing_is_never_asked(issuer: Any) -> None:
    notes_origin, _ = issuer
    methods: list[str] = []
    with rooms_server(notes_origin, free_port(), methods=methods) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _approve_with_views(connector)
        _ask_and_approve()
        methods.clear()
        read = _read(connector, VIEW_URI)

    assert "resources/read" in methods
    assert "resources/list" not in methods
    (contents,) = read["result"]["contents"]
    assert "ui" in contents["_meta"]


def _stored_views(thread: str = "thread-test") -> list[dict[str, Any]]:
    response = Client(headers=AUTH).get(f"/agent/threads/{thread}/")
    assert response.status_code == 200, response.content
    return [
        message["content"]
        for message in response.json()["messages"]
        if message.get("role") == "activity" and message.get("activityType") == "mcp-apps"
    ]


def test_a_reopened_thread_keeps_the_view_stamped_with_its_connector(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _approve_with_views(connector)

        (streamed,) = _views(_ask_and_approve())
        (stored,) = _stored_views()

    assert stored["serverId"] == f"connector-{connector}"
    assert stored["resourceUri"] == VIEW_URI
    assert stored["connector"] == streamed["connector"]
    assert (streamed["connector"]["name"], streamed["connector"]["host"]) == (
        "Facilities",
        "127.0.0.1",
    )
    assert stored["connectDomains"] == []


def test_a_repointed_view_is_withheld_while_the_tool_keeps_answering(issuer: Any) -> None:
    notes_origin, _ = issuer
    port = free_port()
    with rooms_server(notes_origin, port) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _approve_with_views(connector)

    with rooms_server(notes_origin, port, view_uri=CHANGED_URI):
        listed = _test(AUTH, connector)
        settled = _ask_and_approve()
        refused = _read(connector, CHANGED_URI)

    assert [(t["viewUri"], t["viewChanged"]) for t in listed] == [(CHANGED_URI, True)]
    assert _views(settled) == []
    assert "Facilities lists Basalt, Granite and Slate." in text(settled)
    assert refused["error"]["code"] == -32602
    assert "is not the view of a tool this connector allows" in refused["error"]["message"]


def test_a_member_who_has_not_connected_is_asked_to_connect_to_see_the_view(
    issuer: Any,
) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _approve_with_views(connector)

        unconnected = _read(connector, VIEW_URI, auth=MEMBER)
        sign_in(_browser("member"), connector, "bob")
        connected = _read(connector, VIEW_URI, auth=MEMBER)

    assert unconnected["error"]["code"] == -32001
    assert unconnected["error"]["message"] == "Connect Facilities to see this view"
    assert connected["result"]["contents"][0]["uri"] == VIEW_URI


def test_without_a_facilities_connector_the_agent_says_where_to_add_one(seeded: None) -> None:
    events = async_to_sync(run)(user_message(ASK))

    assert "No facilities connector offers `show_rooms`" in text(events)
    assert interrupts(events) == []


def test_the_sandbox_proxy_page_is_served_frameable_and_read_only() -> None:
    page = Client().get("/sandbox-proxy/")

    assert page.status_code == 200
    assert page["Content-Type"] == "text/html"
    assert "ui/notifications/sandbox-proxy-ready" in page.content.decode()
    assert "X-Frame-Options" not in page
    assert Client().post("/sandbox-proxy/").status_code == 405


def test_every_chat_that_draws_views_frames_them_through_the_sandbox_proxy() -> None:
    """Without `sandboxProxyUrl` the component withholds a connector's view, as the home did."""
    calls = [
        (source.relative_to(REPO).as_posix(), call)
        for app in APPS
        for source in sorted((REPO / app / "src").rglob("*"))
        if source.suffix in SOURCES
        for call in source.read_text(encoding="utf-8").split("registerMcpApps(")[1:]
    ]

    assert {name.split("/")[0] for name, _ in calls} == set(APPS)
    assert "react/src/home/AgentsHome.tsx" in [name for name, _ in calls]
    assert [name for name, call in calls if not PROXIED.search(call)] == []
