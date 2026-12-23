from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import AsyncClient, Client

from agent.board_catalog import BOARD_CATALOG
from board.models import Event, Routine
from tests.test_routines import _fire_due, _seed
from tests.test_surfaces import POSTED
from tests.wire import AUTH, run, user_message

BACKEND = Path(__file__).resolve().parents[1]
HOURS = "draw the hours booked per room"


def _surfaces(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in messages if message.get("activityType") == "a2ui-surface"]


def _catalog_id(surface: dict[str, Any]) -> str:
    return surface["content"]["a2ui_operations"][0]["createSurface"]["catalogId"]


def _rows(surface: dict[str, Any]) -> list[dict[str, Any]]:
    return surface["content"]["a2ui_operations"][-1]["updateDataModel"]["value"]["rows"]


def _hours_by_room(username: str) -> dict[str, int]:
    booked: dict[str, int] = {}
    for event in Event.objects.filter(owner__username=username).exclude(day=None):
        room = event.room or "No room"
        booked[room] = booked.get(room, 0) + event.duration_hours
    return booked


@pytest.mark.django_db(transaction=True)
def test_a_routine_s_firing_stores_a_surface_that_can_be_saved_and_refreshed() -> None:
    routine = _seed()
    Routine.objects.filter(pk=routine.pk).update(prompt=HOURS)

    _fire_due()

    routine.refresh_from_db()
    thread = routine.last_thread_id
    client = Client(headers=AUTH)
    (surface,) = _surfaces(client.get(f"/agent/threads/{thread}/").json()["messages"])
    assert _catalog_id(surface) == BOARD_CATALOG["catalogId"]
    assert {row["room"]: row["hours"] for row in _rows(surface)} == _hours_by_room("demo")
    body = {
        "threadId": thread,
        "messageId": surface["id"],
        "title": "From the routine",
        "scope": "personal",
        "timezone": "Europe/London",
        "mode": "live",
    }
    post = partial(client.post, content_type="application/json")
    saved = post("/agent/widgets/", json.dumps(body))
    assert saved.status_code == 201, saved.content
    refreshed = post(f"/agent/widgets/{saved.json()['id']}/refresh/", "{}")
    assert {path["status"] for path in refreshed.json()["paths"]} == {"ok"}


async def _child(asked: str, *, context: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Ask the board for a child session of its own; the child's thread id and its messages."""
    events = await run(user_message(asked), thread="t-parent", context=context)
    (result,) = [event for event in events if event["type"] == "TOOL_CALL_RESULT"]
    receipt = json.loads(result["content"])
    assert receipt["agent_id"] == "board"
    client = AsyncClient()
    for _ in range(200):
        parent = (await client.get("/agent/threads/t-parent/", headers=AUTH)).json()["messages"]
        if any(str(m.get("content")).startswith("My other session reports") for m in parent):
            break
        await asyncio.sleep(0.05)
    else:
        raise AssertionError(f"the child never reported: {parent[-1]}")
    child = await client.get(f"/agent/threads/{receipt['thread_id']}/", headers=AUTH)
    return receipt["thread_id"], child.json()["messages"]


@pytest.fixture
def people(db: Any) -> Any:
    _seed()
    return get_user_model().objects.get(username="demo")


@pytest.mark.django_db(transaction=True)
def test_a_child_session_on_the_board_draws_from_the_same_catalog(people: Any) -> None:
    thread, messages = async_to_sync(partial(_child, context=POSTED))(
        f"in a session of its own, {HOURS}"
    )

    (surface,) = _surfaces(messages)
    assert _catalog_id(surface) == BOARD_CATALOG["catalogId"]
    assert _rows(surface)
    rows = Client(headers=AUTH).get("/agent/threads/").json()["threads"]
    (listed,) = [row for row in rows if row["thread_id"] == thread]
    assert listed["parent"] == {"thread_id": "t-parent", "scope": "board"}


@pytest.mark.django_db(transaction=True)
def test_a_child_of_a_page_that_posts_no_catalog_is_not_offered_the_tool(people: Any) -> None:
    _, messages = async_to_sync(partial(_child, context=[]))(f"in a session of its own, {HOURS}")

    assert _surfaces(messages) == []
    assert "not offered `render_a2ui`" in messages[-1]["content"]


def test_no_mount_warns_at_startup_that_its_headless_runs_cannot_draw() -> None:
    """In a process of its own: each mount says it once, when the project is loaded."""
    started = subprocess.run(
        [sys.executable, "manage.py", "check"], cwd=BACKEND, capture_output=True, text=True
    )

    assert started.returncode == 0, started.stderr
    assert "a2ui_catalog" not in started.stderr
