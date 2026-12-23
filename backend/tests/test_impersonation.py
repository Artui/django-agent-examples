from __future__ import annotations

import re
from io import StringIO
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.test import AsyncClient, Client, RequestFactory
from django.urls import reverse
from django_service_specs import dispatch

from board.models import Event, EventChange
from board.specs import create_event_spec
from support.access import may_impersonate
from support.context import impersonation
from support.models import Impersonation
from tests.people import MEMBER_AUTH, signed_in, staff_and_customer, switch, titles
from tests.wire import AUTH

pytestmark = pytest.mark.django_db


@pytest.fixture
def people() -> tuple[Any, Any]:
    return staff_and_customer()


def _start(client: Client, pk: int) -> Any:
    return client.post(reverse("support-start", args=[pk]))


def test_staff_start_and_stop_viewing_as_a_customer(people: tuple[Any, Any]) -> None:
    demo, member = people
    client = signed_in(demo)

    assert _start(client, member.pk).url == "/board/"
    assert Impersonation.objects.get().subject == member

    assert client.post("/support/stop/").url == "/board/"
    assert not Impersonation.objects.exists()


def test_someone_who_is_not_staff_reaches_neither_the_page_nor_the_start(
    people: tuple[Any, Any],
) -> None:
    _, member = people
    other = get_user_model().objects.create(username="other")
    client = signed_in(member)

    assert client.get("/support/").status_code == 403
    assert _start(client, other.pk).status_code == 403
    assert not Impersonation.objects.exists()


@pytest.mark.parametrize(
    "flags", [{"is_staff": True}, {"is_superuser": True}, {"is_active": False}, None, "self"]
)
def test_staff_may_not_pick_staff_a_superuser_themselves_or_the_deactivated(
    people: tuple[Any, Any], flags: Any
) -> None:
    """A missing person is refused in the same words as one who may not be picked."""
    demo, _ = people
    if flags == "self":
        pk = demo.pk
    elif flags is None:
        pk = 9999
    else:
        pk = get_user_model().objects.create(username="other", **flags).pk

    refused = _start(signed_in(demo), pk)

    missing = _start(signed_in(demo), 12345)
    assert refused.status_code == missing.status_code == 403
    assert _body(refused) == _body(missing)
    assert not Impersonation.objects.exists()


def test_the_policy_reads_both_people_again(people: tuple[Any, Any]) -> None:
    """The kernel hands it the objects a run began with, which still say yes."""
    demo, member = people
    assert may_impersonate(demo, member)

    get_user_model().objects.filter(pk=demo.pk).update(is_active=False)
    assert not may_impersonate(demo, member)

    get_user_model().objects.filter(pk=demo.pk).update(is_active=True)
    get_user_model().objects.filter(pk=member.pk).update(is_staff=True)
    assert not may_impersonate(demo, member)


def test_a_get_changes_nothing(people: tuple[Any, Any]) -> None:
    demo, member = people
    client = signed_in(demo)

    assert client.get(reverse("support-start", args=[member.pk])).status_code == 405
    assert not Impersonation.objects.exists()

    switch(demo, member)
    assert client.get("/support/stop/").status_code == 405
    assert Impersonation.objects.exists()


def test_start_and_stop_need_the_csrf_token_their_page_carries(people: tuple[Any, Any]) -> None:
    demo, member = people
    client = signed_in(demo, enforce_csrf_checks=True)
    begin = reverse("support-start", args=[member.pk])

    assert client.post(begin).status_code == 403
    assert not Impersonation.objects.exists()

    token = client.get("/support/").context["csrf_token"]
    assert client.post(begin, {"csrfmiddlewaretoken": str(token)}).status_code == 302
    assert client.post("/support/stop/").status_code == 403
    assert Impersonation.objects.exists()


@pytest.mark.parametrize(
    ("page", "is_staff"),
    [("/board/", True), ("/board/add/", True), ("/support/", True), ("/board/", False)],
)
def test_the_banner_s_own_stop_button_works(
    people: tuple[Any, Any], page: str, is_staff: bool
) -> None:
    """Posts the form as drawn: a token read from the context hides a form that has none."""
    demo, member = people
    switch(demo, member)
    get_user_model().objects.filter(pk=demo.pk).update(is_staff=is_staff)
    client = signed_in(demo, enforce_csrf_checks=True)

    drawn = _body(client.get(page)).split('action="/support/stop/">', 1)[1].split("</form>")[0]
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', drawn)

    assert token is not None
    assert client.post("/support/stop/", {"csrfmiddlewaretoken": token[1]}).status_code == 302
    assert not Impersonation.objects.exists()


def test_someone_not_signed_in_is_sent_to_sign_in(people: tuple[Any, Any]) -> None:
    _, member = people

    for answer in (Client().get("/support/"), _start(Client(), member.pk), Client().get("/board/")):
        assert answer.status_code == 302
        assert answer.url.startswith("/demo-login/?next=")


def test_somebody_who_lost_their_rights_is_refused_but_can_still_stop(
    people: tuple[Any, Any],
) -> None:
    demo, member = people
    switch(demo, member)
    get_user_model().objects.filter(pk=demo.pk).update(is_staff=False)
    client = signed_in(demo)

    refused = client.get("/board/")
    assert refused.status_code == 403
    assert "/support/stop/" in _body(refused), "the refused page offers the way out"
    assert "Lab supplies" not in _body(refused)

    client.post("/support/stop/")
    assert "Staff standup" in _body(client.get("/board/"))


def test_a_page_refused_after_the_subject_is_seated_still_finds_the_switch(
    people: tuple[Any, Any],
) -> None:
    """django-spec-html puts the subject on `request.user` before its view renders or refuses."""
    demo, member = people
    switch(demo, member)
    request = RequestFactory().get("/board/")
    request.session, request.user = signed_in(demo).session, member

    assert impersonation(request)["impersonation"]().actor == demo


def test_the_page_shows_the_customer_s_rows_under_a_banner_until_stopped(
    people: tuple[Any, Any],
) -> None:
    demo, member = people
    client = signed_in(demo)
    assert "Signed in as" not in _body(client.get("/board/"))
    _start(client, member.pk)

    shown = _body(client.get("/board/"))

    assert "Lab supplies" in shown and "Staff standup" not in shown
    assert "Signed in as demo, viewing member's board" in shown
    assert "/support/stop/" in shown

    client.post("/support/stop/")
    shown = _body(client.get("/board/"))
    assert "Staff standup" in shown and "Lab supplies" not in shown


def test_the_api_lists_the_customer_s_rows_until_stopped(people: tuple[Any, Any]) -> None:
    demo, member = people
    assert _listed() == ["Staff standup"]

    switch(demo, member)
    assert _listed() == ["Lab supplies", "Lab keys"]

    signed_in(demo).post("/support/stop/")
    assert _listed() == ["Staff standup"]


def test_the_api_says_who_is_viewing_whom_even_when_the_policy_refuses(
    people: tuple[Any, Any],
) -> None:
    demo, member = people
    api = Client(headers=AUTH)

    assert api.get("/api/impersonation/").content == b"null"

    switch(demo, member)
    get_user_model().objects.filter(pk=demo.pk).update(is_staff=False)
    assert api.get("/api/events/").status_code == 403
    assert api.get("/api/impersonation/").json() == {"actor": "demo", "subject": "member"}
    assert Client(headers=MEMBER_AUTH).get("/api/impersonation/").json() is None
    assert Client().get("/api/impersonation/").status_code == 401


def test_nothing_a_client_sends_names_the_actor_or_the_subject(people: tuple[Any, Any]) -> None:
    demo, member = people
    names = {"actor": demo.pk, "subject": member.pk, "user": member.pk, "principal": member.pk}
    headers = {**AUTH, "x-impersonate": str(member.pk), "x-subject": "member"}
    api = Client(headers=headers)

    listed = api.get("/api/events/", names)
    assert [row["title"] for row in listed.json()] == ["Staff standup"]
    body = {"title": "Mine", "owner": member.pk, "impersonator": member.pk, **names}
    api.post("/api/events/", body, content_type="application/json")
    assert "Mine" not in titles(member)
    assert not EventChange.objects.exclude(made_by=demo).exists()

    page = signed_in(demo)
    page.post("/board/add/", {"title": "Also mine", "room": "", **body})
    assert "Also mine" not in titles(member) and "Mine" not in titles(member)
    assert "Lab supplies" not in _body(page.get("/board/", names, headers=headers))


def test_the_backlog_s_order_is_the_customer_s_alone(people: tuple[Any, Any]) -> None:
    demo, member = people
    supplies, keys = Event.objects.filter(owner=member).order_by("position")
    body = {"event_id": keys.pk, "before_event_id": supplies.pk}

    switch(demo, member)
    refused = Client(headers=AUTH).post(
        "/api/events/reorder/", body, content_type="application/json"
    )
    assert refused.status_code == 403
    assert titles(member) == ["Lab supplies", "Lab keys"]
    assert not EventChange.objects.exists()

    own = Client(headers=MEMBER_AUTH).post(
        "/api/events/reorder/", body, content_type="application/json"
    )
    assert own.status_code == 200
    assert titles(member) == ["Lab keys", "Lab supplies"]
    assert _changes() == [("Lab keys", "reordered", "member", "member")]


def test_a_change_names_who_really_made_it(people: tuple[Any, Any]) -> None:
    demo, member = people
    keys = Event.objects.get(title="Lab keys")
    move = {"event_id": keys.pk, "day": "2026-08-14", "start_hour": 9}
    switch(demo, member)

    signed_in(demo).post("/board/add/", {"title": "By page", "room": ""})
    Client(headers=AUTH).post("/api/events/move/", move, content_type="application/json")
    Client(headers=MEMBER_AUTH).post(
        "/api/events/", {"title": "By member"}, content_type="application/json"
    )

    assert _changes() == [
        ("By page", "added", "member", "demo"),
        ("Lab keys", "moved", "member", "demo"),
        ("By member", "added", "member", "member"),
    ]


def test_the_write_and_its_record_commit_together(
    people: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    demo, _ = people

    def fail(**values: Any) -> None:
        raise RuntimeError("no record")

    monkeypatch.setattr(EventChange.objects, "create", fail)
    with pytest.raises(RuntimeError, match="no record"):
        dispatch(create_event_spec, principal=demo, arguments={"title": "Unrecorded"})
    assert titles(demo) == ["Staff standup"]


def test_stop_ends_only_one_s_own_switch(people: tuple[Any, Any]) -> None:
    demo, member = people
    colleague = get_user_model().objects.create(username="colleague", is_staff=True)
    switch(demo, member)
    switch(colleague, member)

    signed_in(demo).post("/support/stop/")

    assert [switch.actor for switch in Impersonation.objects.all()] == [colleague]


def test_the_admin_shows_one_s_own_records_and_changes_none(people: tuple[Any, Any]) -> None:
    """Every model permission is given, so what refuses is the admin's own rule."""
    demo, member = people
    colleague = get_user_model().objects.create(username="colleague", is_staff=True)
    demo.user_permissions.set(Permission.objects.filter(content_type__app_label="board"))
    for title, owner, made_by in (
        ("Own", demo, demo),
        ("Made for a customer", member, demo),
        ("A colleague's", colleague, colleague),
    ):
        EventChange.objects.create(title=title, action="added", owner=owner, made_by=made_by)
    client = signed_in(demo)
    listed = reverse("admin:board_eventchange_changelist")

    shown = client.get(listed).context["cl"].queryset
    assert {row.title for row in shown} == {"Own", "Made for a customer"}

    own = EventChange.objects.get(title="Own")
    assert client.post(reverse("admin:board_eventchange_delete", args=[own.pk])).status_code == 403
    change = reverse("admin:board_eventchange_change", args=[own.pk])
    assert client.post(change, {"title": "Rewritten"}).status_code == 403


def test_the_support_page_lists_customers_and_no_colleague_s_changes(
    people: tuple[Any, Any],
) -> None:
    demo, member = people
    boss = get_user_model().objects.create(username="boss", is_staff=True)
    for owner, title in ((member, "Customer row"), (boss, "Colleague row"), (demo, "Own row")):
        EventChange.objects.create(title=title, action="added", owner=owner, made_by=owner)

    shown = _body(signed_in(demo).get("/support/"))

    assert reverse("support-start", args=[member.pk]) in shown
    assert reverse("support-start", args=[boss.pk]) not in shown
    assert "Customer row" in shown and "Own row" in shown and "Colleague row" not in shown


@pytest.mark.django_db(transaction=True)
def test_the_explain_button_refuses_a_customer_s_event_and_the_team_s_brief_answers() -> None:
    """The answers do not follow the switch: one asks for an own event, one for a colleague's."""
    call_command("seed_board", stdout=StringIO())
    users = get_user_model().objects
    switch(users.get(username="demo"), users.get(username="member"))
    event = Event.objects.get(title="Lab session")

    assert _answer("/answers/answers/explain-event/", event) == 404
    assert _answer("/answers/team/answers/event-brief/", event) == 200


def _answer(path: str, event: Event) -> int:
    async def ask() -> int:
        response = await AsyncClient().post(
            path, {"subject": str(event.pk)}, content_type="application/json", headers=AUTH
        )
        if response.streaming:
            async for _ in response.streaming_content:
                pass
        return response.status_code

    return async_to_sync(ask)()


def _body(response: Any) -> str:
    return response.content.decode()


def _listed() -> list[str]:
    return [row["title"] for row in Client(headers=AUTH).get("/api/events/").json()]


def _changes() -> list[tuple[str, str, str, str]]:
    rows = EventChange.objects.order_by("pk").select_related("owner", "made_by")
    return [(row.title, row.action, row.owner.username, row.made_by.username) for row in rows]
