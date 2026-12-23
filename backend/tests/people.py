from __future__ import annotations

import asyncio
from typing import Any

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone
from rest_framework.authtoken.models import Token

from board.models import Event
from support.models import Impersonation
from tests import wire

MEMBER_AUTH = {"authorization": "Token member-token-not-a-secret"}


def staff_and_customer() -> tuple[Any, Any]:
    """The staff member with a token and one event, and the customer with two in their backlog."""
    users = get_user_model().objects
    demo = users.create(username="demo", is_staff=True)
    member = users.create(username="member")
    Token.objects.create(user=demo, key="demo-token-not-a-secret")
    Token.objects.create(user=member, key="member-token-not-a-secret")
    Event.objects.create(owner=demo, title="Staff standup")
    Event.objects.create(owner=member, title="Lab supplies", position=0)
    Event.objects.create(owner=member, title="Lab keys", position=1)
    return demo, member


def switch(actor: Any, subject: Any) -> None:
    Impersonation.objects.create(actor=actor, subject=subject, started_at=timezone.now())


def signed_in(user: Any, **options: Any) -> Client:
    client = Client(**options)
    client.force_login(user)
    return client


def titles(user: Any) -> list[str]:
    rows = Event.objects.filter(owner=user).order_by("position", "pk")
    return list(rows.values_list("title", flat=True))


def agent_run(*said: Any, **options: Any) -> list[dict[str, Any]]:
    """One run through the real board mount, each string a user turn."""
    messages = [wire.user_message(one) if isinstance(one, str) else one for one in said]

    async def settled() -> list[dict[str, Any]]:
        events = await wire.run(*messages, **options)
        # The thread is stored and released after the stream ends, on this same loop.
        await asyncio.gather(*asyncio.all_tasks() - {asyncio.current_task()})
        return events

    return async_to_sync(settled)()


def results(events: list[dict[str, Any]]) -> str:
    """What the run's tools answered, as one text."""
    return " ".join(str(e["content"]) for e in events if e.get("type") == "TOOL_CALL_RESULT")
