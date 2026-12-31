from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from functools import partial
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from rest_framework.authtoken.models import Token

from agent.scripted import Turn, _change_widget_script, _pressed_script
from agent.scripted_compiler import _RECIPES, _rows
from board.management.commands.seed_board import MEMBER_TOKEN
from board.models import Event, Membership, Organisation, Widget
from tests.connectors_server import free_port, rooms_server
from tests.test_checkpoints import _continue, _runs
from tests.test_connector_views import (  # noqa: F401
    _add_facilities,
    _approve_with_views,
    issuer,
    seeded,
)
from tests.test_connectors_oauth import _browser, sign_in
from tests.test_surfaces import POSTED
from support.models import Impersonation
from tests.people import switch
from tests.wire import (
    AUTH,
    answered,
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

pytestmark = pytest.mark.django_db(transaction=True)

WIDGETS = "/agent/widgets/"
MEMBER = {"authorization": f"Token {MEMBER_TOKEN}"}
STRANGER = {"authorization": "Token stranger-token"}
HOURS = "draw the hours booked per room"
CHART = "draw a chart of the hours per room"
LONGEST = "draw the longest bookings"
SCREEN = "draw what is on my screen"
READ_BOARD = {
    "name": "read_board",
    "description": "Read the board's own state.",
    "parameters": {"type": "object", "properties": {}},
}
PAGE = {"view": "week", "filter": "Aurora", "selection": None, "scheduled": 8, "backlog": 4}
DAY = "2026-08-10"
CLICK = {"name": "send_to_backlog"}


@pytest.fixture(autouse=True)
def fresh_cache() -> None:
    """Save keys and the minute between two refreshes live in the cache, and outlast a test."""
    cache.clear()


@pytest.fixture
def people(db: Any) -> dict[str, Any]:
    """The seeded admin and member, each with a board of their own, and one from elsewhere."""
    call_command("seed_board", verbosity=0)
    Event.objects.all().delete()
    users = get_user_model().objects
    stranger = users.create(username="stranger")
    Token.objects.create(user=stranger, key="stranger-token")
    elsewhere = Organisation.objects.create(name="Elsewhere")
    Membership.objects.create(user=stranger, organisation=elsewhere, is_admin=True)
    found = {name: users.get(username=name) for name in ("demo", "member", "stranger")}
    _book(found["demo"], ("Audit", 4, "Vault"), ("Standup", 1, "Aurora"), ("Retro", 1, "Aurora"))
    _book(found["member"], ("Lab", 3, "Cobalt"), ("Reading", 5, "Aurora"))
    return found


def _book(owner: Any, *bookings: tuple[str, int, str]) -> None:
    Event.objects.bulk_create(
        Event(owner=owner, title=title, room=room, duration_hours=hours, day=DAY, start_hour=at)
        for at, (title, hours, room) in enumerate(bookings)
    )


def _client(auth: dict[str, str]) -> Client:
    """CSRF enforced, as a browser meets it: the test client skips the check by default."""
    return Client(enforce_csrf_checks=True, headers=auth)


def _post(url: str, body: dict[str, Any], auth: dict[str, str] = AUTH) -> Any:
    return _client(auth).post(url, json.dumps(body), content_type="application/json")


def _draw(
    asked: str, *, auth: dict[str, str] = AUTH, thread: str = "thread-test", page: Any = None
) -> tuple[str, dict[str, Any]]:
    """The painted message's id and its data; `page` is what the browser's `read_board` says."""
    tools = None if page is None else [READ_BOARD]
    drive = async_to_sync(partial(run, context=POSTED, auth=auth, thread=thread, tools=tools))
    question = user_message(asked)
    events = drive(question)
    if page is not None:
        events = drive(*answered([question], events, page))
    painted = [event for event in events if event.get("activityType") == "a2ui-surface"]
    assert len(painted) == 1, text(events)
    return painted[0]["messageId"], _data(painted[0]["content"]["a2ui_operations"])


def _data(operations: list[dict[str, Any]]) -> Any:
    (filled,) = [one["updateDataModel"] for one in operations if "updateDataModel" in one]
    return filled["value"]


def _save(message_id: str, *, auth: dict[str, str] = AUTH, **fields: Any) -> Any:
    body = {
        "threadId": "thread-test",
        "messageId": message_id,
        "title": "Kept",
        "scope": "personal",
        "timezone": "Europe/London",
        "mode": "live",
    }
    return _post(WIDGETS, body | fields, auth)


def _saved(asked: str, *, page: Any = None, **fields: Any) -> str:
    """Draw and save in one step, for the tests about what comes after."""
    message_id, _ = _draw(asked, auth=fields.get("auth", AUTH), page=page)
    response = _save(message_id, **fields)
    assert response.status_code == 201, response.content
    return f"{WIDGETS}{response.json()['id']}/"


def _refreshed(url: str, auth: dict[str, str] = AUTH) -> dict[str, Any]:
    """Every path's value, by its key in the data; each one has to have been read."""
    response = _post(f"{url}refresh/", {}, auth)
    assert response.status_code == 200, response.content
    return _read(response)


def _read(response: Any) -> dict[str, Any]:
    paths = response.json()["paths"]
    assert {path["status"] for path in paths} == {"ok"}, paths
    return {path["path"][1:]: path["value"] for path in paths}


@pytest.mark.parametrize(
    ("asked", "page", "bound"),
    [
        (HOURS, None, ["/count", "/most", "/rows"]),
        (CHART, None, ["/rows"]),
        (LONGEST, None, ["/count", "/most", "/rows"]),
        (SCREEN, PAGE, ["/backlog", "/filter", "/most", "/scheduled"]),
    ],
)
@pytest.mark.parametrize("scope", ["personal", "shared"])
def test_a_live_save_binds_every_value_so_it_can_be_shared(
    people: Any, asked: str, page: Any, bound: list[str], scope: str
) -> None:
    message_id, _ = _draw(asked, page=page)

    response = _save(message_id, scope=scope)

    assert response.status_code == 201, response.content
    saved = response.json()
    assert (saved["mode"], saved["scope"]) == ("live", scope)
    assert saved["paths"] == [{"path": path, "binding": "bound"} for path in bound]


def test_a_live_widget_is_refreshed_with_what_the_board_holds_now(people: Any) -> None:
    url = _saved(HOURS)
    _book(people["demo"], ("Offsite", 6, "Aurora"), ("Focus", 2, ""))

    assert _refreshed(url) == {
        "rows": [
            {"room": "Aurora", "hours": 8},
            {"room": "Vault", "hours": 4},
            {"room": "No room", "hours": 2},
        ],
        "most": 8,
        "count": 3,
    }
    shown = _client(AUTH).get(url).json()
    assert _data(shown["operations"])["most"] == 8, "the next look shows what was last read"
    again = _post(f"{url}refresh/", {})
    assert (again.status_code, int(again["Retry-After"]) > 0) == (429, True)


BOARDS = {
    "many": [
        *[(f"Tied {n}", 2, room) for n, room in enumerate(["Slate", "", "Elm", "Slate", "Basalt"])],
        *[(f"Long {n}", 7, "Granite") for n in range(4)],
        ("Other", 4, "Basalt"),
        ("Also", 4, "Elm"),
    ],
    "one": [("Alone", 3, "Slate")],
    "none": [],
}


@pytest.mark.parametrize("asked", [HOURS, LONGEST])
@pytest.mark.parametrize("held", BOARDS)
def test_a_refresh_computes_what_drawing_it_again_would(people: Any, asked: str, held: str) -> None:
    """Order and ties included: the recipe and `agent/surfaces.py` are two copies of one rule."""
    url = _saved(asked)
    Event.objects.filter(owner=people["demo"]).delete()
    _book(people["demo"], *BOARDS[held])
    Event.objects.create(owner=people["demo"], title="Unplaced", duration_hours=99)

    refreshed = _refreshed(url)

    _, drawn = _draw(asked, thread="thread-again")
    assert refreshed == drawn
    assert (refreshed["count"] > 1, refreshed["count"] == 1) == (held == "many", held == "one")


def test_a_surface_drawn_before_a_fork_is_saved_from_the_forked_thread(people: Any) -> None:
    message_id, _ = _draw(HOURS)
    (drew,) = async_to_sync(_runs)()

    async_to_sync(_continue)("fork", drew["run_id"], "how busy is the week?", thread="t-branch")

    kept = _save(message_id, threadId="t-branch")
    assert kept.status_code == 201, kept.content


def test_a_snapshot_keeps_its_day_and_is_never_refreshed(people: Any) -> None:
    message_id, drawn = _draw(HOURS)
    saved = _save(message_id, mode="snapshot", title="Monday's hours")
    assert saved.status_code == 201, saved.content
    Event.objects.all().delete()
    url = f"{WIDGETS}{saved.json()['id']}/"

    (listed,) = _client(AUTH).get(WIDGETS).json()["widgets"]
    shown = _client(AUTH).get(url).json()

    assert (listed["title"], listed["mode"]) == ("Monday's hours", "snapshot")
    assert (listed["savedBy"], listed["pinned"]) == ("demo", False)
    assert _data(shown["operations"]) == drawn
    assert _post(f"{url}refresh/", {}).status_code == 409


def test_a_button_asks_first_then_moves_the_event_and_the_widget_follows(people: Any) -> None:
    url = _saved(LONGEST)
    event = Event.objects.get(title="Audit")
    click = CLICK | {"context": {"event_id": event.pk}}

    asked = _post(f"{url}actions/", click).json()

    assert asked["status"] == "consent"
    card = asked["consent"]
    assert (card["tool"], card["arguments"]) == ("move_event", {"event_id": event.pk})
    assert "backlog" in card["prompt"]
    event.refresh_from_db()
    assert event.scheduled, "asking must not have moved anything"

    before = _refreshed(url)
    done = _post(f"{url}actions/", click | {"consent": card["token"]}).json()

    assert done == {"status": "ok"}
    event.refresh_from_db()
    assert (event.day, event.start_hour) == (None, None)
    after = _refreshed(url)
    assert [row["title"] for row in before["rows"]] == ["Audit", "Retro", "Standup"]
    assert [row["title"] for row in after["rows"]] == ["Retro", "Standup"]


def test_a_button_cannot_move_somebody_else_s_event(people: Any) -> None:
    url = _saved(LONGEST)
    theirs = Event.objects.get(title="Lab")
    click = CLICK | {"context": {"event_id": theirs.pk}}
    token = _post(f"{url}actions/", click).json()["consent"]["token"]

    done = _post(f"{url}actions/", click | {"consent": token}).json()

    theirs.refresh_from_db()
    assert (done, theirs.scheduled) == ({"status": "failed"}, True)


def test_a_pin_is_one_viewer_s_own_and_lists_what_they_pinned(people: Any) -> None:
    kept = _saved(HOURS, scope="shared", title="Pinned")
    _saved(LONGEST, title="Not pinned")

    assert _client(AUTH).put(f"{kept}pin/").status_code == 204

    def titles(query: str, auth: dict[str, str]) -> list[str]:
        return [row["title"] for row in _client(auth).get(WIDGETS + query).json()["widgets"]]

    assert titles("", AUTH) == ["Not pinned", "Pinned"]
    assert titles("?pinned=1", AUTH) == ["Pinned"]
    assert (titles("", MEMBER), titles("?pinned=1", MEMBER)) == (["Pinned"], [])
    assert _client(AUTH).delete(f"{kept}pin/").status_code == 204
    assert titles("?pinned=1", AUTH) == []


def test_a_save_sent_twice_under_one_key_makes_one_widget(people: Any) -> None:
    message_id, _ = _draw(HOURS)

    first, again = (_save(message_id, saveKey="save-1") for _ in range(2))

    assert (first.status_code, again.status_code) == (201, 200), first.content
    assert first.json() == again.json()
    assert len(_client(AUTH).get(WIDGETS).json()["widgets"]) == 1


@pytest.mark.parametrize("earlier", [False, True])
def test_the_week_is_kept_as_a_snapshot_but_cannot_be_live(people: Any, earlier: bool) -> None:
    """With `earlier`, the chat holds a read whose recipe gives the week's `most` and `count`."""
    Event.objects.filter(owner=people["demo"]).exclude(title="Standup").delete()
    drive = async_to_sync(partial(run, context=POSTED))
    asked = user_message(HOURS)
    before = [asked, *transcript(drive(asked))] if earlier else []

    events = drive(*before, user_message("draw my week"))

    (painted,) = [event for event in events if event.get("activityType") == "a2ui-surface"]
    data = _data(painted["content"]["a2ui_operations"])
    assert (data["rows"], data["count"]) == ([{"day": DAY, "events": 1}], 1)
    _assert_a_snapshot_alone(painted["messageId"])


# Reads "Scheduled per day: <day>: <events>, ... Backlog: <n>." back into the drawing's values.
_WEEK = (
    '$week := $split(CALL, ". Backlog: ");'
    ' $days := $split($substringAfter($week[0], "day: "), ", ");'
    ' $rows := [$days.{"day": $substringBefore($, ": "),'
    ' "events": $number($substringAfter($, ": "))}];'
)


def test_a_working_recipe_for_the_week_would_not_make_it_live(
    people: Any, monkeypatch: Any
) -> None:
    """It is the tool's missing read-only hint that refuses, not a compiler at a loss."""
    backlog = '$number($substringBefore($split(CALL, ". Backlog: ")[1], "."))'
    values = _rows(_WEEK, "events") | {"backlog": backlog}
    monkeypatch.setitem(_RECIPES, "week_overview", ({"day", "events"}, values))
    unmarked, _ = _draw("draw my week")

    _assert_a_snapshot_alone(unmarked)


def _assert_a_snapshot_alone(message_id: str) -> None:
    live = _save(message_id)
    assert live.status_code == 400, live.content
    said = live.json()
    assert (said["field"], "nothing in this widget can be refreshed" in said["error"]) == (
        "mode",
        True,
    )
    assert _save(message_id, mode="snapshot").status_code == 201


def test_a_connector_s_rooms_are_kept_as_a_snapshot_but_cannot_be_live(issuer: Any) -> None:  # noqa: F811
    asked = user_message("draw the facilities rooms")
    drive = async_to_sync(partial(run, context=POSTED))
    with rooms_server(issuer[0], free_port()) as origin:
        connector = _add_facilities(origin)
        sign_in(_browser("demo"), connector, "alice")
        _approve_with_views(connector)
        deferred = drive(asked)
        settled = drive(asked, *transcript(deferred), resume=approve(deferred))
        (message_id,) = [
            event["messageId"] for event in settled if event.get("activityType") == "a2ui-surface"
        ]

        _assert_a_snapshot_alone(message_id)


def test_a_shared_live_widget_shows_each_viewer_their_own_board(people: Any) -> None:
    url = _saved(HOURS, scope="shared", title="Hours per room")
    mine = _refreshed(url)
    member = _client(MEMBER)

    unread = member.get(url)
    refreshed = _post(f"{url}refresh/", {}, MEMBER)
    read = member.get(url)

    assert mine["rows"] == [{"room": "Vault", "hours": 4}, {"room": "Aurora", "hours": 2}]
    theirs = {
        "rows": [{"room": "Aurora", "hours": 5}, {"room": "Cobalt", "hours": 3}],
        "most": 5,
        "count": 2,
    }
    assert _read(refreshed) == theirs
    assert _data(read.json()["operations"]) == theirs
    for response in (unread, refreshed, read, member.get(WIDGETS)):
        assert response.status_code == 200
        body = response.content.decode()
        assert "Vault" not in body and "Audit" not in body, body


def test_a_widget_shows_and_moves_the_customer_s_events_while_its_owner_views_as_them(
    people: Any,
) -> None:
    """The widget stays the staff member's; what it reads and what its button does follow."""
    url = _saved(LONGEST)
    lab, audit = (Event.objects.get(title=title) for title in ("Lab", "Audit"))
    switch(people["demo"], people["member"])

    for event, status in ((lab, "ok"), (audit, "failed")):
        click = CLICK | {"context": {"event_id": event.pk}}
        token = _post(f"{url}actions/", click).json()["consent"]["token"]
        assert _post(f"{url}actions/", click | {"consent": token}).json() == {"status": status}

    lab.refresh_from_db()
    assert (lab.day, lab.changes.get().made_by) == (None, people["demo"])
    Impersonation.objects.all().delete()
    hours = _saved(HOURS, page=None)
    switch(people["demo"], people["member"])
    assert [row["room"] for row in _refreshed(hours)["rows"]] == ["Aurora"]


def test_a_shared_widget_over_a_staff_read_is_empty_for_the_member(people: Any) -> None:
    url = _saved(LONGEST, scope="shared")

    paths = _post(f"{url}refresh/", {}, MEMBER).json()["paths"]

    assert {path["status"] for path in paths} == {"unavailable"}
    assert not any("value" in path for path in paths)


def test_somebody_who_left_the_organisation_no_longer_sees_what_they_shared(people: Any) -> None:
    url = _saved(HOURS, scope="shared")
    people["demo"].membership.delete()

    assert _client(AUTH).get(url).status_code == 404
    assert _client(MEMBER).get(url).status_code == 200


def test_somebody_outside_the_organisation_finds_nothing(people: Any) -> None:
    url = _saved(HOURS, scope="shared")
    stranger = _client(STRANGER)

    assert stranger.get(WIDGETS).json()["widgets"] == []
    assert stranger.get(url).status_code == 404
    assert stranger.delete(url).status_code == 404
    assert stranger.put(f"{url}pin/").status_code == 404
    assert _post(f"{url}refresh/", {}, STRANGER).status_code == 404
    click = CLICK | {"context": {}}
    assert _post(f"{url}actions/", click, STRANGER).status_code == 404


def test_a_personal_widget_is_its_owner_s_alone(people: Any) -> None:
    url = _saved(HOURS)

    assert _client(MEMBER).get(url).status_code == 404
    assert _client(MEMBER).get(WIDGETS).json()["widgets"] == []
    assert _client(AUTH).delete(url).status_code == 204
    assert _client(AUTH).get(url).status_code == 404


def test_a_member_who_is_not_the_admin_keeps_their_own_but_cannot_share(people: Any) -> None:
    shared = _saved(HOURS, scope="shared")
    modes = _client(MEMBER).get(WIDGETS).json()["modes"]
    message_id, _ = _draw(HOURS, auth=MEMBER)

    refused = _save(message_id, scope="shared", auth=MEMBER)

    assert modes == {"personal": ["live", "snapshot"], "shared": []}
    assert refused.status_code == 403, refused.content
    assert _save(message_id, auth=MEMBER).status_code == 201
    assert _client(MEMBER).delete(shared).status_code == 403
    assert _client(AUTH).get(shared).status_code == 200


def _move(url: str, scope: str, auth: dict[str, str] = AUTH) -> Any:
    return _client(auth).patch(url, json.dumps({"scope": scope}), content_type="application/json")


def _listed(auth: dict[str, str]) -> dict[str, list[str]]:
    """The widgets one person's list holds, by title, with the scopes they may move each to."""
    rows = _client(auth).get(WIDGETS).json()["widgets"]
    return {row["title"]: row["scopes"] for row in rows}


def test_a_widget_shared_after_it_was_made_is_listed_for_the_organisation_until_taken_back(
    people: Any,
) -> None:
    url = _saved(HOURS)
    assert _client(AUTH).put(f"{url}pin/").status_code in (200, 204)
    assert (_listed(AUTH), _listed(MEMBER)) == ({"Kept": ["shared"]}, {})

    shared = _move(url, "shared")

    assert shared.status_code == 200, shared.content
    assert _listed(AUTH) == {"Kept": ["personal"]}
    assert (_listed(MEMBER), _listed(STRANGER)) == ({"Kept": []}, {})
    assert _client(MEMBER).get(f"{WIDGETS}?pinned=1").json()["widgets"] == []
    assert _move(url, "personal", MEMBER).status_code == 403

    taken_back = _move(url, "personal")

    assert taken_back.status_code == 200, taken_back.content
    assert (_listed(AUTH), _listed(MEMBER)) == ({"Kept": ["shared"]}, {})
    assert _client(MEMBER).get(url).status_code == 404
    pinned = _client(AUTH).get(f"{WIDGETS}?pinned=1").json()["widgets"]
    assert [f"{WIDGETS}{row['id']}/" for row in pinned] == [url]


def test_a_shared_widget_whose_owner_is_deactivated_is_deleted_and_not_taken_back(
    people: Any,
) -> None:
    """Personal again it would be its owner's alone, and a deactivated owner is let in nowhere."""
    from board.models import Widget

    url = _saved(HOURS, scope="shared")
    Widget.objects.update(saved_by=people["member"])
    Membership.objects.filter(user=people["member"]).update(is_admin=True)
    assert _listed(MEMBER) == {"Kept": ["personal"]}
    get_user_model().objects.filter(pk=people["demo"].pk).update(is_active=False)
    assert _client(AUTH).get(WIDGETS).status_code == 401

    refused = _move(url, "personal", MEMBER)

    assert refused.status_code == 400, refused.content
    assert refused.json()["field"] == "scope"
    assert "delete it instead" in refused.content.decode()
    assert _listed(MEMBER) == {"Kept": []}
    assert _client(MEMBER).delete(url).status_code == 204


def test_an_admin_s_list_reads_the_owners_of_shared_widgets_with_the_widgets(people: Any) -> None:
    def user_reads() -> int:
        with CaptureQueriesContext(connection) as ran:
            _listed(AUTH)
        return sum('FROM "auth_user"' in query["sql"] for query in ran)

    _saved(HOURS, scope="shared", title="First")
    one = user_reads()
    _saved(HOURS, scope="shared", title="Second")

    assert user_reads() == one


def test_deleting_an_account_deletes_the_widgets_it_shared(people: Any) -> None:
    _saved(HOURS, scope="shared")

    people["demo"].delete()

    assert _listed(MEMBER) == {}


def test_the_admin_may_share_a_live_widget_but_never_a_snapshot(people: Any) -> None:
    message_id, _ = _draw(HOURS)

    refused = _save(message_id, scope="shared", mode="snapshot")

    assert refused.status_code == 403, refused.content
    modes = _client(AUTH).get(WIDGETS).json()["modes"]
    assert modes == {"personal": ["live", "snapshot"], "shared": ["live"]}


def test_somebody_in_no_organisation_keeps_a_personal_widget_and_shares_none(people: Any) -> None:
    people["stranger"].membership.delete()
    message_id, _ = _draw(HOURS, auth=STRANGER)

    shared = _save(message_id, scope="shared", auth=STRANGER)
    personal = _save(message_id, auth=STRANGER)

    assert (shared.status_code, personal.status_code) == (403, 201), shared.content
    assert len(_client(STRANGER).get(WIDGETS).json()["widgets"]) == 1


def test_a_refresh_asks_the_page_for_its_board_and_draws_what_it_answered(people: Any) -> None:
    url = _saved(SCREEN, page=PAGE)

    first = _post(f"{url}refresh/", {}).json()

    assert {path["status"] for path in first["paths"]} == {"client"}
    (asked,) = first["clientCalls"]
    assert (asked["tool"], asked["args"]) == ("read_board", {})
    now = PAGE | {"filter": "Basalt", "scheduled": 2, "backlog": 9}
    second = _post(f"{url}refresh/", {"clientResults": {asked["id"]: now}})
    values = {"scheduled": 2, "backlog": 9, "most": 9, "filter": "Basalt"}
    assert _read(second) == values
    assert _data(_client(AUTH).get(url).json()["operations"]) == values


def test_an_empty_board_on_screen_is_still_a_drawing(people: Any) -> None:
    url = _saved(SCREEN, page=PAGE | {"scheduled": 0, "backlog": 0, "filter": "all"})

    (asked,) = _post(f"{url}refresh/", {}).json()["clientCalls"]
    empty = PAGE | {"scheduled": 0, "backlog": 0, "filter": "all"}
    second = _post(f"{url}refresh/", {"clientResults": {asked["id"]: empty}})

    assert _read(second) == {"scheduled": 0, "backlog": 0, "most": 0, "filter": "all"}


def _about(url: str, include: str = "both") -> list[dict[str, Any]]:
    """The context entry the chat sends on every turn while its widget chip is up."""
    named = {"id": url.removeprefix(WIDGETS).strip("/"), "title": "Kept", "include": include}
    return [{"description": "widget", "value": json.dumps(named)}]


@pytest.mark.parametrize(
    ("auth", "holds", "lacks"),
    [(AUTH, "Vault (hours: 4)", "Cobalt"), (MEMBER, "Cobalt (hours: 3)", "Vault")],
)
def test_a_chat_about_a_widget_reads_it_as_the_person_asking(
    people: Any, auth: dict[str, str], holds: str, lacks: str
) -> None:
    url = _saved(HOURS, scope="shared")

    events = async_to_sync(partial(run, context=_about(url), auth=auth))(
        user_message("which room is busiest?")
    )

    assert tool_calls(events) == ["read_widget"]
    assert holds in text(events), text(events)
    assert lacks not in json.dumps(events)


def _asked_about(url: str, include: str, auth: dict[str, str] = AUTH) -> str:
    drive = async_to_sync(partial(run, context=_about(url, include), auth=auth))
    events = drive(user_message("what does this say?"))
    assert tool_calls(events) == ["read_widget"]
    return text(events)


def test_a_chat_about_a_widget_still_takes_the_board_s_own_requests(people: Any) -> None:
    drive = async_to_sync(partial(run, context=_about(_saved(HOURS), "both")))

    assert tool_calls(drive(user_message("draw my week"))) != ["read_widget"]
    assert "read_widget" not in tool_calls(drive(user_message("move the standup to friday")))
    assert "read_widget" not in tool_calls(drive(user_message("what is on the board?")))
    by_name = "what is on the board and the widget?"
    for only_the_widget_s in (by_name, "thanks"):
        assert tool_calls(drive(user_message(only_the_widget_s))) == ["read_widget"]


@pytest.mark.parametrize("title", ["retro", "widget review"])
def test_a_widget_attached_while_a_booking_waits_does_not_take_its_answer(
    people: Any, title: str
) -> None:
    """The chat sends its chip on a resume too, after a round the widget had no part in."""
    about = _about(_saved(HOURS))
    asked = user_message(f"book a {title} on friday at 3pm")
    deferred = async_to_sync(run)(asked)

    drive = async_to_sync(partial(run, context=about))
    settled = drive(asked, *transcript(deferred), resume=approve(deferred))

    assert settled[-1]["type"] == "RUN_FINISHED", settled[-1]
    assert "Booked" in text(settled), text(settled)


def test_a_chat_given_only_the_look_of_a_widget_says_it_has_no_values(people: Any) -> None:
    said = _asked_about(_saved(HOURS), "widget")

    assert "Hours booked per room" in said and "not its data" in said, said
    assert "Vault" not in said


def test_a_chat_about_a_snapshot_says_whose_and_a_page_s_values_say_where_they_are(
    people: Any,
) -> None:
    message_id, _ = _draw(HOURS)
    kept = _save(message_id, mode="snapshot").json()["id"]
    assert "snapshot demo saved on" in _asked_about(f"{WIDGETS}{kept}/", "data")

    said = _asked_about(_saved(SCREEN, page=PAGE), "data")

    assert "come from your browser" in said, said


def test_a_chat_about_a_widget_the_person_may_not_see_says_so(people: Any) -> None:
    said = _asked_about(_saved(HOURS), "both", STRANGER)

    assert "not available" in said and "Vault" not in said


def test_a_chat_about_nothing_is_not_offered_the_tool(people: Any) -> None:
    _saved(HOURS)

    events = async_to_sync(run)(user_message("what is on the board?"))

    assert tool_calls(events) == ["list_events"]


RENAMED = "change this widget's heading to Busy rooms"


def _proposed(
    url: str, asked: str = RENAMED, *, auth: dict[str, str] = AUTH, page: Any = None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The chat about the widget up to the card: the messages so far, and the run that asked."""
    tools = None if page is None else [READ_BOARD]
    drive = async_to_sync(
        partial(
            run, context=[*POSTED, *_about(url)], auth=auth, tools=tools, thread="thread-about"
        )
    )
    history = [user_message(asked)]
    events = drive(*history)
    if page is not None:
        history = answered(history, events, page)
        events = drive(*history)
    assert tool_calls(events)[-1] == "update_widget", text(events)
    return history, events


def _answer(
    history: list[dict[str, Any]],
    events: list[dict[str, Any]],
    resume: list[dict[str, Any]],
    *,
    context: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The card's answer; with no `context`, as from a page loaded again, whose chip is gone."""
    drive = async_to_sync(partial(run, context=context, thread="thread-about"))
    return drive(*history, *transcript(events), resume=resume)


@pytest.mark.parametrize(
    ("asked", "tool", "page"),
    [
        (HOURS, "list_events", None),
        (CHART, "list_events", None),
        (LONGEST, "query_model", None),
        (SCREEN, "read_board", PAGE),
    ],
)
def test_a_chat_about_a_widget_replaces_it_once_the_person_approves(
    people: Any, asked: str, tool: str, page: Any
) -> None:
    url = _saved(asked, page=page)
    assert _client(AUTH).put(f"{url}pin/").status_code == 204
    before = _client(AUTH).get(url).json()

    history, events = _proposed(url, page=page)

    made = [call["function"]["name"] for one in history for call in one.get("toolCalls", [])]
    assert [*made, *tool_calls(events)] == ["read_widget", tool, "render_a2ui", "update_widget"]
    (card,) = interrupts(events)
    assert "This is final" in json.dumps(card)
    assert _client(AUTH).get(url).json()["version"] == 1, "nothing is written before the answer"
    settled = _answer(history, events, approve(events), context=[*POSTED, *_about(url)])
    assert "now *Busy rooms*" in text(settled), text(settled)
    after = _client(AUTH).get(url).json()
    assert (before["version"], after["version"], after["title"]) == (1, 2, "Busy rooms")
    assert "Busy rooms" in json.dumps(after["operations"])
    assert after["paths"] == before["paths"], "each value is still read again at a refresh"
    assert Widget.objects.count() == 1
    assert after["pinned"] is True
    if page is None:
        cache.clear()  # Reading the widget spent this minute's refresh.
        assert _refreshed(url) == _data(before["operations"])


def test_an_approval_answered_after_a_reload_still_replaces_the_widget(people: Any) -> None:
    url = _saved(HOURS)
    history, events = _proposed(url)

    settled = _answer(history, events, approve(events))

    assert "now *Busy rooms*" in text(settled), text(settled)
    assert tool_calls(settled) == []
    after = _client(AUTH).get(url).json()
    assert (after["version"], after["title"]) == (2, "Busy rooms")


@pytest.mark.parametrize("reloaded", [False, True])
def test_a_refused_update_leaves_the_widget_as_it_was(people: Any, reloaded: bool) -> None:
    url = _saved(HOURS)
    before = _client(AUTH).get(url).json()
    history, events = _proposed(url)

    context = None if reloaded else [*POSTED, *_about(url)]
    settled = _answer(history, events, deny(events), context=context)

    assert "left the widget as it was" in text(settled), text(settled)
    assert _client(AUTH).get(url).json() == before


def test_an_update_of_a_widget_shared_while_the_card_waited_says_so(people: Any) -> None:
    url = _saved(HOURS)
    history, events = _proposed(url)
    assert _move(url, "shared").status_code == 200

    settled = _answer(history, events, approve(events))

    assert "The widget is as it was. The widget changed after you read it" in text(settled)
    assert _client(AUTH).get(url).json()["version"] == 1


def test_an_admin_updates_a_shared_widget_and_its_owner_keeps_it(people: Any) -> None:
    """The member shared it while an admin, and is one no longer."""
    membership = Membership.objects.filter(user=people["member"])
    membership.update(is_admin=True)
    url = _saved(HOURS, auth=MEMBER, scope="shared")
    membership.update(is_admin=False)

    refused = async_to_sync(partial(run, context=[*POSTED, *_about(url)], auth=MEMBER))(
        user_message(RENAMED)
    )
    assert "I cannot change this widget" in text(refused) and tool_calls(refused) == []

    history, events = _proposed(url)
    (card,) = interrupts(events)
    assert "everyone who sees it" in json.dumps(card)
    assert "it will be yours" not in json.dumps(card)
    _answer(history, events, approve(events), context=[*POSTED, *_about(url)])

    widget = Widget.objects.get()
    assert (widget.version, widget.scope, widget.owner) == (2, "shared", people["member"])
    assert _move(url, "personal").status_code == 200
    assert (_listed(MEMBER), _listed(AUTH)) == ({"Busy rooms": []}, {})


def test_a_change_with_no_new_heading_asks_for_one(people: Any) -> None:
    drive = async_to_sync(partial(run, context=[*POSTED, *_about(_saved(HOURS))]))

    events = drive(user_message("Change this widget."))

    assert "What should it say?" in text(events) and tool_calls(events) == []


@pytest.mark.parametrize(
    ("asked", "tools", "said"),
    [
        ("Can you update me on this widget?", ["read_widget"], "is a live widget"),
        ("change this widget's scope to shared", [], "What should it say?"),
        ("change this widget to a chart", [], "What should it say?"),
    ],
)
def test_a_request_that_names_no_heading_proposes_no_update(
    people: Any, asked: str, tools: list[str], said: str
) -> None:
    events = async_to_sync(partial(run, context=[*POSTED, *_about(_saved(HOURS))]))(
        user_message(asked)
    )

    assert (tool_calls(events), interrupts(events)) == (tools, [])
    assert said in text(events), text(events)


@pytest.mark.parametrize(
    "asked",
    ["Rename this widget to Busy rooms.", "please change the title of this widget to Busy rooms"],
)
def test_a_heading_may_be_asked_for_in_other_words(people: Any, asked: str) -> None:
    _, events = _proposed(_saved(HOURS), asked)

    assert json.loads(calls(events)[-1].raw_arguments)["title"] == "Busy rooms"


@pytest.mark.parametrize("asked", [HOURS, "draw my week"])
def test_a_snapshot_keeps_its_day_when_the_chat_is_asked_to_change_it(
    people: Any, asked: str
) -> None:
    message_id, _ = _draw(asked)
    url = f"{WIDGETS}{_save(message_id, mode='snapshot').json()['id']}/"
    before = _client(AUTH).get(url).json()

    events = async_to_sync(partial(run, context=[*POSTED, *_about(url)]))(user_message(RENAMED))

    assert (tool_calls(events), interrupts(events)) == (["read_widget"], [])
    assert "This widget is a snapshot" in text(events), text(events)
    assert _client(AUTH).get(url).json() == before


@pytest.mark.parametrize(
    ("made", "outcome", "said"),
    [
        ("Refresh it later.", "success", "I could not read it. Refresh it later."),
        ("somebody-else-s", "success", "I did not draw this widget"),
        ("room-hours", "failed", "I could not draw it again: no such component"),
    ],
)
def test_a_step_that_fails_before_the_card_proposes_nothing(
    made: str, outcome: str, said: str
) -> None:
    drawn = {"operations": [{"createSurface": {"surfaceId": made}}], "mode": "live"}
    steps = [("read_widget", made if " " in made else drawn, "success")]
    if outcome == "failed":
        steps += [("list_events", [], "success"), ("render_a2ui", "no such component", outcome)]
    names, returns, outcomes = zip(*steps, strict=True)
    turn = Turn(prompt=RENAMED, names=names, returns=returns, outcomes=outcomes)

    (answer,) = _change_widget_script(turn, {"update_widget"}, "")

    assert said in answer


def _pressed(
    event_id: int, answer: Callable[[list[dict[str, Any]]], list[dict[str, Any]]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A press on the chat's own surface, then its approval card answered, as the page does."""
    action = CLICK | {
        "surfaceId": "longest-bookings",
        "sourceComponentId": "to-backlog",
        "timestamp": "2026-08-10T09:00:00Z",
        "context": {"event_id": event_id},
    }
    drive = async_to_sync(partial(run, context=POSTED))
    asked = drive(forwarded={"a2uiAction": {"userAction": action}}, run_id="run-pressed")
    turn = {
        "id": f"a2ui-action-user-{hashlib.sha256(b'run-pressed').hexdigest()}",
        "role": "user",
        "content": f"A2UI user action:\n{json.dumps(action, separators=(',', ':'))}",
    }
    return asked, drive(turn, *transcript(asked), resume=answer(asked))


@pytest.mark.parametrize(
    ("answer", "moved", "said"),
    [(approve, True, "Audit is back in the backlog"), (deny, False, "left it where it was")],
)
def test_a_button_pressed_in_the_chat_itself_asks_then_reports(
    people: Any, answer: Any, moved: bool, said: str
) -> None:
    event = Event.objects.get(title="Audit")

    asked, settled = _pressed(event.pk, answer)

    (call,) = calls(asked)
    assert (call.name, call.arguments) == ("move_event", {"event_id": event.pk})
    assert len(interrupts(asked)) == 1
    event.refresh_from_db()
    assert (event.day is None) == moved
    assert said in text(settled), text(settled)


def test_a_button_whose_tool_the_agent_lacks_says_so() -> None:
    press = CLICK | {"context": {"event_id": 1}}

    (said,) = _pressed_script(Turn(prompt="", returns=()), set(), press)

    assert "move_event" in said


def test_a_page_that_cannot_say_what_is_on_it_is_not_drawn_as_an_empty_one(people: Any) -> None:
    drive = async_to_sync(partial(run, context=POSTED, tools=[READ_BOARD]))
    question = user_message(SCREEN)

    events = drive(*answered([question], drive(question), "Error: no board here"))

    assert calls(events) == []
    assert "I could not read what to draw: Error: no board here" in text(events)


def test_the_seeded_member_has_a_board_that_differs_from_the_admin_s(db: Any) -> None:
    call_command("seed_board", verbosity=0)

    def rooms(username: str) -> set[str]:
        booked = Event.objects.filter(owner__username=username, day__isnull=False)
        return set(booked.values_list("room", flat=True))

    assert rooms("member") and not rooms("member") <= rooms("demo")


def test_the_policy_itself_refuses_a_write_across_people_and_organisations(people: Any) -> None:
    """The routes look a widget up first, so only a direct question reaches these two refusals."""
    _saved(HOURS, title="Own")
    _saved(HOURS, scope="shared", title="Shared")
    from board.models import Widget

    own, shared = (Widget.objects.get(title=title) for title in ("Own", "Shared"))
    policy = Widget.widget_policy()

    def may(name: str, widget: Any) -> bool:
        request = RequestFactory().get("/")
        request.user = people[name]
        return policy.can_write(request, widget)

    assert (may("demo", own), may("demo", shared)) == (True, True)
    assert (may("member", own), may("stranger", shared)) == (False, False)
