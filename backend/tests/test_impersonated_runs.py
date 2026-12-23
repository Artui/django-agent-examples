from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import AsyncClient, Client, RequestFactory
from django_service_specs import Impersonating
from django_spec_agents import AgentDeps
from pydantic_ai import ToolFailed

from agent.delegation import free_hours
from agent.impersonation import board_deps
from agent.server import agent
from agent.staff_reads import _staff_request
from agent.tools import week_overview
from board.models import Event, EventChange
from support.models import Impersonation, RunSubject
from tests.people import (
    MEMBER_AUTH,
    agent_run,
    results,
    signed_in,
    staff_and_customer,
    switch,
    titles,
)
from tests.wire import (
    AUTH,
    answered,
    approve,
    calls,
    interrupts,
    text,
    tool_calls,
    transcript,
    user_message,
)

pytestmark = pytest.mark.django_db(transaction=True)

BOOK = "book a design sync on 2026-08-14 at 14:00"
REORDER = "put lab keys first in the backlog"
DAY = "2026-08-14"


@pytest.fixture
def people() -> tuple[Any, Any]:
    return staff_and_customer()


def test_a_run_reads_the_customer_s_board_until_stopped(people: tuple[Any, Any]) -> None:
    demo, member = people
    switch(demo, member)

    shown = results(agent_run("what is on the board?"))
    assert "Lab supplies" in shown and "Staff standup" not in shown

    signed_in(demo).post("/support/stop/")
    shown = results(agent_run("what is on the board?"))
    assert "Staff standup" in shown and "Lab supplies" not in shown


def test_nothing_a_run_s_body_or_headers_say_names_the_subject(people: tuple[Any, Any]) -> None:
    _, member = people
    named = {"subject": member.pk, "principal": "member", "runs_as": member.pk}

    events = agent_run(
        "what is on the board?",
        state=named,
        forwarded=named,
        context=[{"description": "subject", "value": "member"}],
        auth={**AUTH, "x-impersonate": str(member.pk)},
    )

    assert "Staff standup" in results(events) and "Lab supplies" not in results(events)


def test_a_withdrawn_policy_refuses_the_next_call(people: tuple[Any, Any]) -> None:
    """The switch is still on, so nothing falls back to the staff member's own board either."""
    demo, member = people
    switch(demo, member)
    page, api = signed_in(demo), Client(headers=AUTH)
    assert page.get("/board/").status_code == api.get("/api/events/").status_code == 200
    assert "Lab supplies" in results(agent_run("what is on the board?"))

    get_user_model().objects.filter(pk=member.pk).update(is_staff=True)

    assert page.get("/board/").status_code == api.get("/api/events/").status_code == 403
    refused = agent_run("what is on the board?")
    assert tool_calls(refused) == ["list_events"]
    assert "Lab supplies" not in results(refused) and "Staff standup" not in results(refused)
    assert "permission" in text(refused).lower()


def test_the_agent_cannot_reorder_a_customer_s_backlog_and_says_so(
    people: tuple[Any, Any],
) -> None:
    demo, member = people
    switch(demo, member)

    refused = agent_run(REORDER)

    assert tool_calls(refused) == ["list_events", "reorder_event"]
    assert "the board refused that" in text(refused).lower()
    assert titles(member) == ["Lab supplies", "Lab keys"]

    allowed = agent_run(REORDER, auth=MEMBER_AUTH)
    assert "reordered the backlog" in text(allowed).lower()
    assert titles(member) == ["Lab keys", "Lab supplies"]


def test_a_refused_page_reorder_is_reported_from_the_page_s_own_alert() -> None:
    """The drag succeeds whatever the board answers, so the script reads the page after it."""
    staff_and_customer()
    tools = [
        {"name": name, "description": name, "parameters": {"type": "object"}}
        for name in ("read_page", "drag_and_drop")
    ]
    backlog = [{"id": "event-1", "label": "Lab supplies"}, {"id": "event-2", "label": "Lab keys"}]
    page = {"backlog": backlog}
    history = [user_message(REORDER)]
    for answer in (page, {"ok": True}, {**page, "alerts": [{"text": "Not yours to order."}]}):
        history = answered(history, agent_run(*history, tools=tools), answer)

    said = text(agent_run(*history, tools=tools))

    assert "Not yours to order." in said and "Reordered" not in said


def test_a_change_through_the_agent_names_the_staff_member(people: tuple[Any, Any]) -> None:
    demo, member = people
    switch(demo, member)
    asked = [user_message(BOOK)]
    deferred = agent_run(*asked)
    agent_run(*asked, *transcript(deferred), resume=approve(deferred))

    change = EventChange.objects.select_related("event", "owner", "made_by").get()
    assert (change.event.owner, change.owner, change.made_by) == (member, member, demo)

    agent_run("add order gloves to the backlog", auth=MEMBER_AUTH)
    assert EventChange.objects.first().made_by == member


def test_the_thread_is_the_staff_member_s(people: tuple[Any, Any]) -> None:
    demo, member = people
    switch(demo, member)
    agent_run("what is on the board?", thread="t-support")

    assert _threads(AUTH) == ["t-support"]
    assert _threads(MEMBER_AUTH) == []


def test_the_run_s_request_stays_the_staff_member_s_after_a_spec_has_run(
    people: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The routine and skill tools read it, and would write the customer's own rows."""
    demo, member = people
    switch(demo, member)
    built: list[AgentDeps] = []

    def factory(request: Any) -> AgentDeps:
        built.append(board_deps(request))
        return built[-1]

    monkeypatch.setattr(agent._view, "_deps_factory", factory)

    assert "Lab supplies" in results(agent_run("what is on the board?"))

    assert [deps.call_context["request"].user for deps in built] == [demo]


@pytest.mark.parametrize("raised_as_customer", [True, False])
def test_an_approval_is_refused_once_the_switch_has_changed(
    people: tuple[Any, Any], raised_as_customer: bool
) -> None:
    """The deps are built again for the answer, so the booking would land on the other board."""
    demo, member = people
    if raised_as_customer:
        switch(demo, member)
    asked = [user_message(BOOK)]
    deferred = agent_run(*asked)
    assert len(interrupts(deferred)) == 1
    if raised_as_customer:
        Impersonation.objects.all().delete()
    else:
        switch(demo, member)
    answer = {"resume": approve(deferred), "thread": "thread-test"}

    assert _status(*asked, *transcript(deferred), **answer) == 403
    assert not Event.objects.filter(title="Design sync").exists()

    if raised_as_customer:
        switch(demo, member)
    else:
        Impersonation.objects.all().delete()
    agent_run(*asked, *transcript(deferred), resume=approve(deferred))
    owner = member if raised_as_customer else demo
    assert Event.objects.get(title="Design sync").owner == owner, "the card itself still stands"


@pytest.mark.parametrize("raised_as_customer", [True, False])
@pytest.mark.parametrize("answered_on", ["a later message", "an unused thread", "resume"])
def test_no_other_way_round_answers_a_card_on_the_other_board(
    people: tuple[Any, Any], raised_as_customer: bool, answered_on: str
) -> None:
    demo, member = people
    if raised_as_customer:
        switch(demo, member)
    history, answer = _raised()
    _flip(demo, member)
    if answered_on == "a later message":
        agent_run("what is on the board?")
    elif answered_on == "an unused thread":
        answer["thread"] = "thread-unused"
    else:
        answer["path"] = "/agent/resume/run-asked/"

    assert _status(*history, **answer) == 403
    assert not Event.objects.filter(title="Design sync").exists()


@pytest.mark.parametrize("raised_as_customer", [True, False])
def test_a_refused_request_cannot_relabel_a_run(
    people: tuple[Any, Any], raised_as_customer: bool
) -> None:
    """The same run id, sent once before the card and once after it, for the other person."""
    demo, member = people
    if raised_as_customer:
        switch(demo, member)
    history, answer = _raised()
    _flip(demo, member)
    reused = {"resume": None, "thread": "thread-other", "path": "/agent/resume/nope/"}

    assert _status(user_message("hello"), **reused, run_id="run-asked") == 403
    assert _status(*history, **answer) == 403

    assert _status(user_message("hello"), **reused, run_id="run-later") == 404
    _flip(demo, member)
    assert _status(user_message(BOOK), resume=None, thread="thread-new", run_id="run-later") == 403
    assert not Event.objects.filter(title="Design sync").exists()


def test_a_forked_run_s_card_belongs_to_the_board_it_was_asked_about(
    people: tuple[Any, Any],
) -> None:
    demo, member = people
    switch(demo, member)
    agent_run("what is on the board?", run_id="run-first")
    asked = [user_message(BOOK)]
    forked = agent_run(
        *asked, path="/agent/fork/run-first/", thread="thread-fork", run_id="run-forked"
    )
    assert len(interrupts(forked)) == 1
    _flip(demo, member)

    answer = {"resume": approve(forked), "thread": "thread-fork"}
    assert _status(*asked, *transcript(forked), **answer) == 403
    assert not Event.objects.filter(title="Design sync").exists()


def test_staff_who_never_viewed_as_anyone_may_answer_an_older_card(
    people: tuple[Any, Any],
) -> None:
    demo, _ = people
    history, answer = _raised()
    agent_run("what is on the board?")

    assert _status(*history, **answer) == 200
    assert Event.objects.get(title="Design sync").owner == demo


def test_a_card_from_a_run_nobody_recorded_is_the_staff_member_s_own(
    people: tuple[Any, Any],
) -> None:
    """A headless run passes no guard, so it leaves no row, and it runs as its own person."""
    demo, member = people
    switch(demo, member)
    agent_run("what is on the board?")
    _flip(demo, member)
    history, answer = _raised()
    RunSubject.objects.filter(run_id="run-asked").delete()

    assert _status(*history, **answer) == 200
    assert Event.objects.get(title="Design sync").owner == demo


def test_a_colleague_s_run_of_the_same_id_does_not_decide(people: tuple[Any, Any]) -> None:
    demo, member = people
    users = get_user_model().objects
    colleague = users.create(username="colleague", is_staff=True)
    other = users.create(username="other")
    RunSubject.objects.create(actor=colleague, run_id="run-asked", subject=other)
    switch(demo, member)
    history, answer = _raised()

    assert _status(*history, **answer) == 200
    assert Event.objects.get(title="Design sync").owner == member


def test_the_run_s_copy_of_the_request_keeps_both_ways_of_reading_its_user(
    people: tuple[Any, Any],
) -> None:
    demo, member = people
    request = RequestFactory().get("/agent/")
    request.user, request.auser = demo, "the actor's"
    request.runs_as = Impersonating(actor=demo, subject=member)
    copied = board_deps(request).call_context["request"]

    copied.user, copied.auser = member, "the subject's"

    assert (request.user, request.auser) == (copied.user, copied.auser) == (demo, "the actor's")


def test_the_week_overview_counts_the_customer_s_events(people: tuple[Any, Any]) -> None:
    demo, member = people

    assert week_overview(_ctx(demo, member)) == "Scheduled per day: . Backlog: 2."
    assert week_overview(_ctx(demo)) == "Scheduled per day: . Backlog: 1."


def test_the_planner_s_free_hours_are_the_customer_s(people: tuple[Any, Any]) -> None:
    demo, member = people
    Event.objects.create(owner=demo, title="Staff call", day=DAY, start_hour=9)
    Event.objects.create(owner=member, title="Lab session", day=DAY, start_hour=13)

    seen = free_hours(_ctx(demo, member), DAY)["free"]
    assert 9 in seen and 13 not in seen
    seen = free_hours(_ctx(demo), DAY)["free"]
    assert 13 in seen and 9 not in seen


@pytest.mark.parametrize("read", [week_overview, lambda ctx: free_hours(ctx, DAY)])
def test_a_function_tool_asks_the_policy_before_it_reads(
    people: tuple[Any, Any], read: Any
) -> None:
    demo, member = people
    get_user_model().objects.filter(pk=demo.pk).update(is_staff=False)

    with pytest.raises(ToolFailed):
        read(_ctx(demo, member))


def test_a_planner_that_is_refused_says_so(
    people: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hand-off still runs, and must not call a board it could not read fully booked."""
    monkeypatch.setattr("agent.scripted.PLANNER_PACE", 0)
    demo, member = people
    switch(demo, member)
    get_user_model().objects.filter(pk=demo.pk).update(is_staff=False)

    said = text(agent_run("ask the planner when Friday is free"))

    assert "could not read the board" in said and "fully booked" not in said


def test_query_model_is_withheld_from_an_impersonated_run(people: tuple[Any, Any]) -> None:
    """It reads the staff member's rows through the admin, which has no customer's view."""
    demo, member = people

    assert _staff_request(_ctx(demo).deps)
    assert not _staff_request(_ctx(demo, member).deps)


def _ctx(actor: Any, subject: Any = None) -> Any:
    principal = None if subject is None else Impersonating(actor=actor, subject=subject)
    deps = AgentDeps(user=actor, principal=principal, call_context={"request": object()})
    return SimpleNamespace(deps=deps)


def _threads(auth: dict[str, str]) -> list[str]:
    async def listed() -> Any:
        return (await AsyncClient().get("/agent/threads/", headers=auth)).json()

    return [row["thread_id"] for row in async_to_sync(listed)()["threads"]]


def _raised(run_id: str = "run-asked") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """A booking's card, as the history up to it and the answer that approves it."""
    asked = [user_message(BOOK)]
    deferred = agent_run(*asked, run_id=run_id)
    assert len(interrupts(deferred)) == 1
    return [*asked, *transcript(deferred)], {"resume": approve(deferred), "thread": "thread-test"}


def _flip(demo: Any, member: Any) -> None:
    """Stop when the switch is on, start when it is off."""
    if not Impersonation.objects.filter(actor=demo).delete()[0]:
        switch(demo, member)


def _status(
    *messages: dict[str, Any],
    resume: Any,
    thread: str,
    path: str = "/agent/",
    run_id: str = "run-answer",
) -> int:
    """The bare status of a run request, since `wire.run` insists on a stream."""
    payload = {
        "threadId": thread,
        "runId": run_id,
        "messages": list(messages),
        "tools": [],
        "context": [],
        "state": {},
        "forwardedProps": {},
        "resume": resume,
    }

    async def post() -> int:
        response = await AsyncClient().post(
            path, json.dumps(payload), content_type="application/json", headers=AUTH
        )
        if response.streaming:
            async for _ in response.streaming_content:
                pass
        return response.status_code

    return async_to_sync(post)()
