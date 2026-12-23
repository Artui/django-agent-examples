from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any

from django import forms
from django.db.models import QuerySet
from django_service_specs import (
    DataclassPresenter,
    FieldMarking,
    FormValidator,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    SpecRegistry,
)

from board.models import Event, EventChange
from board.services import record_change


class IsSignedIn(PermissionCheck):
    """The kernel's own check, so no transport has to bring DRF to decide who may call."""

    message = "Sign in to use the board."

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return bool(getattr(principal, "is_authenticated", False))


class EventForm(forms.Form):
    title = forms.CharField(max_length=120)
    room = forms.CharField(max_length=60, required=False)


@dataclass
class EventRow:
    """An event as every transport presents it: a handle, a label and one plain field."""

    id: Annotated[int, FieldMarking.handle()]
    title: Annotated[str, FieldMarking.label()]
    room: str


def add_event(*, user: Any, data: dict[str, Any], impersonator: Any = None) -> Event:
    event = Event.objects.create(owner=user, title=data["title"], room=data["room"])
    record_change(event, EventChange.Action.ADDED, user=user, impersonator=impersonator)
    return event


def events_of(*, user: Any, search: str = "") -> QuerySet[Event]:
    return Event.objects.filter(owner=user, title__icontains=search).order_by("id")


add_event_spec = ServiceSpec(
    service=add_event,
    permissions=[IsSignedIn()],
    validator=FormValidator(EventForm),
    presenter=DataclassPresenter(EventRow),
)

list_events_spec = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=events_of,
    permissions=[IsSignedIn()],
    reads=Parameters.of(Parameter("search", "string", help="Part of the title, in any case.")),
    presenter=DataclassPresenter(EventRow),
)

DESCRIPTIONS = {
    "add_event": "Add an event to the acting user's backlog.",
    "list_events": "The acting user's events whose title holds the search.",
}

portable_specs = SpecRegistry()
portable_specs.register("add_event", add_event_spec)
portable_specs.register("list_events", list_events_spec)
