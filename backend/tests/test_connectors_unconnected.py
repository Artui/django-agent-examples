from __future__ import annotations

import json
from typing import Any

from asgiref.sync import async_to_sync
from django.test import Client

from tests.connectors_server import free_port, rooms_server
from tests.test_connector_views import ASK, _add_facilities, _approve_with_views, issuer  # noqa: F401
from tests.test_connectors_oauth import MEMBER, _browser, seeded, sign_in  # noqa: F401
from tests.wire import approve, calls, interrupts, run, text, transcript, user_message

NEED_CONNECT = "ag_ui.connectors_need_connect"
THREAD = "thread-unconnected"


def _rows(events: list[dict[str, Any]]) -> list[Any]:
    return [
        event["value"]
        for event in events
        if event.get("type") == "CUSTOM" and event.get("name") == NEED_CONNECT
    ]


def _team_facilities(notes_origin: str, origin: str) -> str:
    connector = _add_facilities(origin)
    sign_in(_browser("demo"), connector, "alice")
    _approve_with_views(connector)
    return connector


def test_an_unconnected_member_is_shown_connect_and_facilities_is_never_asked(
    issuer: Any,
) -> None:
    notes_origin, _ = issuer
    methods: list[str] = []
    with rooms_server(notes_origin, free_port(), methods=methods) as origin:
        connector = _team_facilities(notes_origin, origin)
        before = len(methods)
        events = async_to_sync(run)(user_message(ASK), auth=MEMBER, thread=THREAD)
        during = methods[before:]

    assert _rows(events) == [
        {
            "connectors": [
                {
                    "id": connector,
                    "name": "Facilities",
                    "host": "127.0.0.1",
                    "editable": False,
                    "sharedCredential": False,
                }
            ]
        }
    ]
    assert during == []
    assert interrupts(events) == []
    assert "Facilities is not connected" in text(events)


def test_after_connect_the_member_is_offered_the_facilities_tool(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _team_facilities(notes_origin, origin)
        asked = user_message(ASK)
        async_to_sync(run)(asked, auth=MEMBER, thread=THREAD)
        sign_in(_browser("member"), connector, "bob")
        deferred = async_to_sync(run)(asked, auth=MEMBER, thread=THREAD)
        answered = async_to_sync(run)(
            asked, *transcript(deferred), resume=approve(deferred), auth=MEMBER, thread=THREAD
        )

    assert _rows(deferred) == []
    assert len(interrupts(deferred)) == 1
    assert [call.name.endswith("__show_rooms") for call in calls(deferred)] == [True]
    assert text(answered).startswith("Facilities lists ")


def test_a_reopened_thread_keeps_no_connect_row(issuer: Any) -> None:
    notes_origin, _ = issuer
    with rooms_server(notes_origin, free_port()) as origin:
        _team_facilities(notes_origin, origin)
        events = async_to_sync(run)(user_message(ASK), auth=MEMBER, thread=THREAD)
    stored = Client(headers=MEMBER).get(f"/agent/threads/{THREAD}/")

    assert _rows(events) != []
    assert stored.status_code == 200, stored.content
    assert NEED_CONNECT not in json.dumps(stored.json())
