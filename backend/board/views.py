from __future__ import annotations

from django_spec_rest import (
    ActionSerializerResolver,
    SelectorListMixin,
    ServiceCreateMixin,
    service_action,
)
from rest_framework.viewsets import GenericViewSet

from board.models import Event
from board.serializers import EventSerializer
from board.specs import registry
from support.principal import ImpersonationMixin


class EventViewSet(
    ImpersonationMixin,
    SelectorListMixin,
    ServiceCreateMixin,
    ActionSerializerResolver,
    GenericViewSet,
):
    queryset = Event.objects.all()
    serializer_class = EventSerializer
    action_specs = {
        "list": registry.get("list_events").spec,
        "create": registry.get("create_event").spec,
    }

    @service_action(registry.get("move_event").spec, detail=False, methods=["post"])
    def move(self, request):
        """Put an event in a grid cell, or send it back to the backlog."""

    @service_action(registry.get("reorder_event").spec, detail=False, methods=["post"])
    def reorder(self, request):
        """Move a backlog event in front of another one."""
