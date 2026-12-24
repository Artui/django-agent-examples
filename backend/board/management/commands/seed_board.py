from __future__ import annotations

import datetime
from typing import Any
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand
from django.utils import timezone
from django_spec_agents.contrib.agent_users.models import AgentUser
from django_spec_agents.routines import WeeklySchedule, next_fire_at, schedule_to_json
from rest_framework.authtoken.models import Token

from board.models import Event, Membership, NamedAgent, Organisation, Routine, Skill

DEMO_USERNAME = "demo"
# A fixed, obviously-fake token so the frontends can ship a working default and
# the gallery needs no setup step. Nothing here is a secret; the database is a
# local SQLite file seeded from this command.
DEMO_TOKEN = "demo-token-not-a-secret"
# A second person in the demo user's organisation who is not its admin, so the
# skill policy has someone to refuse: run a Vite app with `VITE_DEMO_TOKEN` set to this.
MEMBER_USERNAME = "member"
MEMBER_TOKEN = "member-token-not-a-secret"
ORGANISATION = "Demo Co"
COMPANY_SKILL = {
    "name": "meeting-brief",
    "description": "Brief me before a meeting: who, what, and what to bring.",
    "body": "Answer in three short lines: who is in the room, what is decided, what to bring.",
}

# The demo user's one routine: each Monday morning it books the week's review.
# `create_event` is gated on the board mount, so the grant is pinned destructive and
# each firing's booking runs unasked, recorded on its thread as the routine's.
ROUTINE = {
    "name": "Monday week review",
    "agent_id": "board",
    "prompt": "Book a week review on Monday at 17:00",
    "timezone": "Europe/London",
    "preapproved_tools": [{"name": "create_event", "destructive": True}],
}
ROUTINE_SCHEDULE = WeeklySchedule(weekdays=frozenset({0}), at=datetime.time(8, 0))

# An agent with a user of its own. It may read the whole team's week, which `member` may not, so
# `member` asking it for that is refused. The charter is all it may do when nobody asked it.
AGENT_HANDLE = "triage"
AGENT = {
    "agent_id": "board",
    "identity_key": AGENT_HANDLE,
    "charter_tools": ["list_team_events"],
}
AGENT_PERMISSION = "view_event"

# The agent's own duty, for nobody: the demo user, its sponsor, owns the threads and may stop it.
DUTY = {
    "name": "Weekday team check",
    "agent_id": "board",
    "prompt": "How busy is the team this week?",
    "timezone": "Europe/London",
}
DUTY_SCHEDULE = WeeklySchedule(weekdays=frozenset(range(5)), at=datetime.time(8, 30))

SCHEDULED = [
    ("Standup", 0, 9, 1, "Aurora"),
    ("Design review", 0, 14, 2, "Aurora"),
    ("Sprint planning", 1, 10, 2, "Basalt"),
    ("1:1 with Sam", 1, 16, 1, ""),
    ("Architecture sync", 2, 11, 1, "Basalt"),
    ("Customer call", 3, 9, 1, "Aurora"),
    ("Release checklist", 3, 15, 1, ""),
    ("Retro", 4, 16, 1, "Basalt"),
]

BACKLOG = [
    "Write the release notes",
    "Review the migration plan",
    "Draft the onboarding doc",
    "Book the offsite room",
]

# The member's own week, in a room the demo user never books, so a widget the admin shares
# shows each of them something else.
MEMBER_SCHEDULED = [
    ("Lab session", 1, 13, 3, "Cobalt"),
    ("Reading hour", 3, 10, 1, "Aurora"),
]
MEMBER_BACKLOG = ["Order the lab supplies"]


class Command(BaseCommand):
    help = "Seed the demo user, token and scheduling board."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete the demo user's and the member's events before seeding.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        user_model = get_user_model()
        user, created = user_model.objects.get_or_create(
            username=DEMO_USERNAME,
            defaults={
                "email": "demo@example.com",
                "is_active": True,
                "is_staff": True,
                "is_superuser": True,
            },
        )
        if created:
            user.set_unusable_password()
            user.save(update_fields=["password"])
        # `get_or_create` defaults apply only on creation, so promote a user seeded earlier.
        elif not (user.is_staff and user.is_superuser):
            user.is_staff = True
            user.is_superuser = True
            user.save(update_fields=["is_staff", "is_superuser"])
        Token.objects.get_or_create(user=user, defaults={"key": DEMO_TOKEN})
        member = _seed_organisation(user_model, user)

        if options["reset"]:
            Event.objects.filter(owner__in=[user, member]).delete()

        _seed_events(user, SCHEDULED, BACKLOG)
        _seed_events(member, MEMBER_SCHEDULED, MEMBER_BACKLOG)

        total = Event.objects.filter(owner=user).count()
        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {total} events for {DEMO_USERNAME}. "
                f"API token: {Token.objects.get(user=user).key}"
            )
        )


def _monday_of_this_week() -> datetime.date:
    today = datetime.date.today()
    return today - datetime.timedelta(days=today.weekday())


def _seed_events(
    owner: Any, scheduled: list[tuple[str, int, int, int, str]], backlog: list[str]
) -> None:
    monday = _monday_of_this_week()
    for title, day_offset, hour, duration, room in scheduled:
        Event.objects.get_or_create(
            owner=owner,
            title=title,
            defaults={
                "day": monday + datetime.timedelta(days=day_offset),
                "start_hour": hour,
                "duration_hours": duration,
                "room": room,
            },
        )
    for position, title in enumerate(backlog):
        Event.objects.get_or_create(owner=owner, title=title, defaults={"position": position})


def _seed_organisation(user_model: Any, admin: Any) -> Any:
    """One organisation, the demo user its admin, and the plain member, whom it returns."""
    organisation, _ = Organisation.objects.get_or_create(name=ORGANISATION)
    Membership.objects.get_or_create(
        user=admin, defaults={"organisation": organisation, "is_admin": True}
    )
    member, created = user_model.objects.get_or_create(
        username=MEMBER_USERNAME, defaults={"email": "member@example.com", "is_active": True}
    )
    if created:
        member.set_unusable_password()
        member.save(update_fields=["password"])
    Token.objects.get_or_create(user=member, defaults={"key": MEMBER_TOKEN})
    Membership.objects.get_or_create(user=member, defaults={"organisation": organisation})
    Skill.objects.get_or_create(
        organisation=organisation, owner=None, name=COMPANY_SKILL["name"], defaults=COMPANY_SKILL
    )
    Routine.objects.get_or_create(
        organisation=organisation,
        requester=admin,
        name=ROUTINE["name"],
        defaults={
            **ROUTINE,
            "schedule": schedule_to_json(ROUTINE_SCHEDULE),
            "created_by": admin,
            "next_fire_at": next_fire_at(
                ROUTINE_SCHEDULE, ZoneInfo(ROUTINE["timezone"]), timezone.now()
            ),
        },
    )
    _seed_agent(user_model, organisation, admin)
    return member


def _seed_agent(user_model: Any, organisation: Organisation, sponsor: Any) -> None:
    """The agent, the user it acts as, and its duty; a reseed never switches a stopped one on."""
    user, created = user_model.objects.get_or_create(username=AGENT_HANDLE)
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="board", codename=AGENT_PERMISSION)
        )
    AgentUser.objects.get_or_create(user=user, defaults={"identity_key": AGENT_HANDLE})
    Membership.objects.get_or_create(user=user, defaults={"organisation": organisation})
    NamedAgent.objects.get_or_create(
        handle=AGENT_HANDLE,
        defaults={**AGENT, "organisation": organisation, "sponsor": sponsor},
    )
    Routine.objects.get_or_create(
        organisation=organisation,
        requester=None,
        actor=AGENT_HANDLE,
        name=DUTY["name"],
        defaults={
            **DUTY,
            "schedule": schedule_to_json(DUTY_SCHEDULE),
            "created_by": sponsor,
            "next_fire_at": next_fire_at(
                DUTY_SCHEDULE, ZoneInfo(DUTY["timezone"]), timezone.now()
            ),
        },
    )
