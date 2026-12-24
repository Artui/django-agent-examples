from __future__ import annotations

from django.contrib import admin
from django.db.models import Q, QuerySet
from django.http import HttpRequest

from board.models import (
    Event,
    EventChange,
    Membership,
    NamedAgent,
    Organisation,
    Skill,
    WorkItem,
)


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("title", "day", "start_hour", "duration_hours", "room", "owner")
    list_filter = ("room", "day")
    search_fields = ("title", "room")
    ordering = ("day", "start_hour", "position")
    fields = ("owner", "title", "room", "day", "start_hour", "duration_hours", "position")

    def get_queryset(self, request: HttpRequest) -> QuerySet[Event]:
        """Staff see their own events, as on every other surface; a superuser sees all of them."""
        queryset: QuerySet[Event] = super().get_queryset(request)
        if request.user.is_superuser:
            return queryset
        return queryset.filter(owner=request.user)


@admin.register(EventChange)
class EventChangeAdmin(admin.ModelAdmin):
    """A record: read here, written by the board's services alone."""

    list_display = ("made_at", "title", "action", "owner", "made_by")
    list_filter = ("action",)

    def get_queryset(self, request: HttpRequest) -> QuerySet[EventChange]:
        """Staff see their own board's changes and those they made; a superuser sees all."""
        queryset: QuerySet[EventChange] = super().get_queryset(request)
        if request.user.is_superuser:
            return queryset
        return queryset.filter(Q(owner=request.user) | Q(made_by=request.user))

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: EventChange | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: EventChange | None = None) -> bool:
        return False


@admin.register(Organisation)
class OrganisationAdmin(admin.ModelAdmin):
    list_display = ("name",)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "organisation", "is_admin")
    list_filter = ("organisation", "is_admin")


@admin.register(Skill)
class SkillAdmin(admin.ModelAdmin):
    list_display = ("name", "organisation", "owner", "enabled", "user_invocable", "model_invocable")
    list_filter = ("organisation", "enabled")
    search_fields = ("name", "description")


@admin.register(NamedAgent)
class NamedAgentAdmin(admin.ModelAdmin):
    """Where an agent is switched off, or on again once it has a sponsor who may answer for it."""

    list_display = ("handle", "organisation", "sponsor", "enabled", "paused_reason")
    list_filter = ("organisation", "enabled")
    readonly_fields = ("charter_failures",)


@admin.register(WorkItem)
class WorkItemAdmin(admin.ModelAdmin):
    """A record: `enqueue_work` alone writes one, since it checks who asks."""

    list_display = ("created_at", "agent", "task", "state", "reason", "requester_id")
    list_filter = ("state", "agent")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: WorkItem | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: WorkItem | None = None) -> bool:
        return False
