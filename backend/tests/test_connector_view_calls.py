from __future__ import annotations

import json
from typing import Any

import pytest
from django.test import Client

import agent.scripted
from connectors.rooms_mcp_server import VIEW_URI
from tests.connectors_server import free_port, rooms_server
from tests.test_connector_views import (  # noqa: F401
    ROUTE,
    _add_facilities,
    _ask_and_approve,
    _read,
    issuer,
)  # noqa: F401
from tests.test_connectors_oauth import EDITOR, _browser, seeded, sign_in  # noqa: F401
from tests.wire import AUTH


def _listing(connector_id: str) -> dict[str, Any]:
    response = Client(headers=AUTH).post(
        f"{EDITOR}{connector_id}/test/", "{}", content_type="application/json"
    )
    assert response.status_code == 200, response.content
    return dict(response.json())


def _save(connector_id: str, *, book_room: bool) -> dict[str, Any]:
    """Save as the panel does: each run tool on, `book_room` with `appOnly` and its view."""
    listed = _listing(connector_id)
    reviewed = [
        {
            "name": tool["name"],
            "schemaHash": tool["schemaHash"],
            "allowed": True,
            "alwaysAllowed": False,
            "viewUri": tool["viewUri"],
        }
        for tool in listed["tools"]
    ] + [
        {
            "name": tool["name"],
            "schemaHash": tool["schemaHash"],
            "allowed": book_room,
            "alwaysAllowed": False,
            "appOnly": True,
            "viewUri": tool["viewUri"],
        }
        for tool in listed["appTools"]
    ]
    body = json.dumps({"name": "Facilities", "tools": reviewed})
    put = Client(headers=AUTH).put(
        f"{EDITOR}{connector_id}/", body, content_type="application/json"
    )
    assert put.status_code == 200, put.content
    return listed


def _call(connector_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    body = {
        "serverId": f"connector-{connector_id}",
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    response = Client(headers=AUTH).post(ROUTE, json.dumps(body), content_type="application/json")
    assert response.status_code == 200, response.content
    return dict(response.json())


def _booked(answer: dict[str, Any]) -> dict[str, str]:
    rooms = answer["result"]["structuredContent"]["rooms"]
    return {room["name"]: room["booked_by"] for room in rooms if room["booked_by"]}


def test_the_view_books_a_room_once_book_room_is_on_for_it(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        listed = _save(connector, book_room=True)

        booked = _call(connector, "book_room", {"room": "Granite"})
        reread = _call(connector, "show_rooms", {})

    assert [t["name"] for t in listed["tools"]] == ["show_rooms"]
    assert [(t["name"], t["viewUri"]) for t in listed["appTools"]] == [("book_room", VIEW_URI)]
    assert booked["result"].get("isError") is not True
    assert _booked(booked) == {"Granite": "alice"}
    assert _booked(reread) == {"Granite": "alice"}


def test_the_model_is_never_offered_book_room_even_when_it_is_on(
    issuer: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered: list[set[str]] = []
    script = agent.scripted._facilities_script

    def recording(turn: Any, available: set[str], instructions: str = "") -> list[Any]:
        offered.append(set(available))
        return script(turn, available, instructions)

    monkeypatch.setattr(agent.scripted, "_facilities_script", recording)
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _save(connector, book_room=True)
        _ask_and_approve()

    names = set().union(*offered)
    assert any(name.endswith("__show_rooms") for name in names)
    assert not any(name.endswith("book_room") for name in names)


def test_with_book_room_off_the_view_call_is_refused_and_nothing_is_booked(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        listed = _save(connector, book_room=False)

        refused = _call(connector, "book_room", {"room": "Granite"})
        reread = _call(connector, "show_rooms", {})

    assert [t["name"] for t in listed["appTools"]] == ["book_room"]
    assert refused["error"]["code"] == -32602
    assert "'book_room' is not one this connector allows" in refused["error"]["message"]
    assert _booked(reread) == {}


def test_the_view_cannot_book_a_room_facilities_does_not_have(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _save(connector, book_room=True)

        unknown = _call(connector, "book_room", {"room": "Atlantis"})
        reread = _call(connector, "show_rooms", {})

    assert "error" in unknown or unknown["result"].get("isError") is True
    assert _booked(reread) == {}


def test_the_view_document_calls_book_room_with_the_room(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _save(connector, book_room=True)
        (contents,) = _read(connector, VIEW_URI)["result"]["contents"]

    assert 'mcpApp.callTool("book_room", { room: name })' in contents["text"]
    assert "draw(result.structuredContent)" in contents["text"]
