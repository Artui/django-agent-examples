from __future__ import annotations

import datetime
import json
from types import ModuleType
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import AsyncClient, override_settings
from django.urls import path
from django_spec_agents.contrib.store.models import StoredRunLog
from rest_framework.authtoken.models import Token

from board.models import Event, Membership, Organisation
from tests.wire import AUTH, run, user_message

MOUNT = "/answers/"
TEAM = "/answers/team/"
DEMO_TOKEN = "demo-token-not-a-secret"
COLLEAGUE_TOKEN = "colleague-token"
STRANGER_TOKEN = "stranger-token"
LONER_TOKEN = "loner-token"
WRITES = {"move_event", "reorder_event", "create_event", "write_week_note"}


@pytest.mark.django_db(transaction=True)
async def test_an_explain_answers_and_a_reload_runs_nothing() -> None:
    event = await _seed()

    status, events = await _post("explain-event", event.pk)
    assert status == 200 and _types(events)[0] == "RUN_STARTED", events[:2]
    body = await _get("explain-event", event.pk)
    again = await _get("explain-event", event.pk)
    reposted, stored = await _post("explain-event", event.pk)

    assert (
        body["status"] == "done"
        and "Standup" in body["text"]
        and "Room A" in body["text"]
    )
    assert again == body
    assert (reposted, stored) == (200, body)
    assert await _runs() == 1


@pytest.mark.django_db(transaction=True)
async def test_moving_the_event_makes_the_next_open_a_new_run() -> None:
    event = await _seed()
    await _post("explain-event", event.pk)
    before = await _get("explain-event", event.pk)

    moved = await AsyncClient().post(
        "/api/events/move/",
        data=json.dumps({"event_id": event.pk, "day": "2026-12-04", "start_hour": 14}),
        content_type="application/json",
        headers=AUTH,
    )
    assert moved.status_code == 200, moved.content[:300]
    stale = await AsyncClient().get(
        _url("explain-event"), {"subject": event.pk}, headers=AUTH
    )
    status, events = await _post("explain-event", event.pk)
    after = await _get("explain-event", event.pk)

    assert stale.status_code == 404
    assert status == 200 and "RUN_STARTED" in _types(events)
    assert after["thread_id"] != before["thread_id"] and "14:00" in after["text"]
    assert await _runs() == 2


@pytest.mark.django_db(transaction=True)
async def test_a_regenerate_that_fails_keeps_the_answer_it_would_have_replaced(
    monkeypatch: Any,
) -> None:
    """The component reads the kept answer back, so the card shows it rather than nothing."""
    from agent.answers_server import answer_model

    async def broken(messages: Any, info: Any) -> Any:
        raise RuntimeError("the model is down")
        yield ""

    event = await _seed()
    await _post("explain-event", event.pk)
    before = await _get("explain-event", event.pk)
    monkeypatch.setattr(answer_model, "stream_function", broken)

    response = await AsyncClient().post(
        _url("explain-event"),
        data=json.dumps({"subject": str(event.pk), "regenerate": True}),
        content_type="application/json",
        headers=AUTH,
    )
    sent = b"".join([chunk async for chunk in response.streaming_content])

    assert b"RUN_ERROR" in sent, sent[:300]
    assert await _get("explain-event", event.pk) == before


@pytest.mark.django_db(transaction=True)
async def test_no_answer_thread_reaches_the_inbox_or_the_board_s_threads() -> None:
    event = await _seed()
    await run(user_message("what is on the board?"), thread="t-board")
    await _post("explain-event", event.pk)
    answer = (await _get("explain-event", event.pk))["thread_id"]

    inbox = await AsyncClient().get("/agents-home/inbox/", headers=AUTH)
    threads = await AsyncClient().get("/agent/threads/", headers=AUTH)

    assert inbox.status_code == threads.status_code == 200
    listed = [row["thread_id"] for row in json.loads(inbox.content)["threads"]]
    board = json.dumps(json.loads(threads.content))
    assert "t-board" in listed and answer not in listed
    assert "t-board" in board and answer not in board


@pytest.mark.django_db(transaction=True)
async def test_the_answer_run_is_offered_only_read_tools(monkeypatch: Any) -> None:
    from agent.answers_server import answer_model

    offered: list[set[str]] = []
    original = answer_model.stream_function

    def spy(messages: Any, info: Any) -> Any:
        offered.append({tool.name for tool in info.function_tools})
        return original(messages, info)

    monkeypatch.setattr(answer_model, "stream_function", spy)
    event = await _seed()

    await _post("explain-event", event.pk)

    assert offered and all(
        {"list_events", "week_overview"} <= names for names in offered
    )
    assert not set().union(*offered) & WRITES


@pytest.mark.django_db(transaction=True)
async def test_moving_the_event_makes_the_next_brief_a_new_run() -> None:
    event = await _seed()
    await _post("event-brief", event.pk, mount=TEAM)
    before = await _get("event-brief", event.pk, mount=TEAM)

    moved = await AsyncClient().post(
        "/api/events/move/",
        data=json.dumps({"event_id": event.pk, "day": "2026-12-04", "start_hour": 14}),
        content_type="application/json",
        headers=AUTH,
    )
    assert moved.status_code == 200, moved.content[:300]
    stale = await AsyncClient().get(
        _url("event-brief", TEAM), {"subject": event.pk}, headers=AUTH
    )
    status, events = await _post("event-brief", event.pk, mount=TEAM)
    after = await _get("event-brief", event.pk, mount=TEAM)

    assert stale.status_code == 404
    assert status == 200 and "RUN_STARTED" in _types(events)
    assert after["thread_id"] != before["thread_id"] and "14:00" in after["text"]
    assert await _runs() == 2


@pytest.mark.django_db(transaction=True)
async def test_the_shared_brief_run_is_offered_no_tools(monkeypatch: Any) -> None:
    from agent.answers_server import answer_model

    offered: list[set[str]] = []
    original = answer_model.stream_function

    def spy(messages: Any, info: Any) -> Any:
        offered.append({tool.name for tool in info.function_tools})
        return original(messages, info)

    monkeypatch.setattr(answer_model, "stream_function", spy)
    event = await _seed()

    await _post("event-brief", event.pk, mount=TEAM)

    assert offered and not set().union(*offered), offered


@pytest.mark.django_db(transaction=True)
async def test_two_readers_of_the_shared_brief_cost_one_run() -> None:
    event = await _seed()

    status, events = await _post("event-brief", event.pk, mount=TEAM)
    assert status == 200 and "RUN_STARTED" in _types(events)
    owner = await _get("event-brief", event.pk, mount=TEAM)
    colleague = await _get("event-brief", event.pk, token=COLLEAGUE_TOKEN, mount=TEAM)
    reposted, stored = await _post(
        "event-brief", event.pk, token=COLLEAGUE_TOKEN, mount=TEAM
    )

    assert colleague["thread_id"] == owner["thread_id"]
    assert colleague["text"] == owner["text"] and "Room A" in owner["text"]
    assert owner["degraded"] is False
    assert (owner["can_regenerate"], colleague["can_regenerate"]) == (True, False)
    assert reposted == 200 and stored["thread_id"] == owner["thread_id"]
    assert await _runs() == 1


@pytest.mark.django_db(transaction=True)
async def test_a_reader_the_gate_refuses_gets_404_on_every_route() -> None:
    event = await _seed()
    await _post("event-brief", event.pk, mount=TEAM)
    stranger = _auth(STRANGER_TOKEN)
    client = AsyncClient()

    read = await client.get(
        _url("event-brief", TEAM), {"subject": event.pk}, headers=stranger
    )
    posted = await _raw_post("event-brief", str(event.pk), STRANGER_TOKEN, TEAM)
    follow = await client.get(
        f"{_url('event-brief', TEAM)}events/",
        {"subject": event.pk, "after": 0},
        headers=stranger,
    )
    explain = await client.get(
        _url("explain-event"), {"subject": event.pk}, headers=_auth(COLLEAGUE_TOKEN)
    )

    assert [read.status_code, posted.status_code, follow.status_code] == [404, 404, 404]
    assert explain.status_code == 404
    assert await _runs() == 1


@pytest.mark.django_db(transaction=True)
async def test_a_post_to_explain_by_a_reader_without_the_event_runs_nothing() -> None:
    event = await _seed()

    for token in (STRANGER_TOKEN, COLLEAGUE_TOKEN):
        refused = await _raw_post("explain-event", str(event.pk), token)
        assert refused.status_code == 404, token

    assert await _runs() == 0


@pytest.mark.django_db(transaction=True)
async def test_an_owner_outside_every_organisation_reads_their_own_brief() -> None:
    await _seed()
    loner = await get_user_model().objects.aget(username="loner")
    mine = await Event.objects.acreate(owner=loner, title="Solo", room="Room B")

    status, events = await _post("event-brief", mine.pk, token=LONER_TOKEN, mount=TEAM)
    brief = await _get("event-brief", mine.pk, token=LONER_TOKEN, mount=TEAM)

    assert status == 200 and "RUN_STARTED" in _types(events)
    assert "Solo" in brief["text"] and "Room B" in brief["text"]
    assert await _runs() == 1


@pytest.mark.django_db(transaction=True)
async def test_a_subject_of_superscript_digits_is_a_404_not_a_500() -> None:
    await _seed()

    read = await AsyncClient().get(
        _url("explain-event"), {"subject": "\u00b2"}, headers=_auth(DEMO_TOKEN)
    )
    posted = await _raw_post("explain-event", "\u00b2", DEMO_TOKEN)

    assert (read.status_code, posted.status_code) == (404, 404)


@pytest.mark.django_db(transaction=True)
async def test_a_shared_answer_whose_tool_fails_is_kept_once_and_marked_degraded() -> (
    None
):
    from django_ag_ui import AnswerSkill, AnswersServer
    from django_spec_agents import ScopedConversationStore
    from django_spec_agents.contrib.store.default_conversation_store import (
        DefaultConversationStore,
    )

    from agent import answers_server as answers

    degraded = AnswersServer(
        answers.registry,
        id="degraded",
        model=answers.answer_model,
        service_specs=answers.read_specs,
        skills=[
            AnswerSkill(
                "explain-shared",
                prompt=answers.EXPLAIN,
                subject=answers.shared_reader_gate,
                shared_subject=answers.public_event,
            )
        ],
        conversation_store=ScopedConversationStore(
            DefaultConversationStore(), scope="degraded"
        ),
        run_store=answers.run_store,
        get_user=answers.token_user,
        csrf_exempt=True,
    )
    urls = ModuleType("degraded_urls")
    vars(urls).update(urlpatterns=[path("d/", degraded.urls)])
    event = await _seed()

    with override_settings(ROOT_URLCONF=urls):
        status, events = await _post("explain-shared", event.pk, mount="/d/")
        owner = await _get("explain-shared", event.pk, mount="/d/")
        colleague = await _get(
            "explain-shared", event.pk, token=COLLEAGUE_TOKEN, mount="/d/"
        )
        reposted, stored = await _post(
            "explain-shared", event.pk, token=COLLEAGUE_TOKEN, mount="/d/"
        )

    assert status == 200 and "RUN_STARTED" in _types(events)
    assert "list_events" in {e.get("toolCallName") for e in events}
    assert owner["degraded"] is True and colleague["degraded"] is True
    assert colleague["thread_id"] == owner["thread_id"] and owner["text"]
    assert reposted == 200 and stored == colleague
    assert await _runs() == 1


async def _seed() -> Event:
    users = get_user_model().objects
    demo = await users.acreate(username="demo", is_staff=True, is_superuser=True)
    colleague = await users.acreate(username="colleague")
    stranger = await users.acreate(username="stranger")
    loner = await users.acreate(username="loner")
    for user, key in (
        (loner, LONER_TOKEN),
        (demo, DEMO_TOKEN),
        (colleague, COLLEAGUE_TOKEN),
        (stranger, STRANGER_TOKEN),
    ):
        await Token.objects.acreate(user=user, key=key)
    team = await Organisation.objects.acreate(name="Team")
    await Membership.objects.acreate(user=demo, organisation=team, is_admin=True)
    await Membership.objects.acreate(user=colleague, organisation=team)
    return await Event.objects.acreate(
        owner=demo,
        title="Standup",
        room="Room A",
        day=datetime.date(2026, 12, 3),
        start_hour=10,
    )


def _auth(token: str) -> dict[str, str]:
    return {"authorization": f"Token {token}"}


def _url(skill: str, mount: str = MOUNT) -> str:
    return f"{mount}answers/{skill}/"


async def _get(
    skill: str, subject: int, *, token: str = DEMO_TOKEN, mount: str = MOUNT
) -> dict[str, Any]:
    response = await AsyncClient().get(
        _url(skill, mount), {"subject": subject}, headers=_auth(token)
    )
    assert response.status_code == 200, response.content[:300]
    return json.loads(response.content)


async def _raw_post(skill: str, subject: str, token: str, mount: str = MOUNT) -> Any:
    return await AsyncClient().post(
        _url(skill, mount),
        data=json.dumps({"subject": subject}),
        content_type="application/json",
        headers=_auth(token),
    )


async def _post(
    skill: str, subject: int, *, token: str = DEMO_TOKEN, mount: str = MOUNT
) -> tuple[int, Any]:
    response = await _raw_post(skill, str(subject), token, mount)
    if not response.streaming:
        assert response["content-type"] == "application/json", response.status_code
        return response.status_code, json.loads(response.content)
    events: list[dict[str, Any]] = []
    async for chunk in response.streaming_content:
        for line in chunk.decode().splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return response.status_code, events


def _types(events: list[dict[str, Any]]) -> list[str]:
    return [event["type"] for event in events]


async def _runs() -> int:
    return await StoredRunLog.objects.filter(thread_id__contains="ans-").acount()


def test_the_two_answers_mounts_reverse_under_their_own_namespaces() -> None:
    from django.core.checks import run_checks

    assert [m.id for m in run_checks(tags=["urls"]) if m.id == "urls.W005"] == []
