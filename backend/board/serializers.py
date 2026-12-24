from __future__ import annotations

import datetime
from dataclasses import dataclass

from rest_framework import serializers
from rest_framework_dataclasses.serializers import DataclassSerializer

from board.models import Event


class EventSerializer(serializers.ModelSerializer):
    class Meta:
        model = Event
        fields = (
            "id",
            "title",
            "room",
            "day",
            "start_hour",
            "duration_hours",
            "position",
            "updated_at",
        )


class TeamEventSerializer(serializers.ModelSerializer):
    """What a colleague's calendar would show: whose it is, and no handle to change it by."""

    owner = serializers.CharField(source="owner.username")

    class Meta:
        model = Event
        fields = ("title", "owner", "room", "day", "start_hour", "duration_hours")


class SelectableEventSerializer(EventSerializer):
    """`EventSerializer`, narrowed to the fields a caller names in `?fields=`.

    Only the list renders through it, so a selection never reaches the result of a write."""

    def to_representation(self, instance: Event) -> dict[str, object]:
        rendered = super().to_representation(instance)
        selected = self._selected()
        if selected is None:
            return rendered
        # Refused, not skipped: the transport turns the error into a retry the model can act on.
        unknown = [name for name in selected if name not in rendered]
        if unknown:
            raise serializers.ValidationError(
                [f"Unknown field `{name}`." for name in unknown], code="unknown_field"
            )
        return {name: value for name, value in rendered.items() if name in selected}

    def _selected(self) -> list[str] | None:
        """The names `?fields=` asks for, or `None` without any or without a request."""
        request = self.context.get("request")
        query_params = getattr(request, "query_params", None)
        if query_params is None:
            return None
        raw = query_params.get("fields")
        if not raw:
            return None
        names = [name.strip() for name in str(raw).split(",") if name.strip()]
        return names or None


@dataclass
class MoveEventInput:
    """Put an event in a grid cell, or send it back to the backlog.

    Give both `day` and `start_hour` to schedule it, neither to unschedule it."""

    event_id: int
    day: datetime.date | None = None
    start_hour: int | None = None


class MoveEventInputSerializer(DataclassSerializer):
    class Meta:
        dataclass = MoveEventInput

    def validate(self, attrs: MoveEventInput) -> MoveEventInput:
        # `attrs` is the dataclass instance, not the dict a ModelSerializer passes.
        if (attrs.day is None) != (attrs.start_hour is None):
            raise serializers.ValidationError(
                "Pass both day and start_hour to schedule an event, or neither "
                "to move it back to the backlog."
            )
        if attrs.start_hour is not None and not 0 <= attrs.start_hour <= 23:
            raise serializers.ValidationError({"start_hour": "Must be between 0 and 23."})
        return attrs


@dataclass
class ReorderEventInput:
    """Move a backlog event in front of another one, or to the end of the list."""

    event_id: int
    before_event_id: int | None = None


class ReorderEventInputSerializer(DataclassSerializer):
    class Meta:
        dataclass = ReorderEventInput


@dataclass
class CreateEventInput:
    """Add an event. With no day and hour it lands in the backlog."""

    title: str
    room: str = ""
    day: datetime.date | None = None
    start_hour: int | None = None
    duration_hours: int = 1


class CreateEventInputSerializer(DataclassSerializer):
    class Meta:
        dataclass = CreateEventInput
