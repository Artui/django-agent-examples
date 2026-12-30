from __future__ import annotations

import datetime
import json
import uuid
from io import StringIO
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.test import Client, RequestFactory
from django.utils import timezone
from django_spec_agents import RunOutcome
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_tasks.models import SpecRun
from django_spec_tasks.worker.run_spec import run_spec

from agent import scripted
from board.models import Event, Membership, Organisation, Routine
from board.routine_policy import OwnRoutinesPolicy
from board.spec_tasks import SpecTasksQueue
from tests.wire import (
    AUTH,
    approve,
    deny,
    interrupts,
    run,
    text,
    tool_calls,
    transcript,
    user_message,
)


def _seed() -> Routine:
    call_command("seed_board", stdout=StringIO())
    return Routine.objects.get(name="Monday week review")


DUTY = "Weekday team check"


def _written() -> Any:
    """Every routine a person wrote, which leaves the seeded agent's own duty out."""
    return Routine.objects.filter(actor="")


def _fire_due() -> None:
    """One sweep, then the worker's half of each firing it enqueued, as `db_worker` would."""
    past = timezone.now() - datetime.timedelta(minutes=1)
    Routine.objects.filter(enabled=True).update(next_fire_at=past)
    call_command("run_due_routines", stdout=StringIO())
    for run_id in Routine.objects.exclude(last_run_id=None).values_list("last_run_id", flat=True):
        run_spec(run_id)


MEMBER = {"authorization": "Token member-token-not-a-secret"}


def _member() -> Any:
    return get_user_model().objects.get(username="member")


def _copy(routine: Routine, **changes: Any) -> Routine:
    """A second routine beside the seeded one, with `changes` applied."""
    clone = Routine.objects.get(pk=routine.pk)
    clone.pk = None
    for field, value in {"name": "Mine", **changes}.items():
        setattr(clone, field, value)
    clone.save()
    return clone


def _request(user: Any) -> Any:
    request = RequestFactory().get("/")
    request.user = user
    return request


def _names(response: Any) -> list[str]:
    return [row["name"] for row in json.loads(response.content)["routines"]]


def _thread_row(thread_id: str) -> dict[str, Any]:
    rows = json.loads(Client().get("/agent/threads/", headers=AUTH).content)["threads"]
    return next(row for row in rows if row["thread_id"] == thread_id)


@pytest.mark.django_db(transaction=True)
def test_the_seeded_routine_is_due_next_monday_at_eight_in_its_zone() -> None:
    routine = _seed()

    fires = routine.next_fire_at.astimezone(routine.get_timezone())

    assert (fires.weekday(), fires.time()) == (0, datetime.time(8, 0))
    assert routine.get_preapproved_tools()[0].destructive is True


@pytest.mark.django_db(transaction=True)
def test_a_firing_lands_a_thread_that_names_its_routine() -> None:
    routine = _seed()

    _fire_due()

    routine.refresh_from_db()
    assert routine.last_thread_id is not None
    row = _thread_row(routine.last_thread_id)
    assert row["routine"] == {"id": str(routine.pk), "name": "Monday week review"}


@pytest.mark.django_db(transaction=True)
def test_a_pre_approved_destructive_call_runs_unasked_and_is_recorded_as_the_routine_s() -> None:
    routine = _seed()

    _fire_due()

    routine.refresh_from_db()
    assert Event.objects.filter(title="Week review", start_hour=17).exists()
    assert _thread_row(routine.last_thread_id)["status"] != "waiting"
    tool = next(m for m in _messages(routine.last_thread_id) if m["role"] == "tool")
    assert tool["metadata"]["answered_by"] == f"routine:{routine.pk}"


@pytest.mark.django_db(transaction=True)
def test_a_gated_call_the_routine_was_not_granted_parks_under_needs_you() -> None:
    routine = _seed()
    Routine.objects.filter(pk=routine.pk).update(preapproved_tools=[])

    _fire_due()

    routine.refresh_from_db()
    assert not Event.objects.filter(title="Week review").exists()
    rows = json.loads(Client().get("/agents-home/inbox/", headers=AUTH).content)["threads"]
    row = next(row for row in rows if row["thread_id"] == routine.last_thread_id)
    assert (row["agent_id"], row["status"]) == ("board", "waiting")
    assert row["run_id"]


@pytest.mark.django_db(transaction=True)
def test_a_parked_firing_holds_the_next_one_back() -> None:
    routine = _seed()
    Routine.objects.filter(pk=routine.pk).update(preapproved_tools=[])
    _fire_due()
    routine.refresh_from_db()
    parked = routine.last_thread_id

    _fire_due()

    routine.refresh_from_db()
    assert routine.last_thread_id == parked


@pytest.mark.django_db(transaction=True)
def test_the_editor_pins_the_seeded_grant_as_the_mount_s_guard_does() -> None:
    _seed()
    body = {
        "name": "Friday booking",
        "prompt": "Book a wrap-up on Friday at 16:00",
        "schedule": {"kind": "weekly", "weekdays": [4], "at": "09:00"},
        "timezone": "Europe/London",
        "preapprovedTools": ["create_event"],
        "enabled": True,
    }
    client = Client()

    refused = client.post(
        "/agent/routines/",
        json.dumps(body),
        content_type="application/json",
        headers=AUTH,
    )
    body["confirmDestructive"] = ["create_event"]
    made = client.post(
        "/agent/routines/",
        json.dumps(body),
        content_type="application/json",
        headers=AUTH,
    )

    assert refused.status_code == 409, refused.content[:300]
    assert made.status_code == 201, made.content[:300]
    granted = json.loads(made.content)["preapprovedTools"]
    assert granted == [{"name": "create_event", "destructive": True}]


@pytest.mark.django_db(transaction=True)
def test_a_principal_who_left_the_organisation_has_the_routine_paused_not_fired() -> None:
    routine = _seed()
    Membership.objects.filter(user=routine.requester).delete()

    _fire_due()

    routine.refresh_from_db()
    assert (routine.enabled, routine.last_run_id) == (False, None)
    assert routine.paused_reason


@pytest.mark.django_db(transaction=True)
def test_the_editor_lists_each_member_only_their_own_routines() -> None:
    routine = _seed()
    _copy(routine, requester=_member())
    client = Client()

    theirs = client.get("/agent/routines/", headers=MEMBER)
    admin = client.get("/agent/routines/", headers=AUTH)

    assert _names(theirs) == ["Mine"]
    assert _names(admin) == ["Monday week review", DUTY], "and the duty of the agent they sponsor"


@pytest.mark.django_db(transaction=True)
def test_a_member_s_put_to_another_member_s_routine_is_a_404() -> None:
    routine = _seed()

    response = Client().put(
        f"/agent/routines/{routine.pk}/", "{}", content_type="application/json", headers=MEMBER
    )

    assert response.status_code == 404, response.content[:300]
    assert Routine.objects.get(pk=routine.pk).name == "Monday week review"


@pytest.mark.django_db(transaction=True)
def test_visible_is_the_callers_own_routines_in_their_organisation() -> None:
    routine = _seed()
    _copy(routine, requester=_member())
    elsewhere = Organisation.objects.create(name="Elsewhere")
    _copy(routine, name="Theirs", requester=_member(), organisation=elsewhere)
    policy = OwnRoutinesPolicy()

    seen = policy.visible(_request(_member()))

    assert [r.name for r in seen] == ["Mine"], "not demo's, and not one in another organisation"


@pytest.mark.django_db(transaction=True)
def test_visible_is_empty_without_a_membership_or_a_signed_in_user() -> None:
    routine = _seed()
    stranger = get_user_model().objects.create(username="stranger")
    _copy(routine, requester=stranger)
    policy = OwnRoutinesPolicy()

    for user in (stranger, AnonymousUser(), None):
        assert list(policy.visible(_request(user))) == [], user


@pytest.mark.django_db(transaction=True)
def test_can_write_refuses_another_organisation_another_principal_and_a_stranger() -> None:
    routine = _seed()
    member = _member()
    elsewhere = Organisation.objects.create(name="Elsewhere")
    abroad = _copy(routine, requester=member, organisation=elsewhere)
    duty = Routine(organisation_id=routine.organisation_id, requester=None)
    mine = _copy(routine, name="Own", requester=member)
    stranger = get_user_model().objects.create(username="stranger")
    policy = OwnRoutinesPolicy()
    request = _request(member)

    assert not policy.can_write(request, abroad), "another organisation"
    assert not policy.can_write(request, routine), "another member's"
    assert policy.can_write(request, mine)
    assert not policy.can_write(request, duty), "an agent's duty is its sponsor's"
    assert not policy.can_write(_request(stranger), mine), "no membership"
    assert not policy.can_write(_request(AnonymousUser()), mine), "not signed in"


@pytest.mark.django_db(transaction=True)
def test_a_principal_moved_to_another_organisation_has_the_routine_paused_not_fired() -> None:
    routine = _seed()
    elsewhere = Organisation.objects.create(name="Elsewhere")
    Membership.objects.filter(user=routine.requester).update(organisation=elsewhere)

    _fire_due()

    routine.refresh_from_db()
    assert (routine.enabled, routine.last_run_id) == (False, None)
    assert routine.paused_reason


@pytest.mark.django_db(transaction=True)
def test_an_inactive_principal_has_the_routine_paused_not_fired() -> None:
    routine = _seed()
    get_user_model().objects.filter(pk=routine.requester_id).update(is_active=False)

    _fire_due()

    routine.refresh_from_db()
    assert (routine.enabled, routine.last_run_id) == (False, None)
    assert routine.paused_reason


@pytest.mark.django_db(transaction=True)
def test_a_second_run_now_while_the_first_firing_is_pending_is_a_409() -> None:
    routine = _seed()
    url = f"/agent/routines/{routine.pk}/run/"
    client = Client()

    first = client.post(url, "{}", content_type="application/json", headers=AUTH)
    second = client.post(url, "{}", content_type="application/json", headers=AUTH)

    assert first.status_code == 202, first.content[:300]
    assert second.status_code == 409, second.content[:300]
    assert "not finished" in json.loads(second.content)["error"]


def _last_run(routine: Routine) -> dict[str, Any]:
    """The newest firing, as the routines list reads it."""
    response = Client().get(f"/agent/routines/{routine.pk}/runs/", headers=AUTH)
    return json.loads(response.content)["runs"][0]


def _no_answer(*_: Any) -> Any:
    raise RuntimeError("the model is down")


@pytest.mark.django_db(transaction=True)
def test_a_firing_whose_model_raised_is_listed_as_an_error(monkeypatch: Any) -> None:
    routine = _seed()
    monkeypatch.setattr(scripted, "_respond", _no_answer)

    _fire_due()

    last = _last_run(routine)
    assert (last["state"], last.get("outcome")) == ("finished", "error")


@pytest.mark.django_db(transaction=True)
def test_a_firing_that_answered_is_listed_as_completed() -> None:
    routine = _seed()

    _fire_due()

    last = _last_run(routine)
    assert (last["state"], last.get("outcome")) == ("finished", "completed")


@pytest.mark.django_db(transaction=True)
def test_a_parked_firing_is_listed_as_waiting_until_it_is_answered() -> None:
    routine = _seed()
    Routine.objects.filter(pk=routine.pk).update(preapproved_tools=[])
    _fire_due()
    parked = _last_run(routine)
    (held,) = _thread_row(parked["threadId"])["interrupts"]
    yes = {"interruptId": held["id"], "status": "resolved", "payload": {"approved": True}}

    async_to_sync(run)(*_messages(parked["threadId"]), resume=[yes], thread=parked["threadId"])

    assert (parked["state"], parked.get("outcome")) == ("finished", "waiting")
    assert Event.objects.filter(title="Week review").exists()
    answered = _last_run(routine)
    assert answered["state"] == "finished"
    assert "outcome" not in answered


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("state", "outcome"),
    [
        ("FAILED", RunOutcome.ERROR),
        ("OUTPUT_TOO_LARGE", RunOutcome.ERROR),
        ("PENDING", None),
        ("RUNNING", None),
        ("ABANDONED", None),
    ],
)
def test_the_queue_names_an_outcome_for_a_finished_run_alone(
    state: str, outcome: RunOutcome | None
) -> None:
    row = SpecRun.objects.create(
        binding="routines", spec_name="run_routine", params={}, state=state
    )

    assert SpecTasksQueue().outcome(str(row.pk)) is outcome


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("run_id", [str(uuid.uuid4()), "not-an-id"])
def test_the_queue_names_no_outcome_for_a_run_it_does_not_hold(run_id: str) -> None:
    assert SpecTasksQueue().outcome(run_id) is None


def test_a_run_pruned_while_it_is_read_has_no_outcome(db: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(SpecTasksQueue, "state", lambda *_: FiringState.FINISHED)

    assert SpecTasksQueue().outcome(str(uuid.uuid4())) is None


AUTHORING = {"list_routines", "create_routine", "update_routine", "pause_routine"}
RECAP = "set up a weekly recap"


@pytest.fixture
def offered(monkeypatch: Any) -> list[set[str]]:
    """The tools each model request was offered, in order."""
    seen: list[set[str]] = []
    respond = scripted._respond

    def spy(turn: Any, available: set[str], instructions: str = "") -> list[Any]:
        seen.append(available)
        return respond(turn, available, instructions)

    monkeypatch.setattr(scripted, "_respond", spy)
    return seen


@pytest.mark.django_db(transaction=True)
def test_a_person_s_run_is_offered_the_routine_tools(offered: list[set[str]]) -> None:
    _seed()

    async_to_sync(run)(user_message("hello"))

    assert AUTHORING <= offered[0]


@pytest.mark.django_db(transaction=True)
def test_a_routine_the_agent_writes_exists_only_once_its_card_is_approved() -> None:
    seeded = _seed()
    asked = user_message(RECAP)

    events = async_to_sync(run)(asked)

    assert tool_calls(events) == ["create_routine"]
    (card,) = interrupts(events)
    assert "Weekly recap" in json.dumps(card) and "every Fri at 16:00" in json.dumps(card)
    assert list(_written()) == [seeded], "nothing is written while the card waits"

    settled = async_to_sync(run)(asked, *transcript(events), resume=approve(events))

    assert text(settled).startswith("Created the routine 'Weekly recap'")
    made = Routine.objects.get(name="Weekly recap")
    assert (made.requester, made.agent_id) == (seeded.requester, "board")
    assert (made.organisation, made.enabled) == (seeded.organisation, True)
    listed = Client().get("/agent/routines/", headers=AUTH)
    assert sorted(_names(listed)) == ["Monday week review", DUTY, "Weekly recap"]


@pytest.mark.django_db(transaction=True)
def test_a_refused_card_writes_no_routine() -> None:
    seeded = _seed()
    asked = user_message(RECAP)
    events = async_to_sync(run)(asked)
    assert len(interrupts(events)) == 1

    settled = async_to_sync(run)(asked, *transcript(events), resume=deny(events))

    assert text(settled) == "No routine was written."
    assert list(_written()) == [seeded]


@pytest.mark.django_db(transaction=True)
def test_the_agent_lists_a_member_only_their_own_routines() -> None:
    _copy(_seed(), requester=_member())

    events = async_to_sync(run)(user_message("list my routines"), auth=MEMBER)

    assert tool_calls(events) == ["list_routines"]
    assert text(events) == "Your routines are Mine."


@pytest.mark.django_db(transaction=True)
def test_a_firing_is_not_offered_the_routine_tools(offered: list[set[str]]) -> None:
    routine = _seed()
    Routine.objects.filter(pk=routine.pk).update(prompt=RECAP)

    _fire_due()

    assert offered and not any(AUTHORING & available for available in offered)
    assert "create_event" in offered[0], "the firing keeps the board's own tools"
    assert _written().count() == 1


def _messages(thread_id: str) -> list[dict[str, Any]]:
    response = Client().get(f"/agent/threads/{thread_id}/", headers=AUTH)
    return json.loads(response.content)["messages"]


@pytest.mark.parametrize(
    ("prompt", "tool"),
    [
        ("book a routine checkup on Friday at 10", "create_event"),
        ("schedule a routine inspection tomorrow", "create_event"),
        ("book a routine for Friday", "create_event"),
        ("book a routine to see the dentist", "create_event"),
        ("move the routine review to Friday", None),
        ("set up a weekly recap", "create_routine"),
        ("create a routine", "create_routine"),
        ("create a routine that sums up the week", "create_routine"),
        ("list my routines", "list_routines"),
    ],
)
def test_the_offline_model_tells_a_routine_from_a_routine_booking(
    prompt: str, tool: str | None
) -> None:
    called = _first_calls(prompt)

    assert called == [tool] if tool else not AUTHORING & set(called)


def _first_calls(prompt: str) -> list[str]:
    """The tools the offline model calls first for `prompt`, with every board tool offered."""
    offered = AUTHORING | {"create_event", "list_events", "move_event"}
    parts = scripted._respond(scripted.Turn(prompt=prompt, returns=()), offered)
    return [call.name for part in parts if isinstance(part, dict) for call in part.values()]
