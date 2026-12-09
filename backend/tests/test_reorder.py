from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from rest_framework.authtoken.models import Token

from board.models import Event
from tests.wire import answered, calls, interrupts, run, text, tool_calls, user_message

REPO = Path(__file__).resolve().parents[2]
PREDICATES = [
    "react/src/assistant/Assistant.tsx",
    "vue/src/assistant/Assistant.vue",
    "svelte/src/assistant/Assistant.svelte",
    "angular/src/app/assistant/assistant.component.ts",
]
SLOT_ONLY = 'name === "drag_and_drop" && String(args["to"] ?? "").startsWith("slot-")'
PAGE_TOOLS: list[dict[str, Any]] = [
    {"name": "read_page", "description": "Read the page.", "parameters": {"type": "object"}},
    {
        "name": "drag_and_drop",
        "description": "Drag one element onto another.",
        "parameters": {
            "type": "object",
            "properties": {"from": {"type": "string"}, "to": {"type": "string"}},
            "required": ["from", "to"],
        },
    },
]
ASK = user_message("put review the migration plan first in the backlog")


@pytest.mark.django_db(transaction=True)
async def test_a_server_reorder_runs_without_asking() -> None:
    """With no page, `reorder_event` runs in the same run and no card is raised."""
    notes, plan = await _seed()

    events = await run(ASK)

    assert tool_calls(events) == ["list_events", "reorder_event"]
    assert interrupts(events) == []
    await notes.arefresh_from_db()
    await plan.arefresh_from_db()
    assert plan.position < notes.position
    assert "reordered the backlog" in text(events).lower()


@pytest.mark.django_db(transaction=True)
async def test_a_page_reorder_drags_onto_a_card_no_frontend_confirms() -> None:
    """The page path drags onto an `event-` target, which every frontend lets through."""
    notes, plan = await _seed()
    page = {
        "view": "week",
        "slots": [{"id": "slot-2026-08-13-15", "label": "Thu 15:00"}],
        "events": [],
        "backlog": [
            {"id": f"event-{notes.pk}", "label": notes.title, "position": 0},
            {"id": f"event-{plan.pk}", "label": plan.title, "position": 1},
        ],
    }

    first = await run(ASK, tools=PAGE_TOOLS)
    second = await run(*answered([ASK], first, page), tools=PAGE_TOOLS)

    [drag] = calls(second)
    assert (drag.name, drag.arguments) == (
        "drag_and_drop",
        {"from": f"event-{plan.pk}", "to": f"event-{notes.pk}"},
    )
    assert interrupts(first) == interrupts(second) == []
    for source in PREDICATES:
        found = re.search(r"confirmPredicate = \(name, args\) =>\s*(.+?);", _read(source), re.S)
        assert found and found.group(1).strip() == SLOT_ONLY, source
    assert not drag.arguments["to"].startswith("slot-")


def _read(source: str) -> str:
    return (REPO / source).read_text()


async def _seed() -> tuple[Event, Event]:
    user = await get_user_model().objects.acreate(username="demo")
    await Token.objects.acreate(user=user, key="demo-token-not-a-secret")
    notes = await Event.objects.acreate(owner=user, title="Write the release notes", position=0)
    plan = await Event.objects.acreate(owner=user, title="Review the migration plan", position=1)
    return notes, plan
