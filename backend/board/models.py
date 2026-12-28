from __future__ import annotations

from typing import Any

from django.conf import settings
from django.db import models
from django_spec_agents.contrib.agent_users.agent_user_resolver import AgentUserResolver
from django_spec_agents.named_agents import AbstractNamedAgent, NamedAgentPolicy
from django_spec_agents.routines import AbstractRoutine, RoutinePolicy, RoutineSweep
from django_spec_agents.skills import AbstractSkill, SkillPolicy
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.abstract_widget_pin import AbstractWidgetPin
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.work_items import AbstractWorkItem, WorkQueue


class Event(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="events",
        on_delete=models.CASCADE,
    )
    title = models.CharField(max_length=120)
    room = models.CharField(max_length=60, blank=True)
    # Both null means the backlog; the two are set together.
    day = models.DateField(null=True, blank=True)
    start_hour = models.PositiveSmallIntegerField(null=True, blank=True)
    duration_hours = models.PositiveSmallIntegerField(default=1)
    # Backlog order, kept while scheduled so that a round trip keeps its place.
    position = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("day", "start_hour", "position", "id")
        indexes = [models.Index(fields=["owner", "day", "start_hour"])]

    def __str__(self) -> str:
        if self.day is None:
            return f"{self.title} (backlog)"
        return f"{self.title} on {self.day} at {self.start_hour}:00"

    @property
    def scheduled(self) -> bool:
        return self.day is not None and self.start_hour is not None


class EventChange(models.Model):
    """One write to a board and who really made it, which differs from the owner under support."""

    class Action(models.TextChoices):
        ADDED = "added"
        MOVED = "moved"
        REORDERED = "reordered"

    event = models.ForeignKey(
        Event, null=True, related_name="changes", on_delete=models.SET_NULL
    )
    # Kept, so the record still says what it was about once the event is gone.
    title = models.CharField(max_length=120)
    action = models.CharField(max_length=20, choices=Action)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.CASCADE
    )
    # Restricted: deleting the person named here would take the answer with them.
    made_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", on_delete=models.RESTRICT
    )
    made_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-made_at", "-pk")

    def __str__(self) -> str:
        return f"{self.title} {self.action} by {self.made_by}"


class Organisation(models.Model):
    """The tenant a skill is shared in: the smallest one that makes "company skill" honest."""

    name = models.CharField(max_length=120)

    def __str__(self) -> str:
        return self.name


class Membership(models.Model):
    """A user's one organisation and whether they administer it, which decides company writes."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, related_name="membership", on_delete=models.CASCADE
    )
    organisation = models.ForeignKey(
        Organisation, related_name="memberships", on_delete=models.CASCADE
    )
    is_admin = models.BooleanField(default=False)

    def __str__(self) -> str:
        role = "admin" if self.is_admin else "member"
        return f"{self.user} ({role} of {self.organisation})"


class Skill(AbstractSkill):
    """A stored skill in one organisation: personal with an `owner`, the company's without one."""

    organisation = models.ForeignKey(Organisation, related_name="skills", on_delete=models.CASCADE)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        related_name="skills",
        on_delete=models.CASCADE,
    )

    class Meta:
        ordering = ("organisation", "name", "pk")
        # Two, because a null owner is never equal to another.
        constraints = [
            models.UniqueConstraint(
                fields=("organisation", "owner", "name"), name="board_skill_personal_name"
            ),
            models.UniqueConstraint(
                fields=("organisation", "name"),
                condition=models.Q(owner__isnull=True),
                name="board_skill_company_name",
            ),
        ]

    def __str__(self) -> str:
        scope = "company" if self.owner_id is None else f"personal to {self.owner}"
        return f"/{self.name} ({scope})"

    @classmethod
    def skill_policy(cls) -> SkillPolicy[Skill] | None:
        from board.skill_policy import OrganisationSkillPolicy

        return OrganisationSkillPolicy()


class NamedAgent(AbstractNamedAgent):
    """An agent with an identity and permissions of its own, which one admin answers for."""

    organisation = models.ForeignKey(
        Organisation, related_name="named_agents", on_delete=models.CASCADE
    )
    # Null stops the agent rather than deleting it, so its record outlives whoever answered for it.
    sponsor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, related_name="+", on_delete=models.SET_NULL
    )

    class Meta:
        ordering = ("handle",)

    def __str__(self) -> str:
        return f"@{self.handle}"

    @classmethod
    def agent_policy(cls) -> NamedAgentPolicy[NamedAgent] | None:
        from board.named_agent_policy import OrganisationAgentPolicy

        return OrganisationAgentPolicy()

    @classmethod
    def identity_resolver(cls) -> AgentUserResolver:
        return AgentUserResolver()


class WorkItem(AbstractWorkItem):
    """One task handed to a named agent, run by the same worker a routine's firing is."""

    class Meta(AbstractWorkItem.Meta):
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return f"@{self.agent}: {self.task[:60]} ({self.state})"

    @classmethod
    def named_agent_model(cls) -> type[NamedAgent]:
        return NamedAgent

    @classmethod
    def work_queue(cls) -> WorkQueue:
        from board.spec_tasks import work_queue

        return work_queue


class Routine(AbstractRoutine):
    """A stored prompt, for the member who wrote it or, with no requester, an agent's own duty."""

    organisation = models.ForeignKey(
        Organisation, related_name="routines", on_delete=models.CASCADE
    )

    class Meta:
        ordering = ("organisation", "name", "pk")

    def __str__(self) -> str:
        runs_as = " for ".join(filter(None, [self.actor, str(self.requester or "")]))
        return f"{self.name} ({runs_as})"

    @classmethod
    def named_agent_model(cls) -> type[NamedAgent]:
        """The model `WorkItem` names too: a mount refuses two that disagree."""
        return NamedAgent

    @classmethod
    def routine_policy(cls) -> RoutinePolicy[Routine] | None:
        from board.routine_policy import OwnRoutinesPolicy

        return OwnRoutinesPolicy()

    @classmethod
    def routine_sweep(cls) -> RoutineSweep | None:
        from board.spec_tasks import routine_sweep

        return routine_sweep

    @classmethod
    def thread_waits(cls, thread_id: str, principal: Any) -> bool:
        """A thread parked on a person holds the next firing back, or two would wait on one card."""
        from board.spec_tasks import thread_waits

        return thread_waits(thread_id, principal)


class Widget(AbstractWidget):
    """A drawn surface a person kept: their own, or with `scope` shared, their organisation's."""

    organisation = models.ForeignKey(
        Organisation, null=True, blank=True, related_name="widgets", on_delete=models.CASCADE
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="widgets", on_delete=models.CASCADE
    )

    class Meta:
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return f"{self.title} ({self.scope}, {self.owner})"

    @classmethod
    def widget_policy(cls) -> WidgetPolicy[Widget] | None:
        from board.widget_policy import OrganisationWidgetPolicy

        return OrganisationWidgetPolicy()


class WidgetPin(AbstractWidgetPin):
    """One person's pin of a widget they can see, which nobody else's list shows."""

    widget = models.ForeignKey(Widget, related_name="pins", on_delete=models.CASCADE)

    class Meta(AbstractWidgetPin.Meta):
        pass
