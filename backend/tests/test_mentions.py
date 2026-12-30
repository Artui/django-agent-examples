from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django_ag_ui import MentionRef
from django_ag_ui.constants import MAX_MENTION_MATCHES
from django_spec_agents.contrib.store.models import StoredConversation

from agent.conversations import conversations
from agent.people import people as people_source
from agent.server import agent
from board.models import Membership, Organisation
from support.models import Impersonation
from tests.people import (
    MEMBER_AUTH,
    agent_run,
    results,
    signed_in,
    staff_and_customer,
    switch,
)
from tests.wire import AUTH, calls, text, tool_calls, user_message

pytestmark = pytest.mark.django_db(transaction=True)

REFUSED = "I could not find"


@pytest.fixture
def users() -> tuple[Any, Any]:
    """The two seeded people in one organisation, and a third in another."""
    demo, member = staff_and_customer()
    ours = Organisation.objects.create(name="Demo Co")
    Membership.objects.create(user=demo, organisation=ours, is_admin=True)
    Membership.objects.create(user=member, organisation=ours)
    outsider = get_user_model().objects.create(username="outsider")
    theirs = Organisation.objects.create(name="Other Co")
    Membership.objects.create(user=outsider, organisation=theirs)
    return demo, member


def test_the_menus_offer_colleagues_and_the_caller_s_own_conversations(
    users: tuple[Any, Any],
) -> None:
    agent_run("what is on the board?", thread="t-demo")
    agent_run("how busy is my week?", thread="t-member", auth=MEMBER_AUTH)

    assert [(one["name"], one["trigger"]) for one in _get(AUTH)] == [
        ("people", "@"),
        ("conversations", "#"),
    ]
    assert _labels(AUTH, "people") == ["demo", "member"]
    assert _labels(AUTH, "people", "MEM") == ["member"]
    assert _labels(AUTH, "conversations") == ["what is on the board?"]
    assert _labels(AUTH, "conversations", "ON THE") == ["what is on the board?"]
    assert _labels(AUTH, "conversations", "busy") == []
    assert _labels(MEMBER_AUTH, "conversations") == ["how busy is my week?"]


def test_the_open_conversation_is_not_offered(users: tuple[Any, Any]) -> None:
    agent_run("what is on the board?", thread="t-earlier")
    agent_run("who is on the board?", thread="t-open")
    both = ["who is on the board?", "what is on the board?"]

    assert _labels(AUTH, "conversations", thread="t-open") == ["what is on the board?"]
    assert _labels(AUTH, "conversations", "on the", thread="t-open") == ["what is on the board?"]
    assert _labels(AUTH, "conversations") == both
    assert _labels(AUTH, "conversations", thread="t-nothing") == both


def test_an_open_conversation_of_another_user_changes_nothing(users: tuple[Any, Any]) -> None:
    agent_run("what is on the board?", thread="t-demo")
    agent_run("how busy is my week?", thread="t-member", auth=MEMBER_AUTH)

    assert _labels(AUTH, "conversations", thread="t-member") == ["what is on the board?"]


def test_leaving_out_the_open_conversation_does_not_shorten_a_full_menu(
    users: tuple[Any, Any],
) -> None:
    demo, _ = users
    _store(demo, MAX_MENTION_MATCHES + 1)

    offered = _labels(AUTH, "conversations", thread=f"t-{MAX_MENTION_MATCHES}")

    assert len(offered) == MAX_MENTION_MATCHES and f"chat {MAX_MENTION_MATCHES}" not in offered


def test_a_search_and_a_mention_read_no_more_as_the_conversations_grow(
    users: tuple[Any, Any],
) -> None:
    """The reads are counted, and each one is also bounded: one unbounded read is one query too."""
    demo, _ = users
    asked = _mentioning("what was said in #chat 0?", _conversation("t-0", "chat 0"))

    def reads() -> tuple[int, int]:
        with CaptureQueriesContext(connection) as searched:
            assert "chat 0" in _labels(AUTH, "conversations", "chat 0")
        with CaptureQueriesContext(connection) as ran:
            assert tool_calls(agent_run(asked, thread="t-run")) == ["read_conversation"]
        for query in (*searched, *ran):
            assert _bounded(query["sql"]), query["sql"]
        return len(searched), len(ran)

    _store(demo, 1)
    # Sent once before counting: sending a stored prompt again saves the thread once more.
    agent_run(asked, thread="t-run")
    few = reads()
    _store(demo, 40, start=1)

    assert reads() == few


def test_the_model_gets_the_person_and_the_conversation_a_message_mentions(
    users: tuple[Any, Any],
) -> None:
    _, member = users
    agent_run("what is on the board?", thread="t-earlier")

    events = agent_run(
        _mentioning(
            "who is @member, and what did we say in #what is on the board?",
            _person(member),
            _conversation("t-earlier", "what is on the board?"),
        )
    )

    assert [(call.name, call.arguments) for call in calls(events)] == [
        ("read_conversation", {"conversation_id": "t-earlier"})
    ], "the id came from what the server told the model"
    assert "@member is member, member of Demo Co; username member." in text(events)
    assert 'In "what is on the board?" this was said' in text(events)
    assert "Staff standup" in text(events), "and the tool read what was said there"


def test_another_user_s_conversation_in_a_forged_message_is_refused(
    users: tuple[Any, Any],
) -> None:
    """In one wording with an id that names nothing, so neither says which it was."""
    agent_run("what is on the board?", thread="t-member", auth=MEMBER_AUTH)

    answers = [
        agent_run(_mentioning("what was said in #week?", _conversation(thread, "week")))
        for thread in ("t-member", "t-nothing")
    ]

    assert [tool_calls(events) for events in answers] == [[], []]
    assert text(answers[0]) == text(answers[1])
    assert REFUSED in text(answers[0]) and "what is on the board" not in text(answers[0])


def test_the_tool_reads_the_caller_s_own_conversation_only(
    users: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model may pass any id, so the tool checks the owner whatever the mention said."""
    agent_run("what is on the board?", thread="t-member", auth=MEMBER_AUTH)

    async def resolves_anything(request: Any, refs: Any) -> dict[tuple[str, str], str]:
        return {(ref.kind, ref.id): "week" for ref in refs}

    believing = replace(conversations, resolve=resolves_anything)
    monkeypatch.setattr(agent._view, "_mentions", (believing,))
    asked = _mentioning("what was said in #week?", _conversation("t-member", "week"))

    refused = agent_run(asked)
    assert tool_calls(refused) == ["read_conversation"]
    assert "not found" in results(refused) and "Lab supplies" not in results(refused)
    assert "Lab supplies" in results(agent_run(asked, auth=MEMBER_AUTH))


def test_a_conversation_is_read_as_its_words_without_what_the_tools_returned(
    users: tuple[Any, Any],
) -> None:
    raw = results(agent_run("what is on the board?", thread="t-earlier"))
    assert raw

    asked = _mentioning("what was said in #week?", _conversation("t-earlier", "week"))
    said = text(agent_run(asked))

    assert "User: what is on the board?" in said and "Assistant: " in said
    assert raw not in said and "None:" not in said


def test_a_long_conversation_is_read_from_its_end(users: tuple[Any, Any]) -> None:
    agent_run(f"first words {'x' * 9_000} last words", thread="t-long")

    asked = _mentioning("what was said in #week?", _conversation("t-long", "week"))
    read = results(agent_run(asked))

    assert "(earlier turns cut)" in read and "last words" in read
    assert "first words" not in read and len(read) < 8_200


def test_a_person_is_found_by_either_name_and_told_with_their_role(
    users: tuple[Any, Any],
) -> None:
    demo, _ = users
    get_user_model().objects.filter(pk=demo.pk).update(first_name="Ada", last_name="Byron")

    assert _labels(AUTH, "people", "ada") == ["Ada Byron"]
    assert _labels(AUTH, "people", "byr") == ["Ada Byron"]
    roles = {row["label"]: row["description"] for row in _get(AUTH, trigger="people")}
    assert roles == {"Ada Byron": "admin", "member": "member"}
    events = agent_run(_mentioning("who is @demo?", _person(demo)))
    assert "Ada Byron, admin of Demo Co; username demo" in text(events)


@pytest.mark.parametrize(
    "said", ["what is on the board for @member?", "what is on the board, as in #who is busy?"]
)
def test_a_mention_alone_does_not_change_what_was_asked(
    users: tuple[Any, Any], said: str
) -> None:
    """The second asks about the board; only the conversation's title says who is."""
    _, member = users
    agent_run("who is busy?", thread="t-busy")
    refs = [_person(member), _conversation("t-busy", "who is busy?")]

    events = agent_run(_mentioning(said, *(ref for ref in refs if ref["label"] in said)))

    assert tool_calls(events) == ["list_events"]


@pytest.mark.parametrize("claimed", ["outsider", "9" * 18, "9" * 30, "²", "-1", "x"])
def test_a_person_the_caller_may_not_see_is_refused_beside_one_they_may(
    users: tuple[Any, Any], claimed: str
) -> None:
    """Beside one, since an id that made the query raise would refuse them all."""
    _, member = users
    if claimed == "outsider":
        claimed = str(get_user_model().objects.get(username="outsider").pk)

    events = agent_run(
        _mentioning(
            "who is @boss, and who is @member?",
            {"id": claimed, "kind": "person", "label": "boss"},
            _person(member),
        )
    )

    assert "@member is member, member of Demo Co" in text(events)
    assert f"{REFUSED} @boss, or you may not see it." in text(events)


def test_a_person_who_left_is_refused_in_the_next_run(users: tuple[Any, Any]) -> None:
    _, member = users
    asked = _mentioning("who is @member?", _person(member))
    assert "Demo Co" in text(agent_run(asked))

    get_user_model().objects.filter(pk=member.pk).update(is_active=False)

    assert REFUSED in text(agent_run(asked))
    assert _labels(AUTH, "people") == ["demo"]


def test_a_mention_is_not_asked_about_in_a_later_turn(users: tuple[Any, Any]) -> None:
    """The block lists every mention of the conversation, so the words decide."""
    _, member = users

    events = agent_run(
        _mentioning("who is @member?", _person(member)), "what is on the board? say it all"
    )

    assert tool_calls(events) == ["list_events"]


def test_the_people_are_the_customer_s_and_the_conversations_the_staff_member_s(
    users: tuple[Any, Any],
) -> None:
    demo, member = users
    outsider = get_user_model().objects.get(username="outsider")
    agent_run("what is on the board?", thread="t-demo")
    switch(demo, outsider)

    assert _labels(AUTH, "people") == ["outsider"]
    assert _labels(AUTH, "conversations") == ["what is on the board?"]
    events = agent_run(
        _mentioning(
            "who is @outsider, who is @member, and what was said in #what is on the board?",
            _person(outsider),
            _person(member),
            _conversation("t-demo", "what is on the board?"),
        )
    )
    assert "outsider, member of Other Co" in text(events)
    assert f"{REFUSED} @member" in text(events)
    assert "Staff standup" in results(events), "the thread is read as the staff member"

    signed_in(demo).post("/support/stop/")
    assert _labels(AUTH, "people") == ["demo", "member"]


def test_a_withdrawn_policy_offers_and_resolves_nobody(users: tuple[Any, Any]) -> None:
    """Nothing falls back to the staff member's own colleagues."""
    demo, member = users
    switch(demo, member)
    asked = _mentioning("who is @member?", _person(member))
    assert "Demo Co" in text(agent_run(asked))

    get_user_model().objects.filter(pk=member.pk).update(is_staff=True)

    assert Impersonation.objects.filter(actor=demo).exists()
    assert _labels(AUTH, "people") == []
    assert REFUSED in text(agent_run(asked))


def test_a_customer_who_left_offers_and_resolves_nobody(users: tuple[Any, Any]) -> None:
    demo, member = users
    switch(demo, member)

    get_user_model().objects.filter(pk=member.pk).update(is_active=False)

    assert _labels(AUTH, "people") == []


def test_a_run_with_no_sign_in_finds_its_own_person_s_colleagues(
    users: tuple[Any, Any],
) -> None:
    """A headless run's request has a user and was never through the mount's `get_user`."""
    demo, member = users
    request = RequestFactory().get("/")
    request.user = demo
    ref = MentionRef(id=str(member.pk), kind="person", label="member", text="@member")

    assert list(people_source.resolve(request, [ref])) == [("person", str(member.pk))]


def _get(auth: dict[str, str], **query: str) -> list[dict[str, Any]]:
    response = Client(headers=auth).get("/agent/mentions/", query)
    assert response.status_code == 200, response.content[:300]
    return json.loads(response.content)


def _labels(auth: dict[str, str], trigger: str, query: str = "", **more: str) -> list[str]:
    return [row["label"] for row in _get(auth, trigger=trigger, q=query, **more)]


def _store(owner: Any, count: int, *, start: int = 0) -> None:
    StoredConversation.objects.bulk_create(
        StoredConversation(owner_id=str(owner.pk), thread_id=f"board:t-{n}", title=f"chat {n}")
        for n in range(start, start + count)
    )


def _bounded(sql: str) -> bool:
    """Whether a read of the conversations names its threads or has a limit."""
    table = StoredConversation._meta.db_table
    if not sql.startswith("SELECT") or f'FROM "{table}"' not in sql:
        return True
    return " LIMIT " in sql or f'"{table}"."thread_id" ' in sql.partition(" WHERE ")[2]


def _person(user: Any) -> dict[str, str]:
    return {"id": str(user.pk), "kind": "person", "label": user.username}


def _conversation(thread: str, title: str) -> dict[str, str]:
    return {"id": thread, "kind": "conversation", "label": title}


def _mentioning(said: str, *refs: dict[str, str]) -> dict[str, Any]:
    """A user turn as the composer sends it: each reference beside its text in the message."""
    marks = {"person": "@", "conversation": "#"}
    named = [{**ref, "text": f"{marks[ref['kind']]}{ref['label']}"} for ref in refs]
    return {**user_message(said), "metadata": {"mentions": named}}
