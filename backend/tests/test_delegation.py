from __future__ import annotations

import asyncio
import datetime
import json
import uuid
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.test import AsyncClient
from django.urls import path
from django_ag_ui import AGUIServer
from django_spec_agents.spec_tools import SpecToolset
from rest_framework.authtoken.models import Token

from agent.auth import token_user
from agent.delegation import planner_subagents
from agent.model import build_demo_model
from agent.scripted import WEEKDAYS, Turn, _planner_respond, _respond, _this_week
from agent.server import INSTRUCTIONS
from agent.tools import registry as tool_registry
from board.models import Event
from board.specs import descriptions as spec_descriptions
from board.specs import registry as spec_registry
from tests.wire import AUTH, calls, run, text, tool_calls, user_message

SUBAGENT = "ag_ui.subagent"

# A board mount whose delegation is the one `delegation()` wraps, left bare,
# with only the options the hand-off reads. Mounted only by the test that names
# this module as the URLconf.
unwrapped = AGUIServer(
    tool_registry,
    model=build_demo_model(),
    instructions=INSTRUCTIONS,
    service_specs=SpecToolset(spec_registry, descriptions=spec_descriptions),
    capabilities=[planner_subagents()],
    get_user=token_user,
)
urlpatterns = [path("unwrapped/", unwrapped.urls)]


@pytest.fixture(autouse=True)
def _no_planner_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pause is for a person's click, and no test here is one."""
    monkeypatch.setattr("agent.scripted.PLANNER_PACE", 0)


def _friday() -> str:
    return _this_week("friday", datetime.date.today())


async def _owner(**flags: Any) -> Any:
    user = await get_user_model().objects.acreate(username="demo", **flags)
    await Token.objects.acreate(user=user, key="demo-token-not-a-secret")
    # Two of Friday's hours held, so the planner's answer has to read the board.
    await Event.objects.acreate(owner=user, title="Retro", day=_friday(), start_hour=16)
    await Event.objects.acreate(owner=user, title="Demo", day=_friday(), start_hour=9)
    return user


def _delegation(events: list[dict[str, Any]]) -> dict[str, Any]:
    """The one delegation in a run, its steps being those that carry a tool."""
    delegated = [call for call in calls(events) if call.name == "delegate_task"]
    assert len(delegated) == 1, [event["type"] for event in events]
    call = delegated[0]
    started = [event for event in events if event["type"] == "SUBAGENT_STARTED"]
    finished = [event for event in events if event["type"] == "SUBAGENT_FINISHED"]
    failed = [event for event in events if event["type"] == "SUBAGENT_ERROR"]
    steps = [
        event
        for event in events
        if event["type"] == "CUSTOM"
        and event.get("name") == SUBAGENT
        and event["value"].get("tool") is not None
    ]
    order = ["STEP" if event in steps else event["type"] for event in events]
    return {
        "call": call,
        "started": started,
        "finished": finished,
        "failed": failed,
        "steps": steps,
        "order": order,
    }


def _phases(events: list[dict[str, Any]]) -> list[str]:
    return [event["value"]["phase"] for event in events if event.get("name") == SUBAGENT]


def _assert_delegated_to_the_planner(events: list[dict[str, Any]]) -> None:
    """Opened once, on the card drawn for the call, with its steps inside, closed before the run."""
    seen = _delegation(events)
    call = seen["call"]
    assert call.arguments["agent_name"] == "planner"

    assert len(seen["started"]) == 1
    started = seen["started"][0]
    assert started["parentToolCallId"] == call.id
    assert started["name"] == "planner"

    assert seen["failed"] == []
    assert len(seen["finished"]) == 1
    assert seen["finished"][0]["subagentRunId"] == started["subagentRunId"]

    phases = [(step["value"]["phase"], step["value"]["tool"]["name"]) for step in seen["steps"]]
    assert phases == [("tool_call", "free_hours"), ("tool_result", "free_hours")]
    assert {step["value"]["delegationId"] for step in seen["steps"]} == {call.id}
    assert seen["steps"][-1]["value"]["tool"]["ok"] is True

    order = seen["order"]
    opened = order.index("SUBAGENT_STARTED")
    closed = order.index("SUBAGENT_FINISHED")
    step_positions = [i for i, kind in enumerate(order) if kind == "STEP"]
    assert all(opened < i < closed for i in step_positions)
    assert closed < order.index("RUN_FINISHED")


@pytest.mark.django_db(transaction=True)
async def test_the_board_agent_delegates_to_the_planner() -> None:
    """The two held hours are absent from the answer, and the hour between them is not."""
    await _owner()

    events = await run(user_message("ask the planner when Friday is free"))

    _assert_delegated_to_the_planner(events)
    said = text(events)
    assert "The planner says:" in said
    assert "10:00" in said
    assert "9:00" not in said and "16:00" not in said


@pytest.mark.django_db(transaction=True)
async def test_the_admin_agent_delegates_to_the_planner() -> None:
    """One admin frontend tool is enough to route the script to the admin's branch."""
    user = await _owner(is_staff=True, is_superuser=True)
    client = AsyncClient()
    await sync_to_async(client.force_login)(user)
    payload = {
        "threadId": "thread-admin",
        "runId": f"run-{uuid.uuid4().hex[:8]}",
        "messages": [user_message("ask the planner when Friday is free")],
        "tools": [
            {
                "name": "open_changelist",
                "description": "Navigate to a model's admin changelist.",
                "parameters": {"type": "object", "properties": {}},
            }
        ],
        "context": [],
        "state": {},
        "forwardedProps": {},
    }
    response = await client.post(
        "/admin-agent/", data=json.dumps(payload), content_type="application/json"
    )
    assert response.status_code == 200, response.content[:400]
    events: list[dict[str, Any]] = []
    async for chunk in response.streaming_content:
        for line in chunk.decode().splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))

    _assert_delegated_to_the_planner(events)
    assert "stoppable" not in _phases(events)


@pytest.mark.django_db(transaction=True)
async def test_an_unwrapped_delegation_still_answers_only_unseen(settings: Any) -> None:
    """The child then runs unstreamed, which the scripted planner's other half answers."""
    settings.ROOT_URLCONF = __name__
    await _owner()

    events = await run(user_message("ask the planner when Friday is free"), path="/unwrapped/")

    order = [event["type"] for event in events]
    assert "RUN_ERROR" not in order, order
    assert order[-1] == "RUN_FINISHED", order
    seen = _delegation(events)
    assert seen["call"].arguments["agent_name"] == "planner"
    assert seen["started"] == [] and seen["finished"] == [] and seen["failed"] == []
    assert seen["steps"] == []
    said = text(events)
    assert "The planner says:" in said
    assert "10:00" in said
    assert "9:00" not in said and "16:00" not in said


@pytest.mark.django_db(transaction=True)
async def test_the_planner_pauses_once_before_it_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pause is what gives a person time to stop it."""
    paused: list[float] = []

    async def record(seconds: float) -> None:
        paused.append(seconds)

    monkeypatch.setattr("agent.scripted.PLANNER_PACE", 7)
    monkeypatch.setattr("agent.scripted.sleep", record)
    await _owner()

    await run(user_message("ask the planner when Friday is free"))

    assert paused == [7]


@pytest.mark.django_db(transaction=True)
async def test_a_stopped_planner_is_reported_as_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stopped once it has its hours, the board agent says so and does not ask again."""
    monkeypatch.setattr("agent.scripted.PLANNER_PACE", 60)
    await _owner()
    client = AsyncClient()
    payload = {
        "threadId": "thread-stop",
        "runId": "run-stop",
        "messages": [user_message("ask the planner when Friday is free")],
        "tools": [],
        "context": [],
        "state": {},
        "forwardedProps": {},
    }
    response = await client.post(
        "/agent/", data=json.dumps(payload), content_type="application/json", headers=AUTH
    )
    events: list[dict[str, Any]] = []
    async with asyncio.timeout(20):
        async for chunk in response.streaming_content:
            for line in chunk.decode().splitlines():
                if not line.startswith("data: "):
                    continue
                events.append(json.loads(line[6:]))
                value = events[-1].get("value")
                if events[-1].get("name") == SUBAGENT and value["phase"] == "tool_result":
                    url = f"/agent/threads/thread-stop/delegations/{value['delegationId']}/stop/"
                    stopped = await client.post(url, headers=AUTH)
                    assert stopped.status_code == 202, stopped.content[:400]

    assert [event.get("code") for event in events if event["type"] == "SUBAGENT_ERROR"] == [
        "cancelled"
    ]
    assert events[-1]["type"] == "RUN_FINISHED"
    assert tool_calls(events) == ["delegate_task", "free_hours"]
    phases = _phases(events)
    assert phases.index("tool_result") < phases.index("stop_requested")
    said = text(events)
    assert "You stopped the planner" in said
    assert "The planner says:" not in said


@pytest.mark.parametrize(
    "prompt", ["why did the planner stop?", "why did you ask the planner?"]
)
def test_a_question_about_the_planner_does_not_start_it(prompt: str) -> None:
    """After a stop the person may ask why, and that is not a request to run it again."""
    [said] = _respond(Turn(prompt=prompt, returns=()), {"delegate_task"})

    assert "only when you ask" in said


@pytest.mark.parametrize(
    "prompt",
    [
        "ask the planner again",
        "Please ask the planner when Friday is free",
        "ok, can you ask the planner about Friday?",
        "could you ask the planner about Monday?",
    ],
)
def test_a_request_for_the_planner_still_starts_it(prompt: str) -> None:
    """The narrower route still takes a request worded politely or as a question."""
    [call] = _respond(Turn(prompt=prompt, returns=()), {"delegate_task"})

    assert call[0].name == "delegate_task"


def test_the_planner_resolves_a_named_day_inside_the_week_on_screen() -> None:
    """Friday asked about on a Saturday is the Friday the grid shows, not next week's."""
    saturday = datetime.date(2026, 11, 7)
    assert WEEKDAYS[saturday.weekday()] == "saturday"

    [call] = _planner_respond(Turn(prompt="when is Friday free?", returns=()), saturday)

    assert json.loads(call[0].json_args) == {"day": "2026-11-06"}
