from __future__ import annotations

from django_service_specs import (
    FieldMarking,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    SpecRegistry,
)
from django_spec_rest.service_specs.drf_permission_check import DRFPermissionCheck
from django_spec_rest.service_specs.serializer_presenter import SerializerPresenter
from django_spec_rest.service_specs.serializer_validator import SerializerValidator
from rest_framework.permissions import IsAuthenticated

from board.permissions import MayViewEvents
from board.selectors import list_colleagues, list_events, list_team_events
from board.serializers import (
    CreateEventInputSerializer,
    EventSerializer,
    MoveEventInputSerializer,
    ReorderEventInputSerializer,
    SelectableEventSerializer,
    TeamEventSerializer,
)
from board.services import create_event, move_event, reorder_event, slot_is_free

_signed_in = (DRFPermissionCheck([IsAuthenticated]),)
# What each field of a row is for, which the tool catalog carries to the chat: it
# draws a result as rows titled by the label and leaves the handle out. The model is
# told to name an event by its title too, and still receives the id to act on. HTTP
# names no audience, so the API's answers are unchanged.
_roles = {"id": FieldMarking.handle(), "title": FieldMarking.label()}
_rendered_event = SerializerPresenter(EventSerializer, field_audiences=_roles)

list_events_spec = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_events,
    # The selectable subclass, and only here: the writes below render through
    # `EventSerializer` itself, so a selection can narrow the board and never the
    # answer to a move. `shaped=True` because a `fields` selection decides which
    # keys a row has, so the declared output promises none of them.
    presenter=SerializerPresenter(
        SelectableEventSerializer, shaped=True, field_audiences=_roles
    ),
    permissions=_signed_in,
    # What a caller with no query string has to be told. Over HTTP `?fields=` is
    # just there for the serializer to read; the agent has no URL, so the
    # argument is declared on the spec as a shape -- one no callable names --
    # and the transport advertises it on the tool, and the presenter hands it to
    # the serializer as the query string of the request it renders under.
    # Declared on the spec rather than on the registry entry or the transport's
    # constructor so any transport handed this registry advertises the same
    # argument.
    #
    # The description says what a *row* has, and deliberately not what the
    # result looks like: the transport appends that on a list tool itself,
    # because the envelope a page arrives in is the transport's shape, not the
    # board's.
    shapes=Parameters.of(
        Parameter(
            "fields",
            "string",
            help=(
                "Comma-separated names of the event fields to return, for "
                "example `title,day`. Omit it for every field."
            ),
        ),
    ),
)

# The one read here that being signed in does not buy. An agent acting for a person needs both to
# hold the permission, so asking an agent that has it does not lend it to somebody who has not.
list_team_events_spec = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=list_team_events,
    presenter=SerializerPresenter(
        TeamEventSerializer, field_audiences={"title": FieldMarking.label()}
    ),
    permissions=(*_signed_in, MayViewEvents()),
)

# Not in the registry below, so neither the agent nor HTTP gets it: `agent/people.py` asks it for
# the `@` menu, through a spec so that the impersonation policy is asked as it is for the board.
list_colleagues_spec = SelectorSpec(
    kind=SelectorKind.LIST, selector=list_colleagues, permissions=_signed_in
)

move_event_spec = ServiceSpec(
    service=move_event,
    validator=SerializerValidator(MoveEventInputSerializer),
    # A state rule, on the spec, so it holds on both transports.
    preconditions=[slot_is_free],
    presenter=_rendered_event,
    permissions=_signed_in,
)

reorder_event_spec = ServiceSpec(
    service=reorder_event,
    validator=SerializerValidator(ReorderEventInputSerializer),
    presenter=_rendered_event,
    permissions=_signed_in,
    # The order of a backlog is its owner's own priority, so nobody sets it for them.
    allow_impersonation=False,
)

create_event_spec = ServiceSpec(
    service=create_event,
    validator=SerializerValidator(CreateEventInputSerializer),
    # The same precondition as the move, and one object is why: the rule is the
    # board's, so declaring it here is all it takes for a create to obey it on
    # both transports.
    preconditions=[slot_is_free],
    presenter=_rendered_event,
    permissions=_signed_in,
)

# The one declaration site. The agent takes the whole registry (`agent/server.py`),
# but HTTP names each operation, so one the pages need also gets a route in `board/views.py`.
registry = SpecRegistry()
registry.register("list_events", list_events_spec, tags=("read",))
registry.register("list_team_events", list_team_events_spec, tags=("read",))
registry.register("move_event", move_event_spec, tags=("write",))
registry.register("reorder_event", reorder_event_spec, tags=("write",))
registry.register("create_event", create_event_spec, tags=("write",))

# What the model reads to pick a tool. A spec's docstring is written for the next
# developer, so the agent's toolset takes these and never falls back to it.
descriptions = {
    "list_events": "Every event on the signed-in user's board, scheduled and in the backlog.",
    "list_team_events": (
        "What everyone in the user's organisation has scheduled, and whose each event is. "
        "Refused to anyone without permission to view events."
    ),
    "create_event": (
        "Add an event to the board: scheduled when given a day and an hour, "
        "otherwise in the backlog."
    ),
    "move_event": "Put an event in a day and hour of the grid, or send it back to the backlog.",
    "reorder_event": "Reorder the backlog so an event sits directly before another backlog event.",
}
