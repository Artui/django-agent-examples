from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import AsyncClient

from agent.admin_server import agent
from board.models import Event, Organisation, Skill
from tests.people import agent_run, results, signed_in
from tests.test_admin_surface import ADMIN_TOOLS
from tests.wire import answered, calls, text, tool_calls, transcript, user_message

pytestmark = pytest.mark.django_db(transaction=True)

READ = "get_model_instance"
REFUSED = "or you may not see it"
# What the menu's label and the server's line both use to separate their parts.
AWKWARD = "Go/no-go (part 2), final: ship, named v1"


@pytest.fixture
def board() -> tuple[Any, Event, Skill]:
    """The superuser the demo signs in, one of their events, and a skill of the company's."""
    demo = get_user_model().objects.create(username="demo", is_staff=True, is_superuser=True)
    event = Event.objects.create(
        owner=demo, title="Retro", room="Basalt", day="2026-08-14", start_hour=16
    )
    skill = Skill.objects.create(
        organisation=Organisation.objects.create(name="Demo Co"),
        name="meeting-brief",
        description="Brief me before a meeting",
        body="Three short lines",
    )
    return demo, event, skill


def test_the_sidebar_is_given_the_menu(board: tuple[Any, Event, Skill]) -> None:
    demo, _, _ = board

    page = signed_in(demo).get("/admin/board/event/").content.decode()

    assert 'data-mentions-url="/admin-agent/mentions/"' in page
    assert [(one["name"], one["trigger"]) for one in _menu(demo)] == [("records", "@")]


def test_the_menu_offers_the_records_of_both_models_by_what_the_admin_searches(
    board: tuple[Any, Event, Skill],
) -> None:
    demo, event, skill = board

    assert _offered(demo) == [("board.event", str(event.pk)), ("board.skill", str(skill.pk))]
    assert _offered(demo, "basalt") == [("board.event", str(event.pk))]
    assert _offered(demo, "brief") == [("board.skill", str(skill.pk))]


def test_the_menu_leaves_out_a_model_the_person_may_not_view(
    board: tuple[Any, Event, Skill],
) -> None:
    """Each of two people sees what the other does not, so neither menu is empty by accident."""
    _, _, skill = board
    sees_events, sees_skills = _staff("ada", "view_event"), _staff("bob", "view_skill")
    ada_s = Event.objects.create(owner=sees_events, title="Lab")
    Event.objects.create(owner=sees_skills, title="Bench")

    assert _offered(sees_events) == [("board.event", str(ada_s.pk))]
    assert _offered(sees_skills) == [("board.skill", str(skill.pk))]
    assert _offered(_staff("cyd")) == []


def test_the_menu_offers_staff_their_own_events_only(board: tuple[Any, Event, Skill]) -> None:
    demo, event, _ = board
    ada = _staff("ada", "view_event")
    own = Event.objects.create(owner=ada, title="Retro prep")

    assert _offered(ada, "retro") == [("board.event", str(own.pk))]
    assert {pk for _, pk in _offered(demo, "retro")} == {str(event.pk), str(own.pk)}


@pytest.mark.parametrize(
    "asked",
    [
        "tell me about {}",
        "tell me about {} in the admin",
        "what room is {} in?",
        "how many hours is {}?",
        "{}",
    ],
)
def test_a_question_about_a_record_is_answered_from_its_fields(
    board: tuple[Any, Event, Skill], asked: str
) -> None:
    demo, event, _ = board

    events = _run(demo, _mentioning(asked, event))

    assert [(call.name, call.arguments) for call in calls(events)] == [
        (READ, {"app_label": "board", "model": "event", "pk": str(event.pk)})
    ]
    assert "Retro on 2026-08-14 at 16:00" in text(events)
    assert "room: Basalt" in text(events), "which only the tool said"


def test_every_record_a_message_mentions_is_read(board: tuple[Any, Event, Skill]) -> None:
    demo, event, skill = board

    events = _run(demo, _mentioning("compare {} and {}", event, skill))

    assert tool_calls(events) == [READ, READ]
    assert "room: Basalt" in text(events) and "body: Three short lines" in text(events)


@pytest.mark.parametrize("title", [AWKWARD, "How many open events to list", "Planner models"])
def test_a_record_s_own_name_does_not_change_what_was_asked(
    board: tuple[Any, Event, Skill], title: str
) -> None:
    demo, _, _ = board
    event = Event.objects.create(owner=demo, title=title, room="Aurora")

    events = _run(demo, _mentioning("what is {}?", event))

    assert tool_calls(events) == [READ]
    assert f"{title} (backlog)" in text(events) and "room: Aurora" in text(events)


@pytest.mark.parametrize("asked", ["what room is it in?", "and when is that event?"])
def test_a_later_turn_after_a_reload_is_about_the_same_record(
    board: tuple[Any, Event, Skill], asked: str
) -> None:
    """The browser posts back what the server stored, so the mention has to be kept with it."""
    demo, event, skill = board
    first = _mentioning("tell me about {}", skill)
    second = _mentioning("tell me about {}", event)
    said = _run(demo, first)
    _run(demo, first, *transcript(said), second)
    Event.objects.filter(pk=event.pk).update(title="Sprint retro", room="Cobalt")

    events = _run(demo, *_stored(demo), user_message(asked))

    assert [call.arguments["pk"] for call in calls(events)] == [str(event.pk)]
    assert calls(events)[0].arguments["model"] == "event"
    assert "Sprint retro on 2026-08-14" in text(events), "named as it is now"
    assert "room: Cobalt" in text(events)


def test_a_later_turn_is_refused_once_the_person_may_not_view_the_record(
    board: tuple[Any, Event, Skill],
) -> None:
    ada = _staff("ada", "view_event")
    own = Event.objects.create(owner=ada, title="Lab", room="Cobalt")
    assert "room: Cobalt" in text(_run(ada, _mentioning("tell me about {}", own)))

    ada.user_permissions.clear()
    events = _run(ada, *_stored(ada), user_message("what room is it in?"))

    assert tool_calls(events) == []
    assert REFUSED in text(events) and "Cobalt" not in text(events)


def test_an_id_the_person_may_not_view_is_refused_as_one_that_does_not_exist(
    board: tuple[Any, Event, Skill],
) -> None:
    """Three ids in one wording: another person's event, a model with no permission, and no row."""
    demo, event, skill = board
    ada = _staff("ada", "view_event")
    asked = "tell me about @this"
    claims = [("board.event", event.pk), ("board.skill", skill.pk), ("board.event", 10**6)]

    answers = [_run(ada, _claiming(asked, "@this", kind, pk)) for kind, pk in claims]

    assert [tool_calls(events) for events in answers] == [[], [], []]
    assert {text(events) for events in answers} == {
        "I could not find @this, or you may not see it."
    }
    for kind, pk in claims[:2]:
        assert tool_calls(_run(demo, _claiming(asked, "@this", kind, pk))) == [READ]


def test_the_tool_refuses_too_when_the_mention_was_believed(
    board: tuple[Any, Event, Skill], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The model may pass any id, so the read checks the person again."""
    _, event, skill = board
    ada = _staff("ada", "view_event")
    [records] = agent._view._mentions
    believing = replace(
        records,
        resolve=lambda request, refs: {(ref.kind, ref.id): f"x, named {ref.text}" for ref in refs},
    )
    monkeypatch.setattr(agent._view, "_mentions", (believing,))

    not_hers, no_permission = [
        _run(ada, _mentioning("tell me about {}", record)) for record in (event, skill)
    ]

    assert tool_calls(not_hers) == tool_calls(no_permission) == [READ]
    assert "I could not read" in text(not_hers)
    assert text(no_permission) == "" and "Three short" not in results(no_permission)


def test_a_mentioned_record_is_opened_by_its_id(board: tuple[Any, Event, Skill]) -> None:
    demo, _, skill = board

    asked = _mentioning("open {}", skill)
    events = _run(demo, asked)

    assert [(call.name, call.arguments) for call in calls(events)] == [
        ("open_changeform", {"app_label": "board", "model": "skill", "pk": str(skill.pk)})
    ]
    landed = {"url": f"/admin/board/skill/{skill.pk}/change/"}
    assert f"Opened {landed['url']}." in text(_run(demo, *answered([asked], events, landed)))


@pytest.mark.parametrize("later", [False, True])
def test_a_mentioned_event_is_renamed_by_its_id(
    board: tuple[Any, Event, Skill], later: bool
) -> None:
    """Two are called Retro, and a search by title would find the other one first."""
    demo, _, _ = board
    second = Event.objects.create(owner=demo, title="Retro", day="2026-08-21", start_hour=16)
    said = [_mentioning("rename {} to Sprint retro", second)]
    if later:
        said = [_mentioning("tell me about {}", second), user_message("rename it to Sprint retro")]

    events = _run(demo, *said)

    assert tool_calls(events) == ["query_model", "open_changeform"]
    assert calls(events)[1].arguments["pk"] == second.pk


def test_a_rename_that_names_another_event_leaves_the_mentioned_one(
    board: tuple[Any, Event, Skill],
) -> None:
    """The new title holds an "it", which is not the event to rename."""
    demo, event, _ = board
    lab = Event.objects.create(owner=demo, title="Lab")

    said = [_mentioning("tell me about {}", event), user_message("rename Lab to Do it again")]

    assert calls(_run(demo, *said))[1].arguments["pk"] == lab.pk


def test_it_with_nothing_mentioned_is_a_title_as_before(board: tuple[Any, Event, Skill]) -> None:
    demo, _, _ = board
    kit = Event.objects.create(owner=demo, title="Order the kit")

    events = _run(demo, user_message("rename it to Order the parts"))

    assert calls(events)[1].arguments["pk"] == kit.pk


@pytest.mark.parametrize(
    ("said", "tools"), [("hello", []), ("list everything", ["open_changelist"])]
)
def test_words_that_do_not_point_back_are_not_about_an_earlier_mention(
    board: tuple[Any, Event, Skill], said: str, tools: list[str]
) -> None:
    demo, event, _ = board

    events = _run(demo, _mentioning("tell me about {}", event), user_message(said))

    assert tool_calls(events) == tools


def test_a_skill_is_not_renamed_as_an_event(board: tuple[Any, Event, Skill]) -> None:
    """The two tables have ids of their own, so its id may be an event's as well."""
    demo, _, skill = board

    events = _run(demo, _mentioning("rename {} to Briefing", skill))

    assert tool_calls(events) == [] and "rename an event only" in text(events)


@pytest.mark.parametrize("asked", ["open @this", "rename @this to Mine"])
def test_a_refused_record_is_neither_opened_nor_renamed(
    board: tuple[Any, Event, Skill], asked: str
) -> None:
    _, event, _ = board
    ada = _staff("ada", "view_event", "change_event")

    events = _run(ada, _claiming(asked, "@this", "board.event", event.pk))

    assert tool_calls(events) == [] and REFUSED in text(events)


@pytest.mark.parametrize("mentioned", [False, True])
@pytest.mark.parametrize(
    ("said", "tool"),
    [
        ("open the events list", "open_changelist"),
        ("how many events are there?", "count_model"),
        ("rename Retro to Sprint retro", "query_model"),
        ("what is registered in the admin?", "list_admin_models"),
        ("ask the planner when Friday is free", "delegate_task"),
    ],
)
def test_the_prompts_the_help_lists_answer_as_they_did(
    board: tuple[Any, Event, Skill], said: str, tool: str, mentioned: bool
) -> None:
    """With a mention in the conversation too, since the server lists it in every later run."""
    demo, _, skill = board
    earlier = [_mentioning("tell me about {}", skill)] if mentioned else []

    assert tool_calls(_run(demo, *earlier, user_message(said)))[0] == tool


@pytest.mark.parametrize(
    ("said", "tool"),
    [
        ("open the events list, I mean the one with {}", "open_changelist"),
        ("how many events are there beside {}?", "count_model"),
        ("what is registered in the admin beside {}?", "list_admin_models"),
        ("ask the planner when Friday is free for {}", "delegate_task"),
    ],
)
def test_the_same_prompts_answer_so_with_a_mention_in_them(
    board: tuple[Any, Event, Skill], said: str, tool: str
) -> None:
    demo, event, _ = board

    assert tool_calls(_run(demo, _mentioning(said, event)))[0] == tool


@pytest.mark.parametrize(
    ("said", "tool"),
    [
        ("what can you do in this admin?", "list_admin_models"),
        ("how many are there in this admin?", "count_model"),
        ("list everything that is in the admin", "list_admin_models"),
        ("open the changelist, I want more", "open_changelist"),
        ("how many more?", "count_model"),
        ("what is this page?", "list_admin_models"),
        ("show me this week", "open_changelist"),
        ("what is it that I can do in this admin?", "list_admin_models"),
        ("open the changelist for it", "open_changelist"),
    ],
)
def test_an_earlier_mention_does_not_take_over_a_prompt_about_something_else(
    board: tuple[Any, Event, Skill], said: str, tool: str
) -> None:
    demo, event, _ = board

    alone = _run(demo, user_message(said))
    after = _run(demo, _mentioning("tell me about {}", event), user_message(said))

    assert tool_calls(alone)[0] == tool
    assert [(call.name, call.arguments) for call in calls(after)] == [
        (call.name, call.arguments) for call in calls(alone)
    ]


@pytest.mark.parametrize(
    ("said", "tool"),
    [
        ("how long is it?", READ),
        ("what is its room?", READ),
        ("tell me about this", READ),
        ("tell me about this, please", READ),
        ("what about this ?", READ),
        ("is that event booked?", READ),
        ("is that record booked?", READ),
        ("and that one?", READ),
        ("what room is that in?", READ),
        ("what day is that on?", READ),
        ("what time is that at?", READ),
        ("what is that about?", READ),
        ("open it", "open_changeform"),
        ("open that event", "open_changeform"),
        ("open the event this", "open_changeform"),
        ("open it in the admin", "open_changeform"),
        ("tell me about it in this admin", READ),
        ("rename it to Sprint retro", "query_model"),
        ("rename this to Sprint retro", "query_model"),
    ],
)
def test_words_that_point_back_are_about_the_earlier_mention(
    board: tuple[Any, Event, Skill], said: str, tool: str
) -> None:
    demo, event, _ = board

    events = _run(demo, _mentioning("tell me about {}", event), user_message(said))

    assert tool_calls(events)[0] == tool
    if tool == "query_model":
        assert calls(events)[1].arguments["pk"] == event.pk
    else:
        assert calls(events)[0].arguments["pk"] == str(event.pk)


@pytest.mark.parametrize("said", ["what is that skill?", "open that skill", "go to that skill"])
def test_an_earlier_skill_is_pointed_back_to_by_its_noun(
    board: tuple[Any, Event, Skill], said: str
) -> None:
    demo, _, skill = board

    events = _run(demo, _mentioning("tell me about {}", skill), user_message(said))

    assert [call.arguments["pk"] for call in calls(events)] == [str(skill.pk)]


@pytest.mark.parametrize(
    "asked", ["open the event {}", "open event {}", "open this {}", "show me the event {}"]
)
def test_an_event_named_with_its_noun_is_opened(
    board: tuple[Any, Event, Skill], asked: str
) -> None:
    demo, event, _ = board

    assert tool_calls(_run(demo, _mentioning(asked, event))) == ["open_changeform"]


@pytest.mark.parametrize("asked", ["open the skill {}", "open skill {}"])
def test_a_skill_named_with_its_noun_is_opened(
    board: tuple[Any, Event, Skill], asked: str
) -> None:
    demo, _, skill = board

    events = _run(demo, _mentioning(asked, skill))

    assert [(call.name, call.arguments["model"]) for call in calls(events)] == [
        ("open_changeform", "skill")
    ]


def test_this_week_beside_a_mention_does_not_open_its_form(
    board: tuple[Any, Event, Skill],
) -> None:
    demo, event, _ = board

    assert tool_calls(_run(demo, _mentioning("show me this week of {}", event))) == [READ]


@pytest.mark.parametrize(
    ("asked", "title"),
    [
        ("rename {0} to Sprint retro", "Sprint retro"),
        ("rename Lab to {0} v2", "{0} v2"),
        ('rename Lab to "{0}"', "{0}"),
        ("rename {0} to Notes on {0}", "Notes on {0}"),
        ("rename {0} to Notes on {1}", "Notes on {1}"),
        ("rename Lab to Do it with {0}", "Do it with {0}"),
    ],
)
def test_the_new_title_is_typed_with_each_mention_s_own_words(
    board: tuple[Any, Event, Skill], asked: str, title: str
) -> None:
    demo, event, _ = board
    other = Event.objects.create(owner=demo, title="Lab")
    message = _mentioning(asked, *[one for n, one in enumerate((event, other)) if f"{{{n}}}" in asked])

    opened, typed = _renaming(demo, message)

    assert calls(opened)[1].arguments["pk"] == (other if "Lab" in asked else event).pk
    assert typed == title.format(event, other)


def test_a_mention_that_holds_to_is_still_the_old_name(board: tuple[Any, Event, Skill]) -> None:
    demo, _, _ = board
    notes = Event.objects.create(owner=demo, title="Notes to self")

    opened, typed = _renaming(demo, _mentioning("rename {} to Journal", notes))

    assert calls(opened)[1].arguments["pk"] == notes.pk and typed == "Journal"


def test_it_is_the_earlier_mention_when_the_new_title_holds_another(
    board: tuple[Any, Event, Skill],
) -> None:
    demo, event, _ = board
    lab = Event.objects.create(owner=demo, title="Lab")

    opened, typed = _renaming(
        demo,
        _mentioning("tell me about {}", lab),
        _mentioning("rename it to {} v2", event),
    )

    assert calls(opened)[1].arguments["pk"] == lab.pk
    assert typed == f"{event} v2"


@pytest.mark.parametrize("before", [[], ["Lab"], ["Retro", "Lab"]])
def test_it_is_the_newest_earlier_mention_when_the_new_title_holds_that_one_too(
    board: tuple[Any, Event, Skill], before: list[str]
) -> None:
    """Beside an event that a search for the word "it" finds, and whichever was mentioned first."""
    demo, event, _ = board
    Event.objects.create(owner=demo, title="Audit", day="2026-08-01", start_hour=9)
    named = {"Retro": event, "Lab": Event.objects.create(owner=demo, title="Lab")}

    opened, typed = _renaming(
        demo,
        *(_mentioning("tell me about {}", named[one]) for one in before),
        _mentioning("tell me about {}", event),
        _mentioning("rename it to {} v2", event),
    )

    assert calls(opened)[1].arguments["pk"] == event.pk
    assert typed == f"{event} v2"


def test_it_is_a_record_mentioned_again_and_not_the_one_mentioned_between(
    board: tuple[Any, Event, Skill],
) -> None:
    demo, event, skill = board

    events = _run(
        demo,
        _mentioning("tell me about {}", event),
        _mentioning("tell me about {}", skill),
        _mentioning("tell me about {}", event),
        user_message("open it"),
    )

    assert [call.arguments["pk"] for call in calls(events)] == [str(event.pk)]


# --- helpers -------------------------------------------------------------------


def _renaming(user: Any, *messages: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """A rename as far as the typing: the run that opens the form, and what is typed there."""
    opened = _run(user, *messages)
    assert tool_calls(opened) == ["query_model", "open_changeform"]
    events = _run(user, *answered(list(messages), opened, {"url": "/admin/board/event/1/change/"}))
    [typed] = calls(events)
    assert (typed.name, typed.arguments["field_name"]) == ("fill_field", "title")
    return opened, typed.arguments["value"]


def _staff(username: str, *permissions: str) -> Any:
    """A staff member who is no superuser, with these permissions of the board's and no other."""
    user = get_user_model().objects.create(username=username, is_staff=True)
    user.user_permissions.set(
        Permission.objects.filter(content_type__app_label="board", codename__in=permissions)
    )
    return user


def _menu(user: Any, **query: str) -> list[dict[str, Any]]:
    response = signed_in(user).get("/admin-agent/mentions/", query)
    assert response.status_code == 200, response.content[:300]
    rows: list[dict[str, Any]] = json.loads(response.content)
    return rows


def _offered(user: Any, query: str = "") -> list[tuple[str, str]]:
    return [(row["kind"], row["id"]) for row in _menu(user, trigger="records", q=query)]


def _mentioning(said: str, *records: Any) -> dict[str, Any]:
    """A user turn as the composer sends it, each `{}` one record under the menu's own label."""
    marks = [f"@{record}" for record in records]
    message = user_message(said.format(*marks))
    refs = [
        {"id": str(one.pk), "kind": one._meta.label_lower, "label": str(one), "text": mark}
        for one, mark in zip(records, marks, strict=True)
    ]
    return {**message, "metadata": {"mentions": refs}}


def _claiming(said: str, mark: str, kind: str, pk: int) -> dict[str, Any]:
    ref = {"id": str(pk), "kind": kind, "label": mark[1:], "text": mark}
    return {**user_message(said), "metadata": {"mentions": [ref]}}


def _run(user: Any, *messages: dict[str, Any]) -> list[dict[str, Any]]:
    """One run of the sidebar's, under the person's own session."""
    client = AsyncClient()
    client.force_login(user)
    return agent_run(
        *messages,
        path="/admin-agent/",
        client=client,
        auth={},
        tools=ADMIN_TOOLS,
        thread="t-admin",
    )


def _stored(user: Any) -> list[dict[str, Any]]:
    """The conversation as a reloaded page reads it back."""
    response = signed_in(user).get("/admin-agent/threads/t-admin/")
    assert response.status_code == 200, response.content[:300]
    messages: list[dict[str, Any]] = response.json()["messages"]
    return messages
