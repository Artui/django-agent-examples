from __future__ import annotations

import json

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from rest_framework.authtoken.models import Token

from board.models import Event
from tests.wire import (
    AUTH,
    approve,
    calls,
    deny,
    interrupts,
    run,
    text,
    tool_calls,
    transcript,
    user_message,
)


@pytest.mark.django_db(transaction=True)
async def test_a_gated_write_defers_instead_of_running() -> None:
    """On the week, because the reviewer clears a booking that only joins the backlog."""
    await _seed()

    events = await run(user_message("book a design sync on 2026-08-14 at 14:00"))

    assert tool_calls(events) == ["create_event"], "the model still calls the tool"
    pending = interrupts(events)
    assert len(pending) == 1
    assert pending[0]["toolCallId"] == calls(events)[0].id
    assert not await Event.objects.filter(title="Design sync").aexists(), (
        "a deferred call must not have written anything"
    )


@pytest.mark.django_db(transaction=True)
async def test_approving_the_interrupt_runs_the_tool_and_the_agent_reports_it() -> None:
    """The resumed run executes the write and hands the result back to the model."""
    await _seed()
    messages = [user_message("book a design sync on 2026-08-14 at 14:00")]
    deferred = await run(*messages)

    resumed = await run(*messages, *transcript(deferred), resume=approve(deferred))

    event = await Event.objects.aget(title="Design sync")
    assert (str(event.day), event.start_hour) == ("2026-08-14", 14)
    assert "booked design sync" in text(resumed).lower()
    assert interrupts(resumed) == [], "the resumed run finishes normally"


@pytest.mark.django_db(transaction=True)
async def test_denying_the_interrupt_writes_nothing_and_the_agent_says_so() -> None:
    """A denial arrives as a tool return, so the model reads it like any result."""
    await _seed()
    messages = [user_message("book a design sync on 2026-08-14 at 14:00")]
    deferred = await run(*messages)

    settled = await run(*messages, *transcript(deferred), resume=deny(deferred))

    assert not await Event.objects.filter(title="Design sync").aexists()
    assert "nothing was booked" in text(settled).lower()


@pytest.mark.django_db(transaction=True)
async def test_a_scheduled_booking_carries_the_day_and_hour_through_the_gate() -> None:
    """The arguments the user approved are the arguments that run."""
    await _seed()
    messages = [user_message("book a design sync on 2026-08-14 at 14:00")]
    deferred = await run(*messages)

    assert calls(deferred)[0].arguments == {
        "title": "Design sync",
        "day": "2026-08-14",
        "start_hour": 14,
    }

    await run(*messages, *transcript(deferred), resume=approve(deferred))

    event = await Event.objects.aget(title="Design sync")
    assert (str(event.day), event.start_hour) == ("2026-08-14", 14)


@pytest.mark.django_db(transaction=True)
async def test_a_read_is_not_gated() -> None:
    """The policy names the writes, so a read still answers in one round."""
    await _seed()

    events = await run(user_message("what is on the board?"))

    assert tool_calls(events) == ["list_events"]
    assert interrupts(events) == []
    assert "scheduled" in text(events)


@pytest.mark.django_db(transaction=True)
async def test_a_weekday_booking_lands_on_that_weekday() -> None:
    """No page in the path, so this is the one turn where the script picks a date."""
    await _seed()
    messages = [user_message("book a design sync on Friday at 14:00")]
    deferred = await run(*messages)

    await run(*messages, *transcript(deferred), resume=approve(deferred))

    event = await Event.objects.aget(title="Design sync")
    assert event.day is not None
    assert event.day.weekday() == 4, "Friday"


@pytest.mark.django_db(transaction=True)
async def test_the_reviewer_clears_a_backlog_booking_without_asking() -> None:
    """The call runs in the same run, and its result is marked as the reviewer's answer."""
    await _seed()

    events = await run(user_message("add a design sync to the backlog"))

    assert tool_calls(events) == ["create_event"]
    assert interrupts(events) == [], "no card: the reviewer answered it"
    event = await Event.objects.aget(title="Design sync")
    assert event.day is None, "no day and hour means the backlog, which is the service's rule"
    assert "backlog" in text(events).lower()
    [result] = [event for event in events if event["type"] == "TOOL_CALL_RESULT"]
    assert result["metadata"]["answered_by"].startswith("reviewer:"), (
        "marked as the reviewer's answer, not the person's"
    )


@pytest.mark.django_db(transaction=True)
async def test_the_reviewer_leaves_a_booking_on_the_week_to_the_person() -> None:
    """Its `yes` is not a refusal: the card is up and nothing has run."""
    await _seed()

    events = await run(user_message("book a design sync on Friday at 14:00"))

    assert len(interrupts(events)) == 1
    assert [event for event in events if event["type"] == "TOOL_CALL_RESULT"] == []
    assert not await Event.objects.filter(title="Design sync").aexists()


async def _seed() -> None:
    user = await get_user_model().objects.acreate(username="demo")
    await Token.objects.acreate(user=user, key="demo-token-not-a-secret")
    await Event.objects.acreate(owner=user, title="Standup", day="2026-08-10", start_hour=9)


@pytest.mark.django_db(transaction=True)
async def test_a_booking_the_board_refuses_is_not_reported_as_added() -> None:
    """The fields of an added event are all absent here, and each of them has a fallback."""
    await _seed()
    taken = user_message("book a design sync on 2026-08-10 at 9:00")

    first = await run(taken)
    await run(*[taken], *transcript(first), resume=approve(first))

    second = await run(taken)
    settled = await run(*[taken], *transcript(second), resume=approve(second))

    answer = text(settled).lower()
    assert "refused" in answer, f"a refused booking must say so, got: {text(settled)!r}"
    assert "added" not in answer, f"a refused booking must not claim it landed: {text(settled)!r}"
    assert "booked" not in answer, f"a refused booking must not claim it landed: {text(settled)!r}"


@pytest.mark.django_db(transaction=True)
async def test_a_board_refusal_reaches_the_browser_marked_failed() -> None:
    await _seed()
    taken = user_message("book a design sync on 2026-08-10 at 9:00")

    first = await run(taken)
    await run(*[taken], *transcript(first), resume=approve(first))

    second = await run(taken)
    settled = await run(*[taken], *transcript(second), resume=approve(second))

    results = [event for event in settled if event.get("type") == "TOOL_CALL_RESULT"]
    assert results, "the refused booking produced no tool result at all"
    # Not the top-level field: the component's AG-UI client deletes it before the card reads it.
    outcome = (results[-1].get("metadata") or {}).get("outcome")
    assert outcome == "failed", (
        f"a board refusal must reach the browser marked failed, got: {results[-1]!r}"
    )
    assert "already held by" in str(results[-1].get("content"))


@pytest.mark.django_db(transaction=True)
async def test_a_board_refusal_is_stored_marked_failed() -> None:
    """A reload draws the card from the stored copy, which can be wrong when the stream is right."""
    await _seed()
    taken = user_message("book a design sync on 2026-08-10 at 9:00")

    first = await run(taken)
    await run(*[taken], *transcript(first), resume=approve(first))
    second = await run(taken)
    await run(*[taken], *transcript(second), resume=approve(second))

    response = await AsyncClient().get("/agent/threads/thread-test/", headers=AUTH)
    assert response.status_code == 200, response.content[:400]
    stored = [
        message
        for message in json.loads(response.content)["messages"]
        if message.get("role") == "tool" and "already held by" in str(message.get("content"))
    ]
    assert len(stored) == 1, f"expected the one refused call stored, got: {stored!r}"
    outcome = (stored[0].get("metadata") or {}).get("outcome")
    assert outcome == "failed", (
        f"a stored board refusal must replay marked failed, got: {stored[0]!r}"
    )
