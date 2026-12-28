from __future__ import annotations

import datetime
import json
from dataclasses import asdict, replace
from io import StringIO
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.test import Client, RequestFactory
from django.utils import timezone
from django_service_specs import ActingFor, NotPermitted, dispatch
from django_spec_agents import AgentDeps
from django_spec_agents.child_sessions.types.child_session_receipt import ChildSessionReceipt
from django_spec_agents.contrib.store.models import StoredThreadRun
from django_spec_tasks.models import SpecRun
from django_spec_tasks.worker.run_spec import run_spec
from pydantic_ai import RunContext, ToolFailed
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from agent import scripted, server
from agent.board_events import board_events
from agent.child_sessions import inbound_queue
from agent.conversations import read_conversation
from board.models import (
    Event,
    EventChange,
    Membership,
    NamedAgent,
    Organisation,
    Routine,
    WorkItem,
)
from board.named_agent_policy import OrganisationAgentPolicy
from board.routine_policy import OwnRoutinesPolicy
from board.services import UnknownEvent
from board.spec_tasks import ROUTINE_TIMEOUT, routines
from board.specs import (
    create_event_spec,
    list_events_spec,
    list_team_events_spec,
    move_event_spec,
    reorder_event_spec,
)
from support.access import customers
from tests.people import MEMBER_AUTH, agent_run, switch
from tests.wire import AUTH, approve, calls, run, text, tool_calls, transcript, user_message

pytestmark = pytest.mark.django_db(transaction=True)

BOOK = "@triage book a retro review on Friday at 18:00"
TEAM = "@triage how busy is the team?"


@pytest.fixture
def demo() -> Any:
    call_command("seed_board", stdout=StringIO())
    return _user("demo")


def _user(name: str) -> Any:
    return get_user_model().objects.get(username=name)


def _asking(content: str) -> dict[str, Any]:
    ref = {"kind": "agent", "id": "triage", "label": "triage", "text": "@triage"}
    return {**user_message(content), "metadata": {"mentions": [ref]}}


def _ask(content: str, auth: dict[str, str], thread: str = "t-asked") -> WorkItem:
    events = agent_run(_asking(content), thread=thread, auth=auth)
    assert tool_calls(events) == ["delegate_to"], text(events)
    return WorkItem.objects.get()


def _work(item: WorkItem) -> WorkItem:
    """The worker's half, as `db_worker` would do it."""
    run_spec(item.queue_run_id)
    item.refresh_from_db()
    return item


def _thread(thread_id: str, auth: dict[str, str]) -> Any:
    return Client(headers=auth).get(f"/agent/threads/{thread_id}/")


def _said(thread_id: str, auth: dict[str, str]) -> str:
    messages = json.loads(_thread(thread_id, auth).content)["messages"]
    return "\n".join(
        one["content"]
        for one in messages
        if one["role"] == "assistant" and isinstance(one.get("content"), str)
    )


def test_the_menu_offers_the_agent_beside_the_people_and_never_as_one(demo: Any) -> None:
    rows = _menu(AUTH)

    assert [(row["kind"], row["label"]) for row in rows] == [
        ("agent", "triage"),
        ("person", "demo"),
        ("person", "member"),
    ]


def test_an_agent_is_offered_to_its_own_organisation_and_not_while_viewing_as_a_customer(
    demo: Any,
) -> None:
    elsewhere = Organisation.objects.create(name="Elsewhere")
    Membership.objects.filter(user=_user("member")).update(organisation=elsewhere)
    assert "agent" not in {row["kind"] for row in _menu(MEMBER_AUTH)}

    switch(demo, _user("member"))
    assert "agent" not in {row["kind"] for row in _menu(AUTH)}
    events = agent_run(_asking(BOOK))
    assert "delegate_to" not in tool_calls(events)
    assert not WorkItem.objects.exists()


def test_support_cannot_log_in_as_the_agent(demo: Any) -> None:
    assert [str(one) for one in customers()] == ["member"]


def test_the_agent_books_on_the_asker_s_board_once_they_approve_and_the_record_names_it(
    demo: Any,
) -> None:
    item = _work(_ask(BOOK, MEMBER_AUTH))
    member, triage = _user("member"), _user("triage")

    assert item.state == "waiting", item.reason
    assert not Event.objects.filter(title="Retro review").exists()
    assert _thread(item.thread_id, MEMBER_AUTH).status_code == 200
    assert _thread(item.thread_id, AUTH).status_code == 404, "somebody else's work"

    _answer_the_card(item, MEMBER_AUTH)

    booked = Event.objects.get(title="Retro review")
    change = EventChange.objects.get(event=booked)
    assert (booked.owner, booked.start_hour) == (member, 18)
    assert (change.owner, change.made_by) == (member, triage)


def test_the_slot_the_agent_books_is_checked_on_the_asker_s_board(demo: Any) -> None:
    """The seed holds this week's Friday, which at a weekend is not the one the agent books."""
    Event.objects.filter(owner=demo, title="Retro").update(
        day=scripted._next_weekday("friday", datetime.date.today())
    )
    busy = _work(_ask("@triage book a sync on Friday at 16:00", AUTH))

    assert "already held by 'Retro'" in text(_answer_the_card(busy, AUTH))
    assert not Event.objects.filter(title="Sync").exists()


def test_the_agent_reads_the_team_for_somebody_who_may_and_not_for_somebody_who_may_not(
    demo: Any,
) -> None:
    refused = _work(_ask(TEAM, MEMBER_AUTH))
    assert "I may not read the team's week for you" in _said(refused.thread_id, MEMBER_AUTH)
    assert "scheduled" not in _said(refused.thread_id, MEMBER_AUTH)
    WorkItem.objects.all().delete()

    allowed = _work(_ask(TEAM, AUTH, thread="t-demo"))
    assert "The team has 10 scheduled: demo has 8 and member has 2" in _said(
        allowed.thread_id, AUTH
    )


def test_the_asking_thread_is_told_what_the_agent_did_and_by_whom(demo: Any) -> None:
    _work(_ask(TEAM, AUTH))

    assert "@triage reports: The team has 10" in _said("t-asked", AUTH)


def test_the_report_names_the_agent_the_approval_gave_the_work_to(
    demo: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ask_before_delegating(monkeypatch)
    triage = NamedAgent.objects.get(handle="triage")
    NamedAgent.objects.create(
        handle="backup",
        agent_id=triage.agent_id,
        identity_key=triage.identity_key,
        charter_tools=triage.charter_tools,
        organisation=triage.organisation,
        sponsor=demo,
    )
    asked = _asking(f"@backup {TEAM}")
    refs = asked["metadata"]["mentions"]
    refs.append({**refs[0], "id": "backup", "label": "backup", "text": "@backup"})
    events = agent_run(asked, thread="t-asked")
    (proposed,) = calls(events)
    assert (proposed.name, proposed.arguments["handle"]) == ("delegate_to", "triage")
    assert not WorkItem.objects.exists(), "it waits for the card"

    (yes,) = approve(events)
    yes["payload"]["editedArgs"] = {**proposed.arguments, "handle": "backup"}
    agent_run(asked, *transcript(events), thread="t-asked", resume=[yes])
    item = _work(WorkItem.objects.get())

    assert item.agent == "backup"
    said = _said("t-asked", AUTH)
    assert "@backup has it" in said
    assert "@backup reports: The team has 10" in said


@pytest.mark.parametrize("stored", ["without the key", "with no handle"])
def test_a_receipt_that_names_no_agent_leaves_the_one_the_call_named(stored: str) -> None:
    receipt = asdict(ChildSessionReceipt("board", "t-child", None))
    assert receipt["handle"] is None
    if stored == "without the key":
        del receipt["handle"]
    history = [
        ModelResponse([ToolCallPart("delegate_to", {"handle": "triage"}, "c-1")]),
        ModelRequest([ToolReturnPart("delegate_to", json.dumps(receipt), "c-1")]),
    ]

    assert scripted._at_work(history) == {"t-child": "triage"}


def test_the_asking_thread_is_told_when_the_worker_refuses_the_work(demo: Any) -> None:
    item = _ask(BOOK, MEMBER_AUTH)
    get_user_model().objects.filter(pk=demo.pk).update(is_active=False)

    _work(item)

    assert item.state == "refused"
    assert f"@triage reports: {item.reason}" in _said("t-asked", MEMBER_AUTH)
    assert StoredThreadRun.objects.get(thread_id="t-asked").status == "idle"
    assert not SpecRun.objects.filter(state="PENDING").exists()


def test_a_job_s_lease_outlasts_the_work_and_the_reply_it_wakes() -> None:
    assert routines.lease.total_seconds() > ROUTINE_TIMEOUT + inbound_queue.timeout


def test_the_agent_and_the_person_must_each_hold_the_permission(demo: Any) -> None:
    triage, member = _user("triage"), _user("member")

    def read(principal: Any) -> int:
        return dispatch(list_team_events_spec, principal=principal, arguments={}).value.count()

    assert read(triage) == read(ActingFor((triage, demo))) == 10
    for refused in (member, ActingFor((triage, member)), ActingFor((member, demo))):
        with pytest.raises(NotPermitted):
            read(refused)


def test_the_team_is_the_acting_person_s_organisation_alone(demo: Any) -> None:
    stranger = get_user_model().objects.create(username="stranger", is_superuser=True)
    abroad = Organisation.objects.create(name="Elsewhere")
    Event.objects.create(owner=stranger, title="Theirs", day="2026-08-10", start_hour=9)
    Membership.objects.create(user=stranger, organisation=abroad)

    seen = dispatch(list_team_events_spec, principal=demo, arguments={}).value

    assert "Theirs" not in {event.title for event in seen}
    assert None not in {event.day for event in seen}, "a backlog is its owner's own"


def test_the_agent_s_own_board_is_not_the_person_s(demo: Any) -> None:
    triage = _user("triage")

    alone = dispatch(list_events_spec, principal=triage, arguments={}).value
    for_demo = dispatch(list_events_spec, principal=ActingFor((triage, demo)), arguments={}).value

    assert not alone.exists()
    assert {event.owner for event in for_demo} == {demo}


def test_the_agent_moves_and_orders_the_person_s_events_and_nobody_else_s(demo: Any) -> None:
    triage, member = _user("triage"), _user("member")
    chain = ActingFor((triage, member))
    supplies = Event.objects.get(owner=member, day=None)

    def do(spec: Any, **arguments: Any) -> Event:
        return dispatch(spec, principal=chain, arguments=arguments).value

    added = do(create_event_spec, title="Label the shelves")
    assert (added.owner, added.position) == (member, supplies.position + 1)
    do(reorder_event_spec, event_id=added.pk, before_event_id=supplies.pk)
    ordered = Event.objects.filter(owner=member, day=None).order_by("position")
    assert list(ordered) == [added, supplies]

    do(move_event_spec, event_id=added.pk, day="2026-08-14", start_hour=20)
    change = EventChange.objects.filter(event=added).latest("pk")
    assert (change.owner, change.made_by) == (member, triage)
    with pytest.raises(UnknownEvent):
        do(move_event_spec, event_id=demo.events.first().pk, day="2026-08-14", start_hour=21)


def test_the_person_cannot_run_the_agent_s_thread_as_themselves_alone(demo: Any) -> None:
    item = _ask(BOOK, MEMBER_AUTH)
    payload = {
        "threadId": item.thread_id,
        "runId": "run-early",
        "messages": [user_message("what is on the board?")],
        "tools": [],
        "context": [],
        "state": {},
        "forwardedProps": {},
    }

    answer = Client(headers=MEMBER_AUTH).post("/agent/", payload, "application/json")

    assert answer.status_code == 409


def test_an_agent_that_left_the_organisation_is_refused_whoever_it_acts_for(demo: Any) -> None:
    triage = _user("triage")
    agent = NamedAgent.objects.get(handle="triage")
    duty = Routine.objects.get(actor="triage")
    agents, routines = OrganisationAgentPolicy(), OwnRoutinesPolicy()
    assert agents.can_delegate((triage, demo), agent) and routines.can_run((triage, demo), duty)

    Membership.objects.filter(user=triage).delete()

    assert not agents.can_delegate((triage, demo), agent)
    assert not routines.can_run((triage, demo), duty)


def test_the_admin_reads_a_work_item_and_never_writes_one(demo: Any) -> None:
    item = _ask(BOOK, MEMBER_AUTH)
    client = Client()
    client.force_login(demo)
    row = f"/admin/board/workitem/{item.pk}"

    assert client.get(f"{row}/change/").status_code == 200
    assert client.get("/admin/board/workitem/add/").status_code == 403
    assert client.post(f"{row}/change/", {"task": "something else"}).status_code == 403
    assert client.post(f"{row}/delete/", {"post": "yes"}).status_code == 403


def test_the_agent_cannot_reach_a_mount_that_would_run_as_the_person_alone(demo: Any) -> None:
    item = _work(_ask("@triage ask the MCP agent what is on the board", MEMBER_AUTH))

    assert "The MCP agent could not take that" in _said(item.thread_id, MEMBER_AUTH)


def test_deactivating_the_sponsor_fails_the_queued_work_and_stops_the_agent(demo: Any) -> None:
    item = _ask(BOOK, MEMBER_AUTH)
    get_user_model().objects.filter(pk=demo.pk).update(is_active=False)

    _work(item)

    assert item.state == "refused" and item.reason
    assert _thread(item.thread_id, MEMBER_AUTH).status_code == 404, "no run ever started"
    assert not Event.objects.filter(title="Retro review").exists()

    call_command("run_due_routines", stdout=StringIO())

    agent = NamedAgent.objects.get(handle="triage")
    assert (agent.enabled, bool(agent.paused_reason)) == (False, True)
    assert "agent" not in {row["kind"] for row in _menu(MEMBER_AUTH)}
    assert "delegate_to" not in tool_calls(agent_run(_asking(BOOK), auth=MEMBER_AUTH))


def test_a_sponsor_who_no_longer_administers_the_organisation_stops_the_agent(demo: Any) -> None:
    item = _ask(BOOK, MEMBER_AUTH)
    Membership.objects.filter(user=demo).update(is_admin=False)

    assert _work(item).state == "refused"


def test_somebody_who_left_since_they_asked_is_refused(demo: Any) -> None:
    item = _ask(BOOK, MEMBER_AUTH)
    Membership.objects.filter(user=_user("member")).delete()

    assert _work(item).state == "refused"


def test_the_policy_shows_an_agent_to_its_organisation_alone(demo: Any) -> None:
    policy = OrganisationAgentPolicy()
    stranger = get_user_model().objects.create(username="stranger")

    assert [agent.handle for agent in policy.visible(_request(_user("member")))] == ["triage"]
    assert not policy.visible(_request(stranger)).exists()
    assert not policy.visible(_request(AnonymousUser())).exists()


def test_only_an_admin_of_its_organisation_edits_an_agent(demo: Any) -> None:
    agent = NamedAgent.objects.get(handle="triage")
    policy = OrganisationAgentPolicy()

    assert policy.can_write(_request(demo), agent)
    assert not policy.can_write(_request(_user("member")), agent)
    Membership.objects.filter(user=demo).update(
        organisation=Organisation.objects.create(name="Elsewhere")
    )
    assert not policy.can_write(_request(demo), agent)


def test_the_duty_runs_as_the_agent_alone_into_its_sponsor_s_history(demo: Any) -> None:
    duty = _fire_the_duty()

    assert duty.last_thread_id is not None, duty.paused_reason
    assert "The team has 10 scheduled" in _said(duty.last_thread_id, AUTH)
    assert _thread(duty.last_thread_id, MEMBER_AUTH).status_code == 404


def test_the_duty_may_use_only_what_its_charter_names(demo: Any) -> None:
    Routine.objects.filter(actor="triage").update(prompt="Book a sweep on Friday at 19:00")

    duty = _fire_the_duty()

    assert "has not registered create_event" in _said(duty.last_thread_id, AUTH)
    assert not Event.objects.filter(title="Sweep").exists()


def test_the_duty_is_its_sponsor_s_to_see_and_nobody_else_s(demo: Any) -> None:
    listed = {
        who: [row["name"] for row in _json("/agent/routines/", auth)["routines"]]
        for who, auth in (("demo", AUTH), ("member", MEMBER_AUTH))
    }

    assert listed == {"demo": ["Monday week review", "Weekday team check"], "member": []}


def test_the_agent_may_not_open_the_conversations_of_whom_it_works_for(demo: Any) -> None:
    agent_run("what is on the board?", thread="t-private")
    request = _request(demo)
    own = AgentDeps(user=demo, call_context={"request": request})
    lent = _acting(demo, call_context={"request": request})

    assert "what is on the board?" in async_to_sync(read_conversation)(_context(own), "t-private")
    with pytest.raises(ToolFailed, match="may not read"):
        async_to_sync(read_conversation)(_context(lent), "t-private")


def test_a_function_tool_reads_the_board_only_while_the_agent_may_act(demo: Any) -> None:
    deps = _acting(demo)
    assert {event.owner for event in board_events(_context(deps))} == {demo}

    deps.principal.chain[0].is_active = False
    with pytest.raises(ToolFailed):
        board_events(_context(deps))


def test_the_agent_is_not_lent_what_the_person_has_as_staff(
    demo: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered: list[set[str]] = []
    told: list[str] = []
    respond = scripted._respond

    def spy(turn: Any, available: set[str], instructions: str = "") -> list[Any]:
        # The job also runs the asker's own reply to the report, with the asker's tools.
        if "<task_output" not in turn.prompt:
            offered.append(available)
            told.append(instructions)
        return respond(turn, available, instructions)

    monkeypatch.setattr(scripted, "_respond", spy)

    item = _ask(TEAM, AUTH)
    lent = {"query_model", "create_skill", "update_skill", "enable_skill", "disable_skill"}
    assert lent <= offered[0], "the demo user is staff, and an admin of the organisation"
    assert "create-skill" in told[0]
    offered.clear()
    told.clear()
    _work(item)

    assert offered and "list_team_events" in offered[0]
    assert not any(lent & available for available in offered)
    assert not any("create-skill" in instructions for instructions in told)


@pytest.mark.parametrize(
    ("prompt", "tool"),
    [
        ("@triage book a retro on Friday at 15:00", "delegate_to"),
        ("@triage read the team's week", "delegate_to"),
        ("who is @triage", None),
    ],
)
def test_the_offline_model_hands_a_mentioned_agent_work_and_not_a_question_about_it(
    prompt: str, tool: str | None
) -> None:
    named = scripted.Mentioned("@triage", "agent", "triage", "a named agent")
    turn = scripted.Turn(prompt=prompt, returns=(), mentioned=(named,))

    (answer,) = scripted._respond(turn, {"delegate_to", "create_event", "list_team_events"})

    if tool is None:
        assert answer == "@triage is a named agent."
    else:
        assert [call.name for call in answer.values()] == [tool]


def _ask_before_delegating(monkeypatch: pytest.MonkeyPatch) -> None:
    """The mount lets `delegate_to` run unasked and builds its agent once, so gate and rebuild."""
    config = server.agent._config
    guard = config.tool_guard
    gated = replace(guard, require_approval=guard.require_approval | {"delegate_to"})
    monkeypatch.setitem(vars(config), "tool_guard", gated)
    monkeypatch.setattr(server.agent._view, "_built_agent", None)


def _acting(person: Any, **given: Any) -> AgentDeps:
    """The deps of a run the agent does for `person`."""
    chain = (("agent", "triage"), ("user", str(person.pk)))
    return AgentDeps(
        user=person, principal=ActingFor((_user("triage"), person)), chain=chain, **given
    )


def _context(deps: AgentDeps) -> Any:
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage())


def _answer_the_card(item: WorkItem, auth: dict[str, str]) -> list[dict[str, Any]]:
    """Open the agent's thread as the chat does, and approve the one call it waits on."""
    messages = json.loads(_thread(item.thread_id, auth).content)["messages"]
    (asked,) = [call["id"] for one in messages for call in one.get("toolCalls") or ()]
    yes = {"interruptId": f"int-{asked}", "status": "resolved", "payload": {"approved": True}}
    return async_to_sync(run)(*messages, thread=item.thread_id, auth=auth, resume=[yes])


def _fire_the_duty() -> Routine:
    """One sweep with the duty alone due, then the worker's half."""
    past = timezone.now() - datetime.timedelta(minutes=1)
    Routine.objects.filter(actor="triage").update(next_fire_at=past)
    call_command("run_due_routines", stdout=StringIO())
    duty = Routine.objects.get(actor="triage")
    if duty.last_run_id is not None:
        run_spec(duty.last_run_id)
        duty.refresh_from_db()
    return duty


def _menu(auth: dict[str, str]) -> list[dict[str, Any]]:
    return _json("/agent/mentions/?trigger=people&q=", auth)


def _json(url: str, auth: dict[str, str]) -> Any:
    response = Client(headers=auth).get(url)
    assert response.status_code == 200, response.content[:300]
    return json.loads(response.content)


def _request(user: Any) -> Any:
    request = RequestFactory().get("/")
    request.user = user
    return request
