from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from rest_framework.authtoken.models import Token

from agent.mcp_server import server
from board.models import Event
from tests.wire import (
    AUTH,
    approve,
    interrupts,
    run,
    text,
    tool_calls,
    transcript,
    user_message,
)

MOUNT = "/mcp-agent/"

# Signed in, with a token, and without `board.add_event`: entitled to read the
# board and refused a booking.
VISITOR = {"authorization": "Token visitor-token-not-a-secret"}


@pytest.mark.django_db(transaction=True)
async def test_a_read_goes_through_the_bridge_as_the_acting_user() -> None:
    """Only the catalog shows the route: both stream a call alike, and here the server titles it."""
    await _seed()

    catalog = await AsyncClient().get(f"{MOUNT}tools/", headers=AUTH)
    assert catalog.status_code == 200, catalog.content[:400]
    labels = {entry["name"]: entry for entry in json.loads(catalog.content)}
    assert labels["list_events"]["summary"] == "Read the board"
    assert labels["list_events"]["description"] == (
        "Every event on the acting user's board, scheduled and in the backlog."
    )
    assert labels["create_event"]["summary"] == "Book an event"

    events = await run(user_message("what is on the board?"), path=MOUNT)

    assert tool_calls(events) == ["list_events"]
    assert _errors(events) == []
    (result,) = _results(events)
    page = json.loads(result["content"])
    assert [row["title"] for row in page["items"]] == ["Standup"], (
        "a read is scoped to the acting user"
    )
    assert page["hasNext"] is False
    assert "You have 1 scheduled and 0 in the backlog." in text(events)


@pytest.mark.django_db(transaction=True)
async def test_a_bridged_write_is_gated_by_what_the_server_lists() -> None:
    """The guard reads the server's `annotations`, so `require_approval` names no tool."""
    await _seed()
    messages = [user_message("add a design sync to the backlog")]

    deferred = await run(*messages, path=MOUNT)

    assert tool_calls(deferred) == ["create_event"]
    assert len(interrupts(deferred)) == 1
    assert not await Event.objects.filter(title="Design sync").aexists()

    resumed = await run(*messages, *transcript(deferred), resume=approve(deferred), path=MOUNT)

    event = await Event.objects.aget(title="Design sync")
    assert event.day is None
    assert text(resumed) == "Added Design sync to the backlog."


@pytest.mark.django_db(transaction=True)
async def test_a_board_refusal_is_a_failed_call_and_the_run_goes_on() -> None:
    """The card is marked failed, and the content gives the model the board's reason."""
    await _seed()
    messages = [user_message("book a design sync on 2026-08-10 at 9:00")]
    deferred = await run(*messages, path=MOUNT)

    settled = await run(*messages, *transcript(deferred), resume=approve(deferred), path=MOUNT)

    assert _errors(settled) == []
    (result,) = _results(settled)
    assert (result.get("metadata") or {}).get("outcome") == "failed"
    assert "already held by 'Standup'" in result["content"]
    assert text(settled).startswith("The board refused that:")
    assert not await Event.objects.filter(title="Design sync").aexists()


@pytest.mark.django_db(transaction=True)
async def test_a_permission_refusal_through_the_bridge_ends_the_run(caplog: Any) -> None:
    """Told of each refusal and carrying on, the model could learn which rows exist."""
    await _seed()
    messages = [user_message("add a design sync to the backlog")]
    deferred = await run(*messages, path=MOUNT, auth=VISITOR)
    assert tool_calls(deferred) == ["create_event"], "the write is listed to the visitor"

    with caplog.at_level(logging.WARNING, logger="django_pydantic_agent.audit"):
        ended = await run(
            *messages, *transcript(deferred), resume=approve(deferred), path=MOUNT, auth=VISITOR
        )

    assert [event["type"] for event in ended if event["type"].startswith("RUN_")] == [
        "RUN_STARTED",
        "RUN_ERROR",
    ]
    assert _errors(ended)[0]["message"] == "The run failed. The failure has been recorded."
    (result,) = _results(ended)
    assert (result.get("metadata") or {}).get("outcome") == "failed"
    assert result["content"] == "Tool execution was interrupted by an error."
    assert text(ended) == "", "the model is not asked to answer the refusal"
    assert any("Insufficient permission" in record.getMessage() for record in caplog.records)
    assert not await Event.objects.filter(title="Design sync").aexists()


@pytest.mark.django_db(transaction=True)
async def test_a_blank_title_is_refused_as_the_other_routes_refuse_it() -> None:
    """Called on the server directly, because the scripted model never sends a blank title."""
    await _seed()
    demo = await get_user_model().objects.aget(username="demo")

    answer = await server.acall_tool("create_event", {"title": "  "}, user=demo)

    assert answer["isError"] is True, answer
    assert "may not be blank" in json.dumps(answer)
    assert not await Event.objects.filter(title__regex=r"^\s*$").aexists()


def _results(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if event.get("type") == "TOOL_CALL_RESULT"]


def _errors(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if event.get("type") == "RUN_ERROR"]


async def _seed() -> None:
    users = get_user_model().objects
    demo = await users.acreate(username="demo", is_superuser=True)
    await Token.objects.acreate(user=demo, key="demo-token-not-a-secret")
    await Event.objects.acreate(owner=demo, title="Standup", day="2026-08-10", start_hour=9)
    visitor = await users.acreate(username="visitor")
    await Token.objects.acreate(user=visitor, key="visitor-token-not-a-secret")
    await Event.objects.acreate(owner=visitor, title="Visitor's call", day="2026-08-11", start_hour=9)
