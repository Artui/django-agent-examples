from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ag_ui.core import AssistantMessage, ToolMessage
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory
from django_ag_ui import A2UI_SCHEMA_CONTEXT_DESCRIPTION
from django_spec_agents import AgentDeps
from pydantic_ai import ModelRetry
from rest_framework.authtoken.models import Token

from agent import surfaces
from agent.staff_reads import _staff_request, query_model
from agent.stored_surfaces import BOARD_CATALOG_ID, StoredSurfaces
from board.models import Event
from tests.connectors_server import free_port, rooms_server
from tests.test_connector_views import (  # noqa: F401
    _add_facilities,
    _approve_with_views,
    issuer,
    seeded,
)
from tests.test_connectors_oauth import _browser, sign_in
from tests.test_guides import instructions  # noqa: F401
from tests.wire import (
    AUTH,
    answered,
    approve,
    calls,
    run,
    text,
    tool_calls,
    transcript,
    user_message,
)

REPO = Path(__file__).resolve().parents[2]
# What the React app posts, captured from a run it sent.
CATALOG = json.loads((Path(__file__).parent / "fixtures" / "react_a2ui_catalog.json").read_text())
POSTED = [
    {
        "description": A2UI_SCHEMA_CONTEXT_DESCRIPTION,
        "value": json.dumps(CATALOG, separators=(",", ":")),
    }
]


@pytest.fixture
def board(db: Any) -> Any:
    user = get_user_model().objects.create(username="demo", is_staff=True, is_superuser=True)
    Token.objects.create(user=user, key="demo-token-not-a-secret")
    for title, day, hour, length, room in [
        ("Standup", "2026-08-10", 9, 1, "Aurora"),
        ("Planning", "2026-08-11", 10, 2, "Basalt"),
        ("Workshop", "2026-08-11", 13, 3, "Aurora"),
    ]:
        Event.objects.create(
            owner=user, title=title, day=day, start_hour=hour, duration_hours=length, room=room
        )
    Event.objects.create(owner=user, title="Write the release notes", position=0)
    return user


def _drawn(events: list[dict[str, Any]]) -> tuple[dict[str, Any], list[Any], dict[str, Any]]:
    """The one surface a run painted: its `createSurface`, its components and its data."""
    (activity,) = [event for event in events if event.get("type") == "ACTIVITY_SNAPSHOT"]
    assert activity["activityType"] == "a2ui-surface"
    created, updated, filled = activity["content"]["a2ui_operations"]
    assert {created["version"], updated["version"], filled["version"]} == {"1.0"}
    return (
        created["createSurface"],
        updated["updateComponents"]["components"],
        filled["updateDataModel"]["value"],
    )


def _paths(value: Any) -> list[str]:
    """Every data path a component reads, those inside a `formatString` template included."""
    if isinstance(value, list):
        return [path for item in value for path in _paths(item)]
    if not isinstance(value, dict):
        return []
    if "@path" in value:
        return [value["@path"]]
    if value.get("@call") == "formatString":
        template = value["args"]["value"]
        return [piece.split("}")[0] for piece in template.split("${")[1:]]
    return [path for item in value.values() for path in _paths(item)]


def _assert_bound(components: list[Any], data: dict[str, Any]) -> None:
    """The validator does not resolve 1.0 paths, so a wrong one would be painted as a blank."""
    (bar,) = [component for component in components if component["component"] == "LoadBar"]
    assert {"@path"} == set(bar["value"]) == set(bar["max"])
    assert data["rows"], "an empty surface would pass every check below"
    for path in _paths(components):
        if path.startswith("/"):
            assert path[1:] in data, path
        else:
            assert all(path in row for row in data["rows"]), path


@pytest.mark.parametrize(
    ("asked", "tool", "rows", "most"),
    [
        (
            "draw the hours booked per room",
            "list_events",
            [{"room": "Aurora", "hours": 4}, {"room": "Basalt", "hours": 2}],
            4,
        ),
        (
            "draw my week",
            "week_overview",
            [{"day": "2026-08-10", "events": 1}, {"day": "2026-08-11", "events": 2}],
            2,
        ),
        (
            "draw the longest bookings",
            "query_model",
            [
                {"title": "Workshop", "duration_hours": 3},
                {"title": "Planning", "duration_hours": 2},
                {"title": "Standup", "duration_hours": 1},
            ],
            3,
        ),
    ],
)
@pytest.mark.django_db(transaction=True)
def test_a_surface_is_drawn_from_a_tool_s_rows_with_the_host_component(
    board: Any, asked: str, tool: str, rows: list[Any], most: int
) -> None:
    events = async_to_sync(partial(run, context=POSTED))(user_message(asked))

    assert tool_calls(events) == [tool, "render_a2ui"]
    surface, components, data = _drawn(events)
    assert surface["catalogId"] == CATALOG["catalogId"]
    shown = [{key: row[key] for key in row if key != "id"} for row in data["rows"]]
    assert (shown, data["most"]) == (rows, most)
    _assert_bound(components, data)


@pytest.mark.django_db(transaction=True)
def test_each_of_the_longest_bookings_has_a_button_that_names_its_own_event(board: Any) -> None:
    events = async_to_sync(partial(run, context=POSTED))(user_message("draw the longest bookings"))

    _, components, data = _drawn(events)
    ids = {event.pk: event.title for event in Event.objects.filter(day__isnull=False)}
    assert {row["id"]: row["title"] for row in data["rows"]} == ids
    by_id = {component["id"]: component for component in components}
    assert by_id["bars"]["children"]["componentId"] == "booking"
    assert "to-backlog" in by_id["booking"]["children"]
    button = by_id["to-backlog"]
    assert by_id[button["child"]]["text"] == "To backlog"
    event = {"name": "send_to_backlog", "context": {"event_id": {"@path": "id"}}}
    assert button["action"] == {"event": event}


@pytest.mark.django_db(transaction=True)
def test_what_is_on_screen_is_drawn_from_the_page_s_own_answer(board: Any) -> None:
    tools = [{"name": "read_board", "description": "The board.", "parameters": {"type": "object"}}]
    drive = async_to_sync(partial(run, context=POSTED, tools=tools))
    asked = user_message("draw what is on my screen")
    page = {"view": "week", "filter": "Basalt", "selection": 3, "scheduled": 2, "backlog": 5}

    events = drive(*answered([asked], drive(asked), page))

    _, components, data = _drawn(events)
    assert data == {"scheduled": 2, "backlog": 5, "most": 5, "filter": "Basalt"}
    bars = [component for component in components if component["component"] == "LoadBar"]
    assert [bar["value"] for bar in bars] == [{"@path": "/scheduled"}, {"@path": "/backlog"}]
    read = {path[1:] for path in _paths(components)}
    assert read == data.keys(), "each value is shown, and nothing is read that is not there"


def test_a_connector_s_rooms_are_drawn_once_the_call_is_allowed(issuer: Any) -> None:  # noqa: F811
    notes_origin, _ = issuer
    asked = user_message("draw the facilities rooms")
    with rooms_server(notes_origin, free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _approve_with_views(connector)
        undrawn = async_to_sync(run)(asked)
        deferred = async_to_sync(partial(run, context=POSTED))(asked)
        settled = async_to_sync(partial(run, context=POSTED))(
            asked, *transcript(deferred), resume=approve(deferred)
        )

    (listed,) = tool_calls(undrawn)
    assert listed.endswith("__show_rooms"), "a page with no catalog still gets the rooms, in words"
    painted = [
        event for event in settled if event.get("activityType") in (None, "a2ui-surface")
    ]
    _, components, data = _drawn(painted)
    assert [row["name"] for row in data["rows"]] == ["Basalt", "Granite", "Slate"]
    _assert_bound(components, data)


@pytest.mark.django_db(transaction=True)
def test_a_reopened_thread_holds_the_surface_exactly_as_it_was_pushed(board: Any) -> None:
    events = async_to_sync(partial(run, context=POSTED))(user_message("draw my week"))
    (pushed,) = [event for event in events if event.get("type") == "ACTIVITY_SNAPSHOT"]

    stored = Client(headers=AUTH).get("/agent/threads/thread-test/").json()["messages"]

    roles = [message["role"] for message in stored]
    assert roles == ["user", "assistant", "tool", "assistant", "tool", "activity", "assistant"]
    (kept,) = [message for message in stored if message["role"] == "activity"]
    assert (kept["id"], kept["activityType"]) == (pushed["messageId"], pushed["activityType"])
    assert kept["content"] == pushed["content"]


@pytest.mark.django_db(transaction=True)
def test_a_refused_surface_is_not_drawn_when_its_thread_is_reopened(
    board: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = {"surfaceId": "week-days", "components": [{"id": "root", "component": "Nope"}]}
    drawing = surfaces.Drawing("week_overview", {}, lambda content: broken)
    monkeypatch.setattr("agent.scripted.drawing_for", lambda text: drawing)

    events = async_to_sync(partial(run, context=POSTED))(user_message("draw my week"))
    stored = Client(headers=AUTH).get("/agent/threads/thread-test/").json()["messages"]

    assert "The server refused the surface" in text(events)
    assert "activity" not in [message["role"] for message in stored]


@pytest.mark.django_db(transaction=True)
async def test_a_page_that_posts_no_catalog_is_told_so_before_anything_is_read(board: Any) -> None:
    events = await run(user_message("draw my week"))

    assert calls(events) == []
    assert "not offered `render_a2ui`" in text(events)


@pytest.mark.django_db(transaction=True)
async def test_query_model_is_offered_to_staff_alone(board: Any) -> None:
    board.is_staff = False
    await board.asave()

    events = await run(user_message("draw the longest bookings"), context=POSTED)

    assert calls(events) == []
    assert "not offered `query_model`" in text(events)


@pytest.mark.django_db(transaction=True)
async def test_query_model_needs_the_admin_s_view_permission(board: Any) -> None:
    board.is_superuser = False
    await board.asave()

    events = await run(user_message("draw the longest bookings"), context=POSTED)

    assert tool_calls(events) == ["query_model"]
    assert [event for event in events if event.get("type") == "RUN_ERROR"]


@pytest.mark.django_db(transaction=True)
def test_query_model_leaves_out_another_owner_s_events_even_for_a_superuser(board: Any) -> None:
    other = get_user_model().objects.create(username="other")
    Event.objects.create(
        owner=other, title="Theirs", day="2026-08-12", start_hour=9, duration_hours=9
    )

    events = async_to_sync(partial(run, context=POSTED))(user_message("draw the longest bookings"))

    _, _, data = _drawn(events)
    assert [row["title"] for row in data["rows"]] == ["Workshop", "Planning", "Standup"]


@pytest.mark.parametrize(("app_label", "model"), [("auth", "user"), ("board", "skill")])
@pytest.mark.django_db(transaction=True)
async def test_query_model_refuses_any_other_model_and_nothing_is_drawn(
    board: Any, monkeypatch: pytest.MonkeyPatch, app_label: str, model: str
) -> None:
    arguments = {"app_label": app_label, "model": model}
    drawing = surfaces.Drawing("query_model", arguments, surfaces.longest_bookings)
    monkeypatch.setattr("agent.scripted.drawing_for", lambda text: drawing)

    events = await run(user_message("draw the longest bookings"), context=POSTED)

    assert set(tool_calls(events)) == {"query_model"}
    assert "I could not read what to draw" in text(events)


SPAN = "owner__membership__organisation__memberships__user__username"


@pytest.mark.parametrize(
    "arguments",
    [
        {"fields": ["title", SPAN]},
        {"order_by": [f"-{SPAN}"]},
        {"filter": {f"{SPAN}__startswith": "o"}},
        {"fields": ["owner"]},
    ],
)
@pytest.mark.django_db
def test_query_model_follows_no_relation_out_of_the_user_s_events(
    board: Any, arguments: dict[str, Any]
) -> None:
    with pytest.raises(ModelRetry, match="own fields"):
        _query(board, **arguments)


@pytest.mark.django_db
def test_query_model_still_takes_lookups_and_descending_order(board: Any) -> None:
    found = _query(
        board, filter={"duration_hours__gte": 2}, order_by=["-duration_hours"], fields=["title"]
    )

    assert [row["title"] for row in found] == ["Workshop", "Planning"]


def _query(user: Any, **arguments: Any) -> list[dict[str, Any]]:
    request = RequestFactory().get("/")
    request.user = user
    deps = AgentDeps(user=user, call_context={"request": request})
    return query_model(SimpleNamespace(deps=deps), "board", "event", **arguments)


@pytest.mark.django_db
def test_query_model_is_not_offered_to_a_run_with_no_request(board: Any) -> None:
    assert not _staff_request(AgentDeps(user=board))
    assert _staff_request(AgentDeps(user=board, call_context={"request": object()}))


@pytest.mark.django_db(transaction=True)
def test_hours_per_room_count_every_event_past_a_first_page(board: Any) -> None:
    Event.objects.bulk_create(
        Event(owner=board, title=f"Slot {n}", day="2026-08-12", start_hour=9, duration_hours=1)
        for n in range(150)
    )

    events = async_to_sync(partial(run, context=POSTED))(user_message("draw the hours per room"))

    _, _, data = _drawn(events)
    assert data["rows"][0] == {"room": "No room", "hours": 150}


@pytest.mark.django_db(transaction=True)
def test_the_longest_bookings_stop_at_five(board: Any) -> None:
    for title in ("A", "B", "C"):
        Event.objects.create(
            owner=board, title=title, day="2026-08-12", start_hour=9, duration_hours=1
        )

    events = async_to_sync(partial(run, context=POSTED))(user_message("draw the longest bookings"))

    assert _drawn(events)[2]["count"] == 5


@pytest.mark.parametrize("context", [POSTED, []])
@pytest.mark.django_db(transaction=True)
async def test_drawing_the_facilities_rooms_unconnected_says_how_to_connect(
    board: Any, context: list[Any]
) -> None:
    events = await run(user_message("draw the facilities rooms"), context=context)

    assert calls(events) == []
    assert "No facilities connector offers" in text(events)


def test_a_connector_s_odd_rooms_are_drawn_rather_than_ending_the_run() -> None:
    answer = {"rooms": [{"name": "A"}, "B", {"name": "C", "seats": "x"}, {"name": "D", "seats": 3}]}

    data = surfaces.room_seats(answer)["data"]

    assert [(row["name"], row["seats"]) for row in data["rows"]] == [("A", 0), ("C", 0), ("D", 3)]
    assert data["most"] == 3


@pytest.mark.django_db(transaction=True)
async def test_the_catalog_reaches_the_model_whole_behind_a_full_board_s_page_map(
    board: Any,
    instructions: list[str],  # noqa: F811
) -> None:
    page = {"description": "page_map", "value": "x" * 15_000}

    await run(user_message("hello"), context=[page, *POSTED])

    assert POSTED[0]["value"] in instructions[0]


@pytest.mark.parametrize(
    ("builder", "answer"),
    [
        (surfaces.room_hours, {"items": []}),
        (surfaces.week_days, "The board is empty."),
        (surfaces.room_seats, {"rooms": []}),
        (surfaces.room_seats, {"rooms": None}),
        (surfaces.longest_bookings, []),
    ],
)
def test_an_empty_answer_still_makes_a_surface(builder: Any, answer: Any) -> None:
    data = builder(answer)["data"]

    assert (data["rows"], data["most"], data["count"]) == ([], 0, 0)


def test_drawing_the_board_is_left_to_the_mcp_view() -> None:
    assert surfaces.drawing_for("draw the board") is None
    assert surfaces.drawing_for("draw the board for this week") is None
    assert surfaces.drawing_for("Draw the board with my rooms") is None
    assert surfaces.drawing_for("draw the hours per room on the board") is not None
    assert surfaces.drawing_for("drawer space in the rooms") is None
    assert surfaces.drawing_for("book a prize draw for the week") is None


def test_the_captured_catalog_is_the_one_the_react_app_declares() -> None:
    declared = (REPO / "react/src/assistant/boardCatalog.ts").read_text()

    assert CATALOG["catalogId"] == BOARD_CATALOG_ID
    assert f'catalogId: "{BOARD_CATALOG_ID}"' in declared
    (name,) = set(CATALOG["components"]) - _basic()
    host = CATALOG["components"][name]
    assert f"{name}: {{" in declared
    assert json.dumps(host["description"]) in declared
    assert f"required: {json.dumps(host['required'])}" in declared
    for prop, schema in host["properties"].items():
        assert f"{prop}: {{" in declared
        assert json.dumps(schema["description"]) in declared


def _basic() -> set[str]:
    return set(
        "Text Image Icon Row Column List Card Divider Button TextField CheckBox ChoicePicker".split()
    )


def test_a_stored_call_whose_arguments_never_parsed_does_not_stop_a_thread_opening() -> None:
    call = {"id": "c1", "function": {"name": "render_a2ui", "arguments": '{"surfaceId": "cut'}}
    stored = [
        AssistantMessage(id="a", tool_calls=[call]),
        ToolMessage(id="t", tool_call_id="c1", content="components: must be a non-empty array"),
    ]

    found = async_to_sync(StoredSurfaces().activities_for)(
        "thread-test", messages=stored, request=RequestFactory().get("/")
    )

    assert found == []


def test_only_a_surface_call_is_redrawn_and_one_without_data_has_no_data_to_fill() -> None:
    arguments = json.dumps({"surfaceId": "s", "components": [{"id": "root", "component": "Card"}]})
    stored = [
        AssistantMessage(
            id="a",
            tool_calls=[
                {"id": call_id, "function": {"name": name, "arguments": arguments}}
                for call_id, name in [("c1", "render_a2ui"), ("c2", "other_tool")]
            ],
        ),
        ToolMessage(id="t1", tool_call_id="c1", content="Surface 's' rendered."),
        ToolMessage(id="t2", tool_call_id="c2", content="Surface 's' rendered."),
    ]

    (found,) = async_to_sync(StoredSurfaces().activities_for)(
        "thread-test", messages=stored, request=RequestFactory().get("/")
    )

    assert found.after_message_id == "t1"
    (created, updated) = found.event.content["a2ui_operations"]
    assert "createSurface" in created and "updateComponents" in updated
