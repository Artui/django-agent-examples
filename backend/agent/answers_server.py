from __future__ import annotations

import datetime
import json
import re
from collections.abc import AsyncIterator, Sequence
from typing import Any

from django.db.models import QuerySet
from django.http import HttpRequest
from django_ag_ui import (
    AnswerSkill,
    AnswersServer,
    AnswerSubject,
    ToolCategory,
    ToolRegistry,
    tool,
)
from django_spec_agents import ScopedConversationStore
from django_spec_agents.contrib.store.default_conversation_store import (
    DefaultConversationStore,
)
from django_spec_agents.spec_tools import SpecToolset
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from agent.auth import token_user
from agent.child_sessions import run_store
from agent.model import build_demo_model, is_offline
from agent.tools import week_overview
from board.models import Event
from board.selectors import list_events
from board.specs import descriptions, list_events_spec

EXPLAIN = "Explain event {label}."
BRIEF = "Brief a reader on event {label}, from its public details only."
INSTRUCTIONS = (
    "You answer one question about one event on a scheduling board, in two or three "
    "sentences. Read the board with list_events when you need it. You cannot change the "
    "board, so never offer to."
)
BRIEF_INSTRUCTIONS = (
    "You brief a team on one event on a scheduling board, in two or three sentences. "
    "You have no tools: use only the event's details you are given, and never offer "
    "to change the board."
)
_FENCED = re.compile(r"value:\n(.*?)\n\nThe operator instructions", re.DOTALL)
_SUBJECT_ID = re.compile(r"\(#(\d+)\)")

registry = ToolRegistry()
tool(registry, category=ToolCategory.INTROSPECT, summary="Week overview")(week_overview)
read_specs = SpecToolset(
    {"list_events": list_events_spec},
    descriptions={"list_events": descriptions["list_events"]},
)


def own_event(request: HttpRequest, subject_id: str) -> AnswerSubject | None:
    """The per-reader gate: an event on the reader's own board."""
    event = _pick(list_events(user=request.user), subject_id)
    return (
        None
        if event is None
        else AnswerSubject(_label(event), event.updated_at.isoformat())
    )


def shared_reader_gate(request: HttpRequest, subject_id: str) -> AnswerSubject | None:
    """The shared skill's gate: the owner, or anyone in the owner's organisation."""
    team = Event.objects.filter(
        owner__membership__organisation__memberships__user=request.user
    )
    event = _pick(list_events(user=request.user) | team, subject_id)
    return (
        None
        if event is None
        else AnswerSubject(_label(event), event.updated_at.isoformat())
    )


def public_event(subject_id: str) -> AnswerSubject | None:
    """What every admitted reader may be told, with no reader in hand."""
    event = _pick(Event.objects.all(), subject_id)
    if event is None:
        return None
    version = event.updated_at.isoformat()
    return AnswerSubject(
        _label(event), version, context=_when(event), id=f"event:{event.pk}"
    )


def may_regenerate(request: HttpRequest) -> bool:
    return request.user.has_perm("board.change_event")


def _pick(events: QuerySet[Event], subject_id: str) -> Event | None:
    return events.filter(pk=int(subject_id)).first() if subject_id.isdecimal() else None


def _label(event: Event) -> str:
    return f"{event.title} (#{event.pk})"


def _when(event: Event) -> str:
    return _describe(
        {
            "title": event.title,
            "day": None if event.day is None else event.day.isoformat(),
            "start_hour": event.start_hour,
            "duration_hours": event.duration_hours,
            "room": event.room,
        }
    )


def _describe(row: dict[str, Any]) -> str:
    """One sentence about a board row, as `list_events` renders it."""
    room = f", in {row['room']}" if row.get("room") else ""
    if row.get("day") is None or row.get("start_hour") is None:
        return f"**{row['title']}** is in the backlog, not yet scheduled{room}."
    day = datetime.date.fromisoformat(row["day"])
    hours = row.get("duration_hours") or 1
    span = f"{hours} hour" if hours == 1 else f"{hours} hours"
    when = f"{day:%A} {day.day} {day:%B} at {row['start_hour']:02d}:00"
    return f"**{row['title']}** is on {when}, for {span}{room}."


async def _answer(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
    prompt, answered = _turn(messages)
    if prompt.startswith(BRIEF.split("{", 1)[0]):
        fenced = _FENCED.search(info.instructions or "")
        yield (
            f"In brief: {fenced.group(1).strip()}"
            if fenced
            else "There is nothing to brief."
        )
    elif not answered and "list_events" in {tool.name for tool in info.function_tools}:
        yield {0: DeltaToolCall(name="list_events", json_args="{}")}
    else:
        yield _explain(prompt, answered)


def _turn(messages: Sequence[ModelMessage]) -> tuple[str, list[Any]]:
    """The question asked, and every tool result since, failed or retried ones included."""
    prompt, answered = "", []
    for part in (p for m in messages if isinstance(m, ModelRequest) for p in m.parts):
        if isinstance(part, UserPromptPart) and isinstance(part.content, str):
            prompt, answered = part.content, []
        elif isinstance(part, ToolReturnPart):
            answered.append(part)
    return prompt, answered


def _explain(prompt: str, answered: list[Any]) -> str:
    wanted = _SUBJECT_ID.search(prompt)
    for part in reversed(answered):
        content = part.content
        if isinstance(part, ToolReturnPart) and part.outcome == "success":
            page = json.loads(content) if isinstance(content, str) else content
            rows = page.get("items", []) if isinstance(page, dict) else page
            for row in rows or []:
                if (
                    wanted
                    and isinstance(row, dict)
                    and str(row.get("id")) == wanted.group(1)
                ):
                    return _describe(row)
    return "I could not read the board just now, so I cannot explain this event."


answer_model = FunctionModel(stream_function=_answer, model_name="scripted-answers")

answers = AnswersServer(
    registry,
    id="answers",
    name="Answers",
    model=answer_model if is_offline() else build_demo_model(),
    instructions=INSTRUCTIONS,
    service_specs=read_specs,
    read_only_tools=["week_overview"],
    skills=[AnswerSkill("explain-event", prompt=EXPLAIN, subject=own_event)],
    conversation_store=ScopedConversationStore(
        DefaultConversationStore(), scope="answers"
    ),
    run_store=run_store,
    get_user=token_user,
    csrf_exempt=True,
)

team_answers = AnswersServer(
    ToolRegistry(),
    id="team-answers",
    namespace="team_answers",
    name="Team answers",
    model=answer_model if is_offline() else build_demo_model(),
    instructions=BRIEF_INSTRUCTIONS,
    skills=[
        AnswerSkill(
            "event-brief",
            prompt=BRIEF,
            subject=shared_reader_gate,
            shared_subject=public_event,
            can_regenerate=may_regenerate,
        )
    ],
    conversation_store=ScopedConversationStore(
        DefaultConversationStore(), scope="team-answers"
    ),
    run_store=run_store,
    get_user=token_user,
    csrf_exempt=True,
)
