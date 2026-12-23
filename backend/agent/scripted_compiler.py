from __future__ import annotations

import json
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

# `CALL` stands for the id the prompt gives the call. The rooms carry the place each was first
# seen, since `Counter.most_common` keeps that order between two rooms of the same hours.
_HOURS_BY_ROOM = """
    $booked := [CALL.items[day != null].{
        "room": room ? room : "No room", "hours": duration_hours
    }];
    $totals := [$map($distinct([$booked.room]), function($name, $seen) {
        {"room": $name, "hours": $sum([$booked[room = $name].hours]), "seen": $seen}
    })];
    $rows := [$totals^(>hours, seen).{"room": room, "hours": hours}];
"""
_LONGEST = """
    $rows := [CALL.{"id": id, "title": title, "duration_hours": duration_hours}];
"""


def _rows(setup: str, amount: str) -> dict[str, str]:
    """The three values `agent/surfaces.py` gives a surface of rows, from one way to list them."""
    return {
        "rows": f"({setup} $rows)",
        "most": f"({setup} $count($rows) = 0 ? 0 : $max([$rows.{amount}]))",
        "count": f"({setup} $count($rows))",
    }


# By the tool that fed the surface: what its rows hold, and an expression for each of its values.
_RECIPES: dict[str, tuple[set[str], dict[str, str]]] = {
    "list_events": ({"room", "hours"}, _rows(_HOURS_BY_ROOM, "hours")),
    "query_model": ({"id", "title", "duration_hours"}, _rows(_LONGEST, "duration_hours")),
    "read_board": (
        set(),
        {
            "scheduled": "CALL.scheduled ? CALL.scheduled : 0",
            "backlog": "CALL.backlog ? CALL.backlog : 0",
            "most": "$max([CALL.scheduled, CALL.backlog, 0])",
            "filter": "CALL.filter ? CALL.filter : null",
        },
    ),
}


def build_scripted_compiler() -> FunctionModel:
    """Writes the recipe of a surface it knows, and an empty one otherwise, which saves nothing."""
    return FunctionModel(function=_compile, model_name="scripted-compiler")


def _compile(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """The same answer every time: the server proves a draft, so a second try would not differ."""
    drafted = {"paths": _paths(*_read(messages))}
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, drafted)])


def _read(messages: list[ModelMessage]) -> tuple[list[dict[str, Any]], Any]:
    """The calls and the widget's data, from the two sections of the prompt that hold them."""
    prompt = next(
        str(part.content)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    )
    _, _, rest = prompt.rpartition("\n\nThe calls, one a line:\n")
    calls, _, data = rest.partition("\n\nThe widget's data:\n")
    return [json.loads(line) for line in calls.split("\n")], json.loads(data)


def _paths(calls: list[dict[str, Any]], data: Any) -> list[dict[str, Any]]:
    """The nearest call whose rows look like these: an earlier drawing's may be on the list."""
    for call in reversed(calls):
        row, values = _RECIPES.get(call["tool"], (set(), {}))
        if values and all(drawn.keys() == row for drawn in data.get("rows", [])):
            return [
                {
                    "pointer": f"/{key}",
                    "calls": [call["id"]],
                    "expr": expr.replace("CALL", f"calls.{call['id']}"),
                }
                for key, expr in values.items()
                if key in data
            ]
    return []
