from __future__ import annotations

from typing import Any

from django_service_specs import ServiceConflict, ServiceError, ServiceNotFound

from board.acting import acting_hand, board_owner
from board.models import Event, EventChange
from board.serializers import CreateEventInput, MoveEventInput, ReorderEventInput


class SlotTaken(ServiceConflict):
    """Two events cannot hold the same cell of the grid."""


class UnknownEvent(ServiceNotFound):
    """No such event, or not this user's."""


# The member says *what kind* of failure it is, and every transport gets the
# distinction: `409` and `404` over HTTP, a readable tool error under the agent.
# That is the whole point of raising the framework-agnostic error rather than a
# DRF one — a DRF `APIException` would be correct over HTTP and an unhandled 500
# everywhere else.
#
# These were both plain `ServiceError` subclasses when this gallery was built,
# because there was nothing else to raise: every non-validation error mapped to a
# fixed `422` and a `status_code` attribute on the subclass was read by nobody.
# Writing that attribute here, watching a 422 come back, and going to look is what
# produced the two members — they arrived in drf-services 0.40.0.
#
# `UnknownEvent` answers the same way for "no such event" and "not yours", which is
# `owned_event` below: a `403` on a row you cannot see confirms that it exists.


def owned_event(user: Any, event_id: int) -> Event:
    """The board's event with this id; somebody else's raises as if it did not exist."""
    try:
        return Event.objects.get(pk=event_id, owner=board_owner(user))
    except Event.DoesNotExist:
        raise UnknownEvent(f"No event {event_id} belongs to you.") from None


def record_change(
    event: Event, action: EventChange.Action, *, user: Any, impersonator: Any
) -> None:
    """Names the actor behind the call, else the user; the spec's transaction holds both writes."""
    EventChange.objects.create(
        event=event,
        title=event.title,
        action=action,
        owner=board_owner(user),
        made_by=impersonator or acting_hand(user),
    )


def slot_is_free(*, user: Any, data: MoveEventInput | CreateEventInput) -> None:
    """A precondition of both writes: it aborts by raising, and returning False would not."""
    if data.day is None or data.start_hour is None:
        return
    clash = Event.objects.filter(owner=board_owner(user), day=data.day, start_hour=data.start_hour)
    if isinstance(data, MoveEventInput):
        clash = clash.exclude(pk=data.event_id)
    held = clash.first()
    if held is not None:
        raise SlotTaken(
            f"{data.day} at {data.start_hour}:00 is already held by {held.title!r}."
        )


def move_event(
    *, user: Any, data: MoveEventInput, impersonator: Any = None
) -> Event:
    """Put an event in a day and hour of the grid, or send it back to the backlog."""
    event = owned_event(user, data.event_id)
    event.day = data.day
    event.start_hour = data.start_hour
    written = ["day", "start_hour", "updated_at"]
    if data.day is None:
        event.position = _next_backlog_position(user)
        written.append("position")
    event.save(update_fields=written)
    record_change(event, EventChange.Action.MOVED, user=user, impersonator=impersonator)
    return event


def reorder_event(
    *, user: Any, data: ReorderEventInput, impersonator: Any = None
) -> Event:
    """Renumber the backlog so `event_id` sits directly before `before_event_id`."""
    event = owned_event(user, data.event_id)
    if event.day is not None:
        raise ServiceError("Only backlog events can be reordered.")
    backlog = [
        candidate
        for candidate in Event.objects.filter(owner=board_owner(user), day__isnull=True).order_by(
            "position", "id"
        )
        if candidate.pk != event.pk
    ]
    if data.before_event_id is None:
        backlog.append(event)
    else:
        anchor = owned_event(user, data.before_event_id)
        index = next(
            (i for i, candidate in enumerate(backlog) if candidate.pk == anchor.pk),
            len(backlog),
        )
        backlog.insert(index, event)
    for position, candidate in enumerate(backlog):
        if candidate.position != position:
            candidate.position = position
            candidate.save(update_fields=["position", "updated_at"])
    event.refresh_from_db()
    record_change(event, EventChange.Action.REORDERED, user=user, impersonator=impersonator)
    return event


def create_event(
    *, user: Any, data: CreateEventInput, impersonator: Any = None
) -> Event:
    """Add an event to the board, scheduled if given a day and hour, else in the backlog."""
    event = Event(
        owner=board_owner(user),
        title=data.title,
        room=data.room,
        day=data.day,
        start_hour=data.start_hour,
        duration_hours=data.duration_hours,
    )
    if data.day is None:
        event.position = _next_backlog_position(user)
    event.save()
    record_change(event, EventChange.Action.ADDED, user=user, impersonator=impersonator)
    return event


def _next_backlog_position(user: Any) -> int:
    positions = Event.objects.filter(owner=board_owner(user), day__isnull=True).values_list(
        "position", flat=True
    )
    return max(positions, default=-1) + 1
