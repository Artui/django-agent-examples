from __future__ import annotations

import csv
import datetime
import io
import html
import json
import re
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from asyncio import sleep
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from agent.surfaces import Drawing, drawing_for, drawing_of

# One backend serves all four frontends, so this list is read in all four -- and
# the model cannot tell which one is asking. The tool catalogue is identical
# (`read_week_note` and `write_week_note` are mounted once, for everyone), and the
# run's shared state, which is the only thing that would distinguish them, does
# not reach the model: it is `ctx.deps.state` on the server, not part of the
# instructions this function reads.
#
# Every line below therefore works in every app except the note, which is the
# gallery's one shared-state sample and is drawn by the React board alone. Told
# to write it, the other three do write it -- the tool runs and the snapshot
# streams back -- with nothing on screen to show for it. So the line says where
# to look rather than inviting three of four readers to watch nothing happen.
HELP = (
    "I can drive this board for you. Try:\n\n"
    "- *move standup to Friday at 11:00*\n"
    "- *scroll to Friday 17:00*\n"
    "- *switch to the agenda view*\n"
    "- *what is on the board?*\n"
    "- *just the titles on the board*\n"
    "- *put the onboarding doc first in the backlog*\n"
    "- *book a design sync on Friday at 14:00*\n"
    "- *note: ship the gallery this week* (the shared week note, which the React app"
    " is the one that draws)\n"
    "- attach `samples/week.csv` and say *import these events*\n"
    "- *ask the planner when Friday is free* (a sub-agent answers it)\n"
    "- *ask the MCP agent what is on the board* (a child session on another agent)\n"
    "- *@triage book a retro on Friday at 15:00* or *@triage how busy is the team?* (an agent"
    " with permissions of its own works on it, once `make worker` runs)\n"
    "- *set up a weekly recap* or *list my routines* (prompts that run on a schedule)\n"
    "- *show the facilities rooms* (a connector's view, once `run_rooms_mcp` is connected)\n"
    "- *draw the hours booked per room*, *draw my week*, *draw the longest bookings* or"
    " *draw what is on my screen* (surfaces, which the React app is the one that draws)\n"
    "- *draw a chart of the hours per room*, or *in a session of its own, draw the hours booked"
    " per room* (a child session that draws, in the React app)"
)

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass(frozen=True)
class Attached:
    """One file the user uploaded, as the run instructions describe it."""

    id: str
    name: str


@dataclass(frozen=True)
class Mentioned:
    """One thing the user mentioned, as the run instructions describe it."""

    said: str
    kind: str = ""
    id: str = ""
    # What the server found, or `None` where it refused.
    told: str | None = None


@dataclass(frozen=True)
class Turn:
    """One user utterance and everything the tools have answered since."""

    prompt: str
    returns: tuple[Any, ...]
    # From `ToolReturnPart.outcome`: success, failed, denied or interrupted.
    outcomes: tuple[str, ...] = ()
    names: tuple[str, ...] = ()
    attached: tuple[Attached, ...] = field(default_factory=tuple)
    mentioned: tuple[Mentioned, ...] = ()
    recalled: tuple[Mentioned, ...] = ()
    earlier: tuple[str, ...] = ()
    # Calls handed back to be tried again: not in `returns`, or a retry would advance `round`.
    retries: tuple[tuple[str, str], ...] = ()
    at_work: dict[str, str] = field(default_factory=dict)

    @property
    def round(self) -> int:
        return len(self.returns)

    @property
    def last(self) -> Any:
        return self.returns[-1] if self.returns else None

    @property
    def last_outcome(self) -> str:
        return self.outcomes[-1] if self.outcomes else "success"

    def answer_to(self, name: str) -> Any:
        """What `name` last returned this turn, or `None` if it was never called."""
        for index in reversed(range(len(self.returns))):
            if self.names[index] == name:
                return self.returns[index]
        return None

    def retried(self, name: str) -> list[str]:
        """What the transport said each time it handed a call to `name` back."""
        return [said for tool, said in self.retries if tool == name]

    def without(self, name: str) -> Turn:
        """This turn without `name`'s calls, so an inserted step renumbers nothing after it."""
        keep = [index for index, called in enumerate(self.names) if called != name]
        return Turn(
            prompt=self.prompt,
            returns=tuple(self.returns[index] for index in keep),
            outcomes=tuple(self.outcomes[index] for index in keep),
            names=tuple(self.names[index] for index in keep),
            attached=self.attached,
            mentioned=self.mentioned,
            recalled=self.recalled,
            earlier=self.earlier,
            retries=self.retries,
            at_work=self.at_work,
        )


SLOW_CUE = "slowly"
SLOW_PACE = 0.5
SLOW_ANSWER = (
    "Here is an answer that takes its time, one word at a time, so there is room to "
    "switch threads while it streams, come back, or reload the page and find it still "
    "going. A run that asked to detach keeps writing on the server whether or not anyone "
    "is watching, and a browser that returns replays what it missed and follows the rest."
)


def build_scripted_model() -> FunctionModel:
    return FunctionModel(stream_function=_stream, model_name="scripted-demo")


async def _stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
    turn = _with_mentions(_read_turn(messages, _attached(info.instructions)), info.instructions)
    available = {definition.name for definition in info.function_tools}
    if SLOW_CUE in turn.prompt.lower() and "open_changelist" not in available:
        for word in SLOW_ANSWER.split():
            await sleep(SLOW_PACE)
            yield f"{word} "
        return
    instructions = info.instructions or ""
    picked = _skill_script(messages, available, instructions)
    for chunk in picked if picked is not None else _respond(turn, available, instructions):
        yield chunk


def _skill_script(
    messages: Sequence[ModelMessage], available: set[str], instructions: str
) -> list[Any] | None:
    """A `/name` stored-skill pick: load it if offered, then answer from its `# Skill:` body."""
    texts = [
        part.content if isinstance(part.content, str) else _flatten(part.content)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]
    said = [index for index, text in enumerate(texts) if not text.startswith("<system>")]
    if not said:
        return None
    pick = re.match(r"/([a-z0-9]+(?:-[a-z0-9]+)*)(?:\s|$)", texts[said[-1]].strip())
    if pick is None:
        return None
    name = pick.group(1)
    context = "\n".join([instructions, *texts[said[-1] + 1 :]])
    loaded = re.search(
        rf"^# Skill: {re.escape(name)}\n\n(.*?)(?=\n# |\n</|\Z)", context, re.S | re.M
    )
    if loaded is not None:
        return [f"Using your skill /{name}. It says:\n\n{loaded.group(1).strip()}"]
    listed = re.search(rf"^- {re.escape(name)}:", instructions, re.M) is not None
    tried = any(
        isinstance(part, ToolReturnPart) and part.tool_name == "load_capability"
        for message in messages[-1:]
        for part in message.parts
    )
    if listed and not tried and "load_capability" in available:
        return [_call("load_capability", {"id": name})]
    return None


def _respond(turn: Turn, available: set[str], instructions: str = "") -> list[Any]:
    """One utterance and a round number in, one response out; the first matching branch wins."""
    text = turn.prompt.lower()

    if turn.names[-1:] == ("update_widget",):
        return _updated_script(turn)

    if text.startswith("<task_output"):
        return _report_script(turn)

    pressed = _pressed(turn.prompt)
    if pressed is not None:
        return _pressed_script(turn, available, pressed)

    asked_of = _asked_agent(turn)
    if asked_of is not None:
        return _named_agent_script(turn, available, asked_of)

    on_admin = "open_changelist" in available
    if turn.mentioned and not on_admin and _ABOUT_A_MENTION.search(_without_mentions(turn)):
        return _mention_script(turn, available)

    widget = "read_widget" in available and (turn.round == 0 or "read_widget" in turn.names)
    if widget and _CHANGES_THE_WIDGET.search(text):
        return _change_widget_script(turn, available, instructions)
    if widget and _ABOUT_THE_WIDGET.search(text):
        return _widget_script(turn)

    if on_admin:
        return _admin_respond(turn, available)

    if _CHILD.search(text):
        return _child_session_script(turn, available)
    drawing = drawing_for(text)
    if drawing is not None:
        return _surface_script(turn, available, drawing, instructions)
    if _FACILITIES.search(text):
        return _facilities_script(turn, available, instructions)
    if _PLANNER.search(text):
        return _delegate_script(turn, available)

    if turn.attached and _ABOUT_THE_FILE.search(text):
        return _attachment_script(turn, available)

    if _ROUTINE.search(text) and re.search(r"\bbook\b", text) is None:
        return _routine_script(turn, available, text)
    if re.search(r"\b(book|schedule|create)\b", text) or re.search(r"^add\b", text):
        return _book_script(turn, available)
    if re.search(r"\b(move|reschedule|drag|shift)\b", text) and "backlog" not in text:
        return _move_script(turn, available)
    if _TEAM.search(text):
        return _team_script(turn, available)
    if re.search(r"\b(draw|show) the board\b", text):
        return _view_script(turn, available)
    if re.search(r"\b(scroll|jump|show me|find|where is)\b", text):
        return _scroll_script(turn, available)
    if re.search(r"\b(agenda|day view|week view|switch to|open the)\b", text):
        return _navigate_script(turn, available)
    if re.search(r"\b(backlog|first|top|reorder|before)\b", text):
        return _reorder_script(turn, available)
    if re.search(r"\btitles\b", text):
        return _titles_script(turn, available)
    if re.search(r"\b(filter|only|hide|room)\b", text):
        return _filter_script(turn, available)
    if re.search(r"\bnote\b", text):
        return _note_script(turn, available)
    if re.search(r"\b(what|which|list|how many|summar|overview|busy)\b", text):
        return _overview_script(turn, available)
    if widget:
        return _widget_script(turn)
    return [HELP]


_UNCONNECTED_ROOMS = re.compile(r"__show_rooms`: the user has not connected it")


def _facilities_script(turn: Turn, available: set[str], instructions: str = "") -> list[Any]:
    """The facilities connector's tool, offered as `<prefix>__show_rooms` once approved."""
    tool = next((name for name in sorted(available) if name.endswith("__show_rooms")), None)
    if tool is None and _UNCONNECTED_ROOMS.search(instructions):
        return [
            "Facilities is not connected for you, so its tools were left out of this answer. "
            "Press Connect on its row, sign in, then ask again."
        ]
    if tool is None:
        return [
            "No facilities connector offers `show_rooms` to this run. Add one under More, "
            "Connectors, at http://127.0.0.1:8766/mcp/, connect it and allow the tool."
        ]
    if turn.round == 0:
        return [_call(tool, {})]
    if turn.last_outcome != "success":
        return [f"The facilities server did not answer: {turn.last}"]
    rooms = turn.last.get("rooms") if isinstance(turn.last, dict) else None
    if not rooms:
        return [f"The facilities server answered: {turn.last}"]
    return ["Facilities lists " + _join([str(room.get("name")) for room in rooms]) + "."]


def _surface_script(
    turn: Turn, available: set[str], drawing: Drawing, instructions: str = ""
) -> list[Any]:
    """Read with one tool, then draw its rows, if the page posted a catalog to draw from."""
    tool = drawing.tool if drawing.tool in available else None
    if drawing.tool == "show_rooms":
        tool = next((name for name in sorted(available) if name.endswith("__show_rooms")), None)
        if tool is None or "render_a2ui" not in available:
            return _facilities_script(turn, available, instructions)
    if "render_a2ui" not in available:
        return [
            "This run is not offered `render_a2ui`, so I have nothing to draw with. The board "
            "assistant has it in the React app, which posts an A2UI catalog."
        ]
    if tool is None:
        return [f"This run is not offered `{drawing.tool}`, so I cannot read what to draw."]
    if turn.round == 0:
        return [_call(tool, drawing.arguments)]
    if turn.round == 1:
        unread = drawing.tool == "read_board" and not isinstance(turn.last, dict)
        if turn.last_outcome != "success" or unread:
            return [f"I could not read what to draw: {turn.last}"]
        refused = turn.retried("render_a2ui")
        if refused:
            return [f"The server refused the surface: {refused[-1]}"]
        return [_call("render_a2ui", drawing.surface(turn.last))]
    return ["There it is, drawn above."]


_PRESSED = re.compile(r"^A2UI user action:\n(\{.*\})\s*$", re.M | re.S)


def _pressed(prompt: str) -> dict[str, Any] | None:
    """The action of a button pressed in the chat: a user turn of JSON, so no verb may read it."""
    found = _PRESSED.search(prompt)
    if found is None:
        return None
    return _as_page(found.group(1)) or None


def _pressed_script(turn: Turn, available: set[str], action: dict[str, Any]) -> list[Any]:
    """What a saved widget's button does with no model: the same call, behind the same question."""
    event_id = (action.get("context") or {}).get("event_id")
    if action.get("name") != "send_to_backlog" or event_id is None:
        return [f"I do not know what to do with the button {action.get('name')!r}."]
    if "move_event" not in available:
        return [_missing_tools("move_event")]
    refused = turn.retried("move_event")
    if refused:
        return [f"The board would not take that: {refused[-1]}"]
    if turn.round == 0:
        return [_call("move_event", {"event_id": event_id})]
    if turn.last_outcome == "failed":
        return [f"Nothing moved: {_board_refused(turn)}"]
    if _refused(turn):
        return ["I left it where it was."]
    title = _as_page(turn.last).get("title", "The event")
    return [f"{title} is back in the backlog. Draw the bookings again to see them without it."]


_KEPT = "ok", "saved"
_ABOUT_THE_WIDGET = re.compile(
    r"\bwidget\b|^(what|which|how|who|why|when)\b(?!.*\b(board|backlog|day)\b)"
)


def _widget_script(turn: Turn) -> list[Any]:
    """Answer about the attached widget, from what `read_widget` may share of it."""
    if turn.round == 0:
        return [_call("read_widget", {})]
    widget = turn.last
    if not isinstance(widget, dict):
        return [f"I could not read it. {widget}"]
    kind = "a live widget"
    if widget["mode"] == "snapshot":
        saver, day = widget.get("savedBy", "somebody"), widget["savedAt"][:10]
        kind = f"a snapshot {saver} saved on {day}"
    opening = f"*{widget['title']}* is {kind}."
    if "data" not in widget:
        texts = _literal_texts(widget.get("operations") or [])
        return [f"{opening} You let me see how it is drawn, not its data. It says: {texts}."]
    missing = {path.get("status", "ok") for path in widget["paths"]} - set(_KEPT)
    if "client" in missing:
        return [f"{opening} Its values come from your browser. Refresh it, then ask again."]
    if missing:
        return [f"{opening} Its values could not be read for you ({_join(sorted(missing))})."]
    return [f"{opening} It shows {_widget_values(widget['data'])}."]


_CHANGES_THE_WIDGET = re.compile(
    r"^(?:please |can you |could you )?(?:change|update(?! me\b)|redraw|rename|retitle)\b"
    r".*\bwidget\b"
)
_NEW_HEADING = re.compile(
    r"\b(?:rename|retitle|heading|title|name)\b.*?\bto\s+(?P<heading>\S.*?)[\s.?!]*$", re.I | re.S
)


def _change_widget_script(turn: Turn, available: set[str], instructions: str) -> list[Any]:
    """Read it, read its data again, draw it under a new heading, then ask to replace it."""
    if "update_widget" not in available:
        return [
            "I cannot change this widget for you. Its owner can, or an admin of the organisation "
            "it is shared with, in a chat that was given its look and not its data alone."
        ]
    asked = _NEW_HEADING.search(turn.prompt)
    if asked is None:
        return [
            "I can give it another heading. What should it say? Try *change this widget's heading "
            "to Busy rooms*."
        ]
    if turn.round == 0:
        return [_call("read_widget", {})]
    widget = _as_page(turn.answer_to("read_widget"))
    if not widget:
        return [f"I could not read it. {turn.last}"]
    if widget["mode"] == "snapshot":
        return [
            "This widget is a snapshot, and drawing it again would replace the day it keeps with "
            "today's. I left it as it was."
        ]
    drawing = drawing_of(widget["operations"])
    if drawing is None:
        return ["I did not draw this widget, so I cannot draw it again."]
    heading = asked["heading"]
    drawn = turn.without("read_widget")
    if drawn.round < 2:
        return _surface_script(drawn, available, drawing.under(heading), instructions)
    if drawn.last_outcome != "success":
        return [f"I could not draw it again: {drawn.last}"]
    read = {"widget_id": widget["id"], "version": widget["version"], "scope": widget["scope"]}
    return [_call("update_widget", read | {"title": heading})]


def _updated_script(turn: Turn) -> list[Any]:
    """Asked first and by its name: a reload before the approval leaves no `read_widget` on offer."""
    if turn.last_outcome == "denied":
        return ["I left the widget as it was."]
    updated = _as_page(turn.last)
    if not updated:
        return [f"The widget is as it was. {turn.last}"]
    return [
        f"The widget is now *{updated['title']}*. An open page draws it at its next refresh, or "
        "once it is loaded again."
    ]


def _widget_values(writes: list[dict[str, Any]]) -> str:
    """Its rows, each as `name (what: how much)`, or its plain values where it has no rows."""
    data = writes[-1]["value"] if writes else {}
    if "rows" not in data:
        return ", ".join(f"{key}: {value}" for key, value in data.items())
    said = []
    for row in data["rows"]:
        name, *rest = [(key, value) for key, value in row.items() if key != "id"]
        details = ", ".join(f"{key.split('_')[-1]}: {value}" for key, value in rest)
        said.append(f"{name[1]} ({details})")
    return _join(said) if said else "nothing yet"


def _literal_texts(operations: list[dict[str, Any]]) -> str:
    """The words written into the surface itself, which are no data."""
    components = [
        component
        for operation in operations
        for component in operation.get("updateComponents", {}).get("components", [])
    ]
    texts = [one["text"] for one in components if isinstance(one.get("text"), str)]
    return ", ".join(text.strip("*") for text in texts)


def _view_script(turn: Turn, available: set[str]) -> list[Any]:
    """Draw the board as a view: the tool's result is the view's, so the reply is short."""
    if turn.round == 0 and "show_board" in available:
        return [_call("show_board", {})]
    if "show_board" not in available:
        return [_missing_tools("show_board")]
    return ["There is the board, drawn above."]


# --- the admin surface --------------------------------------------------------

ADMIN_HELP = (
    "I can drive this admin for you. Try:\n\n"
    "- *open the events list*\n"
    "- *how many events are there?*\n"
    "- *rename standup to Morning standup*\n"
    "- *what is registered in the admin?*\n"
    "- type @, pick an event or a skill, and say *tell me about* it, *open* it, or for an event"
    " *rename* it *to Morning standup*\n"
    "- *ask the planner when Friday is free* (a sub-agent answers it)"
)

MODEL = {"app_label": "board", "model": "event"}


# A mention reads as "it" below, so that a record's own name matches no branch. "this" and
# "that" point at it too, unless a word not listed here follows, as in "this week".
_AFTER_THIS = r"(?:event|skill|record|one|it|about|at|in|on)\b"
_POINTER = rf"(?:it\b|(?:this|that)\b(?!\s+(?!{_AFTER_THIS})\w))"
_POINTS_BACK = re.compile(rf"\b(?:its\b|{_POINTER})")
_OPENS_IT = re.compile(rf"\b(?:open|show|show me|go to) (?:the )?(?:event |skill )?{_POINTER}")
_ABOUT_IT = re.compile(rf"\babout {_POINTER}")
_IS_IT = re.compile(r"(the )?(event )?(it|this|that)( event)?", re.I)
# The prompts about the admin as a whole, which a mention beside them does not change.
_ABOUT_THE_ADMIN = re.compile(
    r"\b(open|list|show|go to|how many|count)\b.*\bevents\b"
    r"|\b(registered|models|admin|changelist)\b"
)


def _admin_respond(turn: Turn, available: set[str]) -> list[Any]:
    text = _without_mentions(turn, "it").lower()
    records = turn.mentioned or (turn.recalled[:1] if _POINTS_BACK.search(text) else ())
    # First: a planner question may hold any word the branches below match.
    if _PLANNER.search(text):
        return _delegate_script(turn, available)
    if re.search(r"\b(rename|retitle|call it|change the title)\b", text):
        return _rename_script(turn, available)
    if records and _OPENS_IT.search(text):
        return _open_record_script(turn, available, records[0])
    if records and (_ABOUT_IT.search(text) or not _ABOUT_THE_ADMIN.search(text)):
        return _record_script(turn, available, records)
    if re.search(r"\b(open|list|show|go to)\b", text) and "admin" not in text:
        return _changelist_script(turn, available)
    if re.search(r"\b(how many|count)\b", text):
        return _count_script(turn, available)
    if re.search(r"\b(registered|models|admin|what)\b", text):
        return _admin_models_script(turn, available)
    return [ADMIN_HELP]


def _changelist_script(turn: Turn, available: set[str]) -> list[Any]:
    """Navigate by a full page load; the call completes with the page the browser lands on."""
    if "open_changelist" not in available:
        return [_missing_tools("open_changelist")]
    if turn.round == 0:
        return [_call("open_changelist", MODEL)]
    landed = _as_page(turn.last)
    where = landed.get("url") or landed.get("title") or "the changelist"
    return [f"Opened {where}."]


def _count_script(turn: Turn, available: set[str]) -> list[Any]:
    """Answered from the ORM, server-side, with no page involved."""
    if "count_model" not in available:
        return [_missing_tools("count_model")]
    if turn.round == 0:
        return [_call("count_model", MODEL)]
    return [f"There are {turn.last} events."]


def _admin_models_script(turn: Turn, available: set[str]) -> list[Any]:
    if "list_admin_models" not in available:
        return [_missing_tools("list_admin_models")]
    if turn.round == 0:
        return [_call("list_admin_models", {})]
    rows = turn.last if isinstance(turn.last, list) else []
    names = [str(row.get("model") or row.get("label")) for row in rows if isinstance(row, dict)]
    return ["Registered in this admin: " + (", ".join(names) if names else "nothing.")]


def _record_script(
    turn: Turn, available: set[str], records: Sequence[Mentioned]
) -> list[Any]:
    """Read each record by the id the server found, and answer with its fields."""
    found = [one for one in records if one.told is not None]
    if found and "get_model_instance" not in available:
        return [_missing_tools("get_model_instance")]
    if found and turn.round == 0:
        return [_calls([("get_model_instance", _address(one)) for one in found])]
    lines = []
    for one, read in zip(found, turn.returns, strict=False):
        row = _as_page(read)
        if not row:
            lines.append(f"I could not read {_named(one)}.")
            continue
        fields = [
            f"- {name.replace('_', ' ')}: {'none' if value in (None, '') else value}"
            for name, value in row.items()
        ]
        lines.append("\n".join([f"{_named(one)}:\n", *fields]))
    return ["\n\n".join([*lines, *_not_found(records)])]


def _open_record_script(turn: Turn, available: set[str], record: Mentioned) -> list[Any]:
    """Open the record's own form; as with the changelist, the page landed on completes it."""
    if record.told is None:
        return _not_found([record])
    if "open_changeform" not in available:
        return [_missing_tools("open_changeform")]
    if turn.round == 0:
        return [_call("open_changeform", _address(record))]
    landed = _as_page(turn.last)
    return [f"Opened {landed.get('url') or landed.get('title') or _named(record)}."]


def _address(record: Mentioned) -> dict[str, str]:
    """The record as the admin's tools take it; a mention's kind is `app_label.model`."""
    app_label, _, model = record.kind.partition(".")
    return {"app_label": app_label, "model": model, "pk": record.id}


def _named(record: Mentioned) -> str:
    """The name the record has now, which the text in the message may no longer be."""
    return (record.told or "").partition(", named ")[2] or record.said


def _rename_script(turn: Turn, available: set[str]) -> list[Any]:
    """Find the row, open its form, type and save, across two page reloads."""
    needed = {"query_model", "open_changeform", "fill_field", "submit_form"}
    if not needed <= available:
        return [_missing_tools(", ".join(sorted(needed)))]
    old, new, named = _rename_parts(turn)
    if new is None:
        return ['Say it as *rename standup to "Morning standup"*.']
    rows_wanted: dict[str, Any] = {"title__icontains": old}
    records = named or turn.recalled[:1]
    if records and _IS_IT.fullmatch(old):
        record = records[0]
        if record.told is None:
            return _not_found([record])
        if record.kind != "board.event":
            return ["I can rename an event only."]
        old, rows_wanted = _named(record), {"pk": record.id}
    if turn.round == 0:
        return [
            _call(
                "query_model",
                {**MODEL, "filter": rows_wanted, "fields": ["id", "title"], "limit": 1},
            )
        ]
    if turn.round == 1:
        rows = turn.last if isinstance(turn.last, list) else []
        if not rows or not isinstance(rows[0], dict):
            return [f"I could not find an event matching {old!r}."]
        return [_call("open_changeform", {**MODEL, "pk": rows[0].get("id")})]
    if turn.round == 2:
        return [_call("fill_field", {"field_name": "title", "value": new})]
    if turn.round == 3:
        if _refused(turn):
            return ["I left the title alone."]
        return [_call("submit_form", {"action": "save"})]
    if _refused(turn):
        return ["I typed it but did not save, so nothing changed."]
    landed = _as_page(turn.last)
    errors = landed.get("errors") or landed.get("errorlist")
    if errors:
        return [f"Django refused the save: {_worded(errors)}"]
    return [f"Renamed it to {new}."]


def _worded(errors: Any) -> str:
    """Each landed error as `field: message`, or the bare message; a plain string passes."""
    items = errors if isinstance(errors, list) else [errors]
    worded = []
    for item in items:
        if not isinstance(item, dict):
            worded.append(str(item))
        elif item.get("field"):
            worded.append(f"{item['field']}: {item.get('message', '')}")
        else:
            worded.append(str(item.get("message", "")))
    return "; ".join(worded)


def _rename_parts(turn: Turn) -> tuple[str, str | None, list[Mentioned]]:
    """The old name (a mention in it reads "it"), the new title, and the old name's mentions."""
    marks = {f"\0{index}\0": one for index, one in enumerate(turn.mentioned)}
    held = turn.prompt
    for mark, one in marks.items():
        held = held.replace(one.said, mark)
    match = re.search(r"rename\s+(.+?)\s+to\s+(.+?)\s*$", held, re.I)
    if match is None:
        return "", None, []
    old, new = match.group(1).strip(), match.group(2).strip().strip("\"'")
    named = [one for mark, one in marks.items() if mark in old]
    for mark, one in marks.items():
        old = old.replace(mark, "it")
        new = new.replace(mark, one.said.removeprefix("@"))
    return old, new, named


# --- the board surface --------------------------------------------------------


def _move_script(turn: Turn, available: set[str]) -> list[Any]:
    """Drag the card, then read the page again: a drag succeeds even when the save is refused."""
    if not {"read_page", "drag_and_drop"} <= available:
        return [_missing_tools("read_page and drag_and_drop")]
    if turn.round == 0:
        return [_call("read_page", {})]
    answer = turn.answer_to("ask_user")
    turn = turn.without("ask_user")
    if turn.round == 1:
        page = _as_page(turn.last)
        card = _match_card(page, turn.prompt)
        if card is None:
            return [f"I could not find an event matching that on the board. {_names(page)}"]
        choices = _slot_choices(page, turn.prompt, answer)
        if len(choices) == 1:
            return [_call("drag_and_drop", {"from": card["id"], "to": choices[0]["id"]})]
        if answer is None and "ask_user" in available:
            return [_ask_which_slot(page, card, choices)]
        return ["Tell me which day and hour to move it to, for example *Friday at 11:00*."]
    if turn.round == 2:
        if _refused(turn):
            return ["I left it where it was."]
        return [_call("read_page", {})]
    if _as_page(turn.last).get("saving") is True and turn.round < 6:
        return [_call("read_page", {})]
    return [_verdict(turn, answer)]


def _slot_choices(
    page: dict[str, Any], prompt: str, answer: Any = None
) -> list[dict[str, Any]]:
    """The slots that fit, held ones included; an answer is matched to a label before parsing."""
    if answer is not None:
        named = _slot_labelled(page, str(answer))
        if named is not None:
            return [named]
        narrowed = _slot_choices(page, str(answer))
        if narrowed:
            return narrowed
    weekday = _named_weekday(prompt)
    hour = _hour(prompt)
    if weekday is None and hour is None:
        return []
    return [
        slot
        for slot in page.get("slots") or []
        if (hour is None or slot.get("hour") == hour)
        and (weekday is None or _weekday_of(slot.get("day")) == weekday)
    ]


def _ask_which_slot(
    page: dict[str, Any], card: dict[str, Any], choices: list[dict[str, Any]]
) -> dict[int, DeltaToolCall]:
    """Ask which slot, offering only the free ones, since the board would refuse a held one."""
    taken = {(event.get("day"), event.get("hour")) for event in _events(page)}
    free = [slot for slot in choices if (slot.get("day"), slot.get("hour")) not in taken]
    label = card.get("label", "it")
    if not free:
        return _call(
            "ask_user",
            {"question": f"Where should {label} go?", "allow_custom": True},
        )
    return _call(
        "ask_user",
        {
            "question": f"Which slot should {label} move to?",
            "options": [str(slot.get("label")) for slot in free[:4]],
            "allow_custom": True,
        },
    )


def _verdict(turn: Turn, answer: Any = None) -> str:
    """Whether the move took: the slot the drag aimed at, compared before and after."""
    before, after = _as_page(turn.returns[0]), _as_page(turn.last)
    choices = _slot_choices(before, turn.prompt, answer)
    slot = choices[0] if len(choices) == 1 else None
    card = _match_card(before, turn.prompt)
    if slot is None or card is None:
        return "The board has moved on since I looked; ask me again."
    moved = next(
        (
            event
            for event in _events(after)
            if event.get("id") == card["id"]
            and event.get("day") == slot.get("day")
            and event.get("hour") == slot.get("hour")
        ),
        None,
    )
    if moved is not None:
        return f"{card['label']} is now at {slot['label']}."
    alerts = [str(alert.get("text")) for alert in after.get("alerts") or [] if alert.get("text")]
    if alerts:
        return f"The board refused that: {alerts[0]} {card['label']} has not moved."
    holder = next(
        (
            event.get("label")
            for event in _events(after)
            if event.get("day") == slot.get("day") and event.get("hour") == slot.get("hour")
        ),
        None,
    )
    if holder is not None:
        return (
            f"The board refused that: {slot['label']} is held by {holder}. "
            f"{card['label']} has not moved. Pick another slot and I will try again."
        )
    return f"The board did not accept the move, so {card['label']} has not moved."


def _scroll_script(turn: Turn, available: set[str]) -> list[Any]:
    if not {"read_page", "scroll_to"} <= available:
        return [_missing_tools("read_page and scroll_to")]
    if turn.round == 0:
        return [_call("read_page", {})]
    if turn.round == 1:
        page = _as_page(turn.last)
        target = _match_slot(page, turn.prompt) or _match_card(page, turn.prompt)
        if target is None:
            return [f"I could not tell what to scroll to. {_names(page)}"]
        return [_call("scroll_to", {"target": target["id"]})]
    return ["There it is, in the middle of the board."]


def _navigate_script(turn: Turn, available: set[str]) -> list[Any]:
    if "navigate_to_route" not in available:
        return [_missing_tools("navigate_to_route")]
    if turn.round == 0:
        route = _match_route(turn.prompt)
        if route is None:
            return ["I can switch between the *week*, *day* and *agenda* views."]
        return [_call("navigate_to_route", {"route_id": route})]
    return ["Switched the view."]


def _reorder_script(turn: Turn, available: set[str]) -> list[Any]:
    """Drag one card onto another, then read the page: a drag succeeds when the save is refused."""
    if not {"read_page", "drag_and_drop"} <= available:
        if {"list_events", "reorder_event"} <= available:
            return _server_reorder_script(turn)
        return [_missing_tools("read_page and drag_and_drop")]
    if turn.round == 0:
        return [_call("read_page", {})]
    if turn.round == 1:
        page = _as_page(turn.last)
        backlog = page.get("backlog") or []
        card = _match_card(page, turn.prompt, pool=backlog)
        if card is None or not backlog:
            return [f"I could not find that in the backlog. {_names(page)}"]
        anchor = backlog[0] if backlog[0]["id"] != card["id"] else None
        if anchor is None:
            return [f"{card['label']} is already first in the backlog."]
        return [_call("drag_and_drop", {"from": card["id"], "to": anchor["id"]})]
    if turn.round == 2 and not _refused(turn):
        return [_call("read_page", {})]
    page = _as_page(turn.last)
    if page.get("saving") is True and turn.round < 6:
        return [_call("read_page", {})]
    alerts = [str(alert.get("text")) for alert in page.get("alerts") or [] if alert.get("text")]
    if alerts:
        return [f"The board refused that: {alerts[0]} The backlog has not moved."]
    return [_settled(turn, "Reordered the backlog.", "I left the backlog alone.")]


def _server_reorder_script(turn: Turn) -> list[Any]:
    """The same reorder with no page, through the board's own spec tools."""
    if turn.round == 0:
        return [_call("list_events", {})]
    if (refusal := _board_refused(turn)) is not None:
        return [f"The board refused that: {refusal}"]
    if turn.round == 1:
        rows = turn.last
        if isinstance(rows, str):
            rows = json.loads(rows)
        if isinstance(rows, dict):
            rows = rows.get("items", [])
        backlog = sorted(
            (
                {"id": row["id"], "label": row["title"], "position": row["position"]}
                for row in rows
                if row.get("day") is None
            ),
            key=lambda row: row["position"],
        )
        card = _match_card({}, turn.prompt, pool=backlog)
        if card is None:
            return ["I could not find that in the backlog."]
        if card["id"] == backlog[0]["id"]:
            return [f"{card['label']} is already first in the backlog."]
        arguments = {"event_id": card["id"], "before_event_id": backlog[0]["id"]}
        return [_call("reorder_event", arguments)]
    return [_settled(turn, "Reordered the backlog.", "I left the backlog alone.")]


def _filter_script(turn: Turn, available: set[str]) -> list[Any]:
    """Write the page's own state; its `confirmPredicate` exempts `set_board` from the prompt."""
    if "set_board" not in available:
        return [_missing_tools("set_board")]
    if turn.round == 0:
        room = _match_room(turn.prompt)
        return [_call("set_board", {"room": room})]
    return ["Filter applied."]


def _match_room(prompt: str) -> str:
    lowered = prompt.lower()
    if "all" in lowered or "everything" in lowered or "clear" in lowered:
        return "all"
    # The rooms are the page's, so match its words rather than a list held here.
    for word in re.findall(r"[A-Za-z]+", prompt):
        if word.istitle() and word.lower() not in {"filter", "room", "show", "only", "hide"}:
            return word
    return "all"


def _book_script(turn: Turn, available: set[str]) -> list[Any]:
    """Book through the server; the approval gate stays invisible here until the call is denied."""
    if "create_event" not in available:
        return [_missing_tools("create_event")]
    if turn.round == 0:
        title, day, hour = _booking(turn.prompt)
        if title is None:
            return ["Say it as *book a design sync on Friday at 14:00*."]
        arguments: dict[str, Any] = {"title": title}
        if day is not None and hour is not None:
            arguments |= {"day": day, "start_hour": hour}
        return [_call("create_event", arguments)]
    if _refused(turn):
        return ["Nothing was booked."]
    if (refusal := _board_refused(turn)) is not None:
        return [f"The board refused that: {refusal}"]
    event = _as_page(turn.last)
    if (legacy := event.get("error")) is not None:
        return [f"The board refused that: {legacy}"]
    title = event.get("title") or "it"
    if event.get("day"):
        return [f"Booked {title} for {event['day']} at {event.get('start_hour')}:00."]
    return [f"Added {title} to the backlog."]


# --- the file the user attached -----------------------------------------------

# What makes an utterance about the attachment rather than about the board. Kept
# narrow: the manifest rides every later turn, so a file alone must not claim one.
_ABOUT_THE_FILE = re.compile(r"\b(import|csv|file|attachment|attached|upload(?:ed)?|these)\b")

_ASKING_WHAT_IT_SAYS = re.compile(r"\b(what|read|says?|show|summar|contain)\b")


def _attachment_script(turn: Turn, available: set[str]) -> list[Any]:
    """Read the uploaded file through its tool, then book each row in a call gated on its own."""
    if "read_attachment" not in available:
        return [_missing_tools("read_attachment")]
    attached = turn.attached[-1]
    if turn.round == 0:
        return [_call("read_attachment", {"attachment_id": attached.id})]
    content = str(turn.returns[0])
    if _ASKING_WHAT_IT_SAYS.search(turn.prompt.lower()):
        return [f"{attached.name} says:\n\n{content}"]
    if "create_event" not in available:
        return [_missing_tools("create_event")]
    rows = _csv_rows(content)
    if not rows:
        return [
            f"I read {attached.name} and found no events in it. I can import a CSV "
            "with a title, day, start_hour, duration_hours and room column."
        ]
    if turn.round == 1:
        return [_calls([("create_event", row) for row in rows])]
    return [_import_verdict(turn, attached.name)]


def _csv_rows(content: str) -> list[dict[str, Any]]:
    """The CSV as `create_event` arguments; weekday names, so the sample file never goes stale."""
    rows: list[dict[str, Any]] = []
    for raw in csv.DictReader(io.StringIO(content)):
        title = (raw.get("title") or "").strip()
        if not title:
            continue
        arguments: dict[str, Any] = {"title": title}
        room = (raw.get("room") or "").strip()
        if room:
            arguments["room"] = room
        duration = _positive_int(raw.get("duration_hours"))
        if duration is not None:
            arguments["duration_hours"] = duration
        day, hour = _day(raw.get("day")), _positive_int(raw.get("start_hour"))
        if day is not None and hour is not None:
            arguments |= {"day": day, "start_hour": hour}
        rows.append(arguments)
    return rows


def _day(value: str | None) -> str | None:
    """An ISO date as itself, a weekday name as that day of the week on screen, not the next one."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        pass
    lowered = text.lower()
    weekday = next((day for day in WEEKDAYS if day.startswith(lowered[:3])), None)
    return None if weekday is None else _this_week(weekday, datetime.date.today())


def _this_week(name: str, today: datetime.date) -> str:
    """That weekday of the week `today` falls in, counting from Monday."""
    monday = today - datetime.timedelta(days=today.weekday())
    return (monday + datetime.timedelta(days=WEEKDAYS.index(name))).isoformat()


def _positive_int(value: str | None) -> int | None:
    text = (value or "").strip()
    return int(text) if text.isdigit() else None


def _import_verdict(turn: Turn, filename: str) -> str:
    """Report the import from what each call returned: added, denied by the person or refused."""
    added: list[str] = []
    refused: list[str] = []
    declined = 0
    for content, outcome in zip(turn.returns[1:], turn.outcomes[1:]):
        row = _as_page(content)
        if outcome == "denied":
            declined += 1
        elif outcome == "failed":
            refused.append(str(content))
        elif row.get("title") is not None:
            added.append(str(row["title"]))
        else:
            refused.append(str(row.get("error") or content))
    parts = [
        f"Added {_join(added)} from {filename}."
        if added
        else f"Nothing from {filename} reached the board."
    ]
    if declined:
        parts.append(f"You turned down {declined} of them.")
    parts.extend(f"The board refused a row: {reason}" for reason in refused)
    return " ".join(parts)


def _join(titles: list[str]) -> str:
    if len(titles) == 1:
        return titles[0]
    return ", ".join(titles[:-1]) + f" and {titles[-1]}"


def _note_script(turn: Turn, available: set[str]) -> list[Any]:
    """Write the week note as given, or read the week and write what it says."""
    if "write_week_note" not in available:
        return [_missing_tools("write_week_note, read_week_note")]
    text = turn.prompt.lower()
    body = _note_body(turn.prompt)
    if body is None and re.search(r"\b(what|read|say|says|show|does)\b", text):
        if turn.round == 0:
            return [_call("read_week_note", {})]
        return [str(turn.last)]
    if body is None:
        if turn.round == 0:
            return [_call("week_overview", {})]
        if turn.round == 1:
            return [_call("write_week_note", {"body": str(turn.last)})]
        return ["Written to the week note."]
    if turn.round == 0:
        return [_call("write_week_note", {"body": body})]
    return [f"The week note now reads: {body}"]


def _note_body(prompt: str) -> str | None:
    """The text to write, when the utterance carries one."""
    for pattern in (
        r"note\s*:\s*(.+)$",
        r"note\s+(?:that\s+says|to\s+say|to\s+read)\s+(.+)$",
        r"note\s+to\s+(.+)$",
    ):
        match = re.search(pattern, prompt, re.I)
        if match is not None:
            return match.group(1).strip().strip("\"'")
    return None


def _overview_script(turn: Turn, available: set[str]) -> list[Any]:
    """Answer from the server, through the spec tool the board declares."""
    if turn.round == 0 and "list_events" in available:
        return [_call("list_events", {})]
    if turn.round == 0 and "week_overview" in available:
        return [_call("week_overview", {})]
    if turn.round == 0:
        return [_missing_tools("list_events")]
    return _summarise(turn.last, _named_weekday(turn.prompt))


_TEAM = re.compile(r"\b(team|everyone)\b")


def _team_script(turn: Turn, available: set[str]) -> list[Any]:
    """Everyone's week: refused unless whoever asked, and any agent asked, may both read it."""
    if "list_team_events" not in available:
        return [_missing_tools("list_team_events")]
    if turn.round == 0:
        return [_call("list_team_events", {})]
    if (refusal := _board_refused(turn)) is not None:
        return [f"I may not read the team's week for you: {refusal}"]
    rows = _rows(turn.last)
    if not rows:
        return ["Nobody on the team has anything scheduled."]
    per_person = Counter(str(row.get("owner")) for row in rows)
    counted = [f"{owner} has {count}" for owner, count in sorted(per_person.items())]
    return [f"The team has {len(rows)} scheduled: {_join(counted)}."]


def _titles_script(turn: Turn, available: set[str]) -> list[Any]:
    """Select `items` first, the mistake a model makes here, then correct it from the retry."""
    if "list_events" not in available:
        return [_missing_tools("list_events")]
    if turn.round == 0:
        said = turn.retried("list_events")
        if not said:
            return [_call("list_events", {"fields": "items"})]
        if len(said) == 1 and "`fields`" in said[0]:
            return [_call("list_events", {"fields": "title"})]
        return [f"The board would not render that selection: {said[-1]}"]
    return _titles(turn.last)


def _titles(content: Any) -> list[str]:
    """The event titles out of a page of rows that each carry only `title`."""
    page = content
    if isinstance(page, str):
        try:
            page = json.loads(page)
        except json.JSONDecodeError:
            return [page]
    rows = page.get("items", []) if isinstance(page, dict) else page
    titles = [
        str(row["title"]) for row in rows or [] if isinstance(row, dict) and row.get("title")
    ]
    if not titles:
        return ["The board is empty."]
    more = isinstance(page, dict) and page.get("hasNext")
    suffix = ", and there are more on the next page." if more else "."
    return [f"The titles on the board are {_join(titles)}{suffix}"]


# --- routines -----------------------------------------------------------------

# A routine as a thing, not as in "book a routine checkup", which is a booking.
_ROUTINE = re.compile(
    r"\b(weekly recap|routines|routine(?=\W*$|[.,?!:]| (that|to|for|called)\b))\b"
)
_NEW_ROUTINE = re.compile(r"\b(weekly recap|create|make|set up|schedule)\b")
_RECAP = {
    "name": "Weekly recap",
    "prompt": "Summarise the week on the board",
    "schedule": {"kind": "weekly", "weekdays": [4], "at": "16:00"},
    "timezone": "Europe/London",
}


def _routine_script(turn: Turn, available: set[str], text: str) -> list[Any]:
    """Write or list routines; not through `_refused`, which reads the tool's reply as a decline."""
    if "create_routine" not in available:
        return [_missing_tools("create_routine")]
    if _NEW_ROUTINE.search(text) is None or "pause" in text:
        if turn.round == 0:
            return [_call("list_routines", {})]
        rows = turn.last if isinstance(turn.last, list) else []
        named = [f"{row['name']}{'' if row['enabled'] else ' (paused)'}" for row in rows]
        return [f"Your routines are {_join(named)}." if named else "You have no routines yet."]
    if turn.round == 0:
        return [_call("create_routine", _RECAP)]
    if turn.last_outcome == "denied":
        return ["No routine was written."]
    if not str(turn.last).startswith("Created"):
        return [str(turn.last)]
    return [f"{turn.last} The React app's agents home lists it under Routines, to edit or pause."]


# --- delegation ---------------------------------------------------------------

_PLANNER = re.compile(r"\bplanner\b")
_CHILD = re.compile(r"\b(mcp agent|session of its own)\b")
_FACILITIES = re.compile(r"\bfacilities\b")
_CHILD_NAMES = {"mcp": "The MCP agent", "board": "My other session"}
_REPORTER = re.compile(r'^<task_output[^>]*\bagent_name="([^"]*)"')
_REPORT_THREAD = re.compile(r'^<task_output[^>]*\btask_id="([^"]*)"')
_REPORT = re.compile(r"^<task_output[^>]*>\n?(.*?)\n?</task_output>", re.DOTALL)
# How django-ag-ui opens the result of a delegation a person stopped.
_STOPPED = "A person stopped the sub-agent"
# Long enough to read the planner's row and click Stop on it.
PLANNER_PACE = 6.0
# A request opens with it, after any politeness: a question about the planner does not.
_ASKS_PLANNER = re.compile(
    r"^\W*(?:(?:please|ok|can you|could you)\b\W*)*ask the planner\b"
)


def _child_session_script(turn: Turn, available: set[str]) -> list[Any]:
    """Start a child session with the question alone, then say where it went."""
    if "start_session" not in available:
        return [_missing_tools("start_session")]
    asked = _CHILD.search(turn.prompt.lower())
    agent = "mcp" if asked.group(1) == "mcp agent" else "board"
    if turn.round == 0:
        task = turn.prompt.lower()[asked.end() :].strip(" ,:") or "what is on the board?"
        return [_call("start_session", {"agent": agent, "prompt": task})]
    receipt = turn.last
    thread = getattr(receipt, "thread_id", None) or (
        receipt.get("thread_id") if isinstance(receipt, dict) else None
    )
    if thread is None:
        return [f"{_CHILD_NAMES[agent]} could not take that: {getattr(receipt, 'reason', receipt)}"]
    return [
        f"{_CHILD_NAMES[agent]} has it, in a thread of its own; open it from the card to watch. "
        "When it reports, the board's chat shows my answer here; in the agents home, open this "
        "thread again to see it."
    ]


_ASKS_WHO = re.compile(r"\bwho (is|are)\b", re.I)


def _asked_agent(turn: Turn) -> Mentioned | None:
    """The mentioned agent a message gives work to, or `None` when it only asks who that is."""
    if _ASKS_WHO.search(turn.prompt):
        return None
    return next((one for one in turn.mentioned if one.kind == "agent"), None)


def _named_agent_script(turn: Turn, available: set[str], agent: Mentioned) -> list[Any]:
    """Hand the message on without the mention, since the agent sees nothing of this thread."""
    if "delegate_to" not in available:
        return [_missing_tools("delegate_to")]
    if turn.round == 0:
        task = " ".join(_without_mentions(turn).split()).strip(" ,:")
        return [_call("delegate_to", {"handle": agent.id, "task": task or "what is on the board?"})]
    if (refusal := _board_refused(turn)) is not None:
        return [f"{agent.said} could not take that: {refusal}"]
    receipt = _receipt(turn.last)
    if receipt.get("thread_id") is None:
        return [f"{agent.said} could not take that: {receipt.get('reason')}"]
    return [
        f"@{receipt['handle']} has it, in a thread of its own that you will find in your history. "
        "It may do only what both of you may. The board's chat shows its answer here; in the "
        "agents home, open this thread again to see it."
    ]


def _report_script(turn: Turn) -> list[Any]:
    """Answer the user from a child's `<task_output>` report, which arrives as the prompt."""
    found = _REPORT.search(turn.prompt)
    said = html.unescape(found.group(1)).strip() if found else turn.prompt
    thread = _REPORT_THREAD.search(turn.prompt)
    agent = turn.at_work.get(thread.group(1)) if thread else None
    if agent is not None:
        return [f"@{agent} reports: {said}"]
    named = _REPORTER.search(turn.prompt)
    return [f"{_CHILD_NAMES.get(named.group(1) if named else '', 'A child session')} reports: {said}"]


def _delegate_script(turn: Turn, available: set[str]) -> list[Any]:
    """Hand the planner the user's whole sentence, since it never sees this conversation."""
    if "delegate_task" not in available:
        return [_missing_tools("delegate_task")]
    if turn.round == 0 and not _ASKS_PLANNER.search(turn.prompt.lower()):
        return [
            "I ask the planner only when you ask me to, and a planner you stop stays "
            "stopped. Say *ask the planner when Friday is free*."
        ]
    if turn.round == 0:
        return [_call("delegate_task", {"agent_name": "planner", "task": turn.prompt})]
    if turn.last_outcome != "success":
        return [f"The planner could not answer that: {turn.last}"]
    if str(turn.last).startswith(_STOPPED):
        return [
            "You stopped the planner before it finished, so I have no answer. "
            "I will not ask it again unless you ask me to."
        ]
    return [f"The planner says: {turn.last}"]


def build_scripted_planner() -> FunctionModel:
    """The planner's model; `function` serves a delegation that no observer streams."""
    return FunctionModel(
        function=_planner_function, stream_function=_planner_stream, model_name="scripted-planner"
    )


def _planner_function(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    [chunk] = _planner_respond(_read_turn(messages, ()), datetime.date.today())
    if isinstance(chunk, str):
        return ModelResponse(parts=[TextPart(chunk)])
    return ModelResponse(
        parts=[ToolCallPart(delta.name or "", delta.json_args) for delta in chunk.values()]
    )


async def _planner_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
    turn = _read_turn(messages, ())
    for chunk in _planner_respond(turn, datetime.date.today()):
        # The answer, not the tool call: the row has its step on it by then.
        if isinstance(chunk, str):
            await sleep(PLANNER_PACE)
        yield chunk


def _planner_respond(turn: Turn, today: datetime.date) -> list[Any]:
    """Ask for the named day of the week on screen, then answer in a sentence."""
    weekday = _named_weekday(turn.prompt) or WEEKDAYS[today.weekday()]
    if turn.round == 0:
        return [_call("free_hours", {"day": _this_week(weekday, today)})]
    if (refusal := _board_refused(turn)) is not None:
        return [f"I could not read the board: {refusal}"]
    answer = turn.last if isinstance(turn.last, dict) else {}
    hours = answer.get("free") or []
    label = f"{weekday.capitalize()} {answer.get('day', '')}".strip()
    if not hours:
        return [f"{label} is fully booked."]
    return [f"{label} is free at " + _join([f"{hour}:00" for hour in hours]) + "."]


def build_scripted_reviewer() -> FunctionModel:
    """The approval reviewer's model: `yes` keeps the card for a slot on the week, `no` runs it."""
    return FunctionModel(function=_reviewer_function, model_name="scripted-reviewer")


def _reviewer_function(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    answer = "yes" if _books_a_slot(_flatten_prompt(messages)) else "no"
    if not info.output_tools:
        return ModelResponse(parts=[TextPart(answer)])
    output = info.output_tools[0]
    [key] = output.parameters_json_schema.get("properties", {"response": None})
    return ModelResponse(parts=[ToolCallPart(output.name, {key: answer})])


def _books_a_slot(prompt: str) -> bool:
    """Whether the `<tool_call>` the reviewer was shown puts an event on the week."""
    block = re.search(r"<tool_call>\s*(\{.*\})\s*</tool_call>", prompt, re.DOTALL)
    if block is None:
        return True
    call = json.loads(block.group(1))
    return (call.get("arguments") or {}).get("day") is not None


def _flatten_prompt(messages: list[ModelMessage]) -> str:
    return "\n".join(
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, str)
    )


# --- helpers ------------------------------------------------------------------


def _call(name: str, arguments: dict[str, Any]) -> dict[int, DeltaToolCall]:
    return {0: DeltaToolCall(name=name, json_args=json.dumps(arguments))}


def _calls(requested: list[tuple[str, dict[str, Any]]]) -> dict[int, DeltaToolCall]:
    """Several calls in one response, which the index of each keeps apart."""
    return {
        index: DeltaToolCall(name=name, json_args=json.dumps(arguments))
        for index, (name, arguments) in enumerate(requested)
    }


def _missing_tools(names: str) -> str:
    return (
        f"This page has not registered {names}, so I cannot do that here. "
        "The host decides which tools exist."
    )


_MANIFEST_LABEL = "Files the user has attached to this conversation"
_MANIFEST_LINE = re.compile(r"^- (?P<name>.+?) \(id: (?P<id>[^,)]+)[,)]", re.M)


def _attached(instructions: str | None) -> tuple[Attached, ...]:
    """The uploaded files, read from the manifest the server adds to the run's instructions."""
    if not instructions or _MANIFEST_LABEL not in instructions:
        return ()
    return tuple(
        Attached(id=match.group("id").strip(), name=match.group("name").strip())
        for match in _MANIFEST_LINE.finditer(instructions)
    )


_MENTIONS_LABEL = "What the user mentioned in this conversation"
_MENTION_LINE = re.compile(
    r"- (?:(?P<said>.+?) \(kind: (?P<kind>[^,]+), id: (?P<id>[^)]+)\): (?P<told>.+)"
    r"|not found or not permitted: (?P<refused>.+))"
)
_ABOUT_A_MENTION = re.compile(r"\b(who is|who are|about|said|say|read|discuss\w*|summari[sz]e)\b", re.I)


def _with_mentions(turn: Turn, instructions: str | None) -> Turn:
    """What this utterance mentions, and what the last one before it to mention anything did."""
    _, _, block = (instructions or "").partition(_MENTIONS_LABEL)
    listed: list[Mentioned] = []
    for line in block.splitlines()[2:]:
        match = _MENTION_LINE.fullmatch(line)
        if match is None:
            break
        if match["refused"] is not None:
            listed.append(Mentioned(said=match["refused"]))
        else:
            listed.append(Mentioned(match["said"], match["kind"], match["id"], match["told"]))
    mentioned, *before = (
        tuple(one for one in listed if one.said in prompt)
        for prompt in (turn.prompt, *reversed(turn.earlier))
    )
    return replace(turn, mentioned=mentioned, recalled=next(filter(None, before), ()))


def _without_mentions(turn: Turn, instead: str = " ") -> str:
    said = turn.prompt
    for one in turn.mentioned:
        said = said.replace(one.said, instead)
    return said


def _not_found(mentioned: Sequence[Mentioned]) -> list[str]:
    """One sentence for all the server refused, in its own two reasons, or nothing."""
    refused = [one.said for one in mentioned if one.told is None]
    return [f"I could not find {_join(refused)}, or you may not see it."] if refused else []


# A person and an agent are told of in a line; a conversation is read.
_TOLD_OF = {"person", "agent"}


def _mention_script(turn: Turn, available: set[str]) -> list[Any]:
    """Reads each conversation named, once, and says what the server told of the rest."""
    threads = [one for one in turn.mentioned if one.kind == "conversation"]
    if threads and turn.round == 0 and "read_conversation" in available:
        return [_calls([("read_conversation", {"conversation_id": one.id}) for one in threads])]
    lines = [f"{one.said} is {one.told}." for one in turn.mentioned if one.kind in _TOLD_OF]
    for one, read in zip(threads, turn.returns, strict=False):
        lines.append(f"In \"{one.told}\" this was said:\n\n{read}")
    return ["\n\n".join([*lines, *_not_found(turn.mentioned)])]


def _read_turn(messages: Sequence[ModelMessage], attached: tuple[Attached, ...]) -> Turn:
    prompts: list[str] = []
    returns: list[Any] = []
    outcomes: list[str] = []
    names: list[str] = []
    retries: list[tuple[str, str]] = []
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if isinstance(part, UserPromptPart):
                content = part.content
                prompts.append(content if isinstance(content, str) else _flatten(content))
                returns = []
                outcomes = []
                names = []
                retries = []
            elif isinstance(part, ToolReturnPart) and part.outcome == "retried":
                said = part.content if isinstance(part.content, str) else str(part.content)
                retries.append((part.tool_name, said))
            elif isinstance(part, ToolReturnPart):
                returns.append(part.content)
                outcomes.append(part.outcome)
                names.append(part.tool_name)
    return Turn(
        prompt=prompts[-1] if prompts else "",
        earlier=tuple(prompts[:-1]),
        returns=tuple(returns),
        outcomes=tuple(outcomes),
        names=tuple(names),
        attached=attached,
        retries=tuple(retries),
        at_work=_at_work(messages),
    )


def _at_work(messages: Sequence[ModelMessage]) -> dict[str, str]:
    """A report names a mount, not an agent: the receipt has the one an approval settled on."""
    handles: dict[str, str] = {}
    found: dict[str, str] = {}
    for part in (part for message in messages for part in message.parts):
        if isinstance(part, ToolCallPart) and part.tool_name == "delegate_to":
            handles[part.tool_call_id] = str(part.args_as_dict().get("handle"))
        elif isinstance(part, ToolReturnPart) and part.tool_call_id in handles:
            receipt = _receipt(part.content)
            thread = receipt.get("thread_id")
            if thread is not None:
                found[str(thread)] = str(receipt.get("handle") or handles[part.tool_call_id])
    return found


def _receipt(content: Any) -> dict[str, Any]:
    """What `delegate_to` answered: its own object in the run that called it, JSON after that."""
    if is_dataclass(content) and not isinstance(content, type):
        return asdict(content)
    return _as_page(content)


def _flatten(content: Sequence[Any]) -> str:
    """The text of a multi-part prompt; a child's report arrives as `TextContent`."""
    return " ".join(
        item if isinstance(item, str) else item.content
        for item in content
        if isinstance(item, (str, TextContent))
    )


def _as_page(content: Any) -> dict[str, Any]:
    """A tool result arrives as whatever the client serialised; be forgiving."""
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except json.JSONDecodeError:
            return {}
    return content if isinstance(content, dict) else {}


def _slot_labelled(page: dict[str, Any], answer: str) -> dict[str, Any] | None:
    """The slot whose own label the answer repeats, ignoring case and spacing."""
    wanted = " ".join(answer.split()).casefold()
    for slot in page.get("slots") or []:
        if " ".join(str(slot.get("label", "")).split()).casefold() == wanted:
            return slot
    return None


def _match_card(
    page: dict[str, Any], prompt: str, pool: list[dict[str, Any]] | None = None
) -> dict[str, Any] | None:
    """Find the event whose label shares the most words with the utterance."""
    candidates = pool if pool is not None else [*_events(page), *(page.get("backlog") or [])]
    words = _words(prompt)
    best, score = None, 0
    for candidate in candidates:
        overlap = len(_words(candidate.get("label", "")) & words)
        if overlap > score:
            best, score = candidate, overlap
    return best


def _match_slot(page: dict[str, Any], prompt: str) -> dict[str, Any] | None:
    """The first slot on the page that fits the day and hour, by the slot's own date."""
    weekday = _named_weekday(prompt)
    hour = _hour(prompt)
    if weekday is None and hour is None:
        return None
    for slot in page.get("slots") or []:
        if hour is not None and slot.get("hour") != hour:
            continue
        if weekday is not None and _weekday_of(slot.get("day")) != weekday:
            continue
        return slot
    return None


_BOOKING = re.compile(
    r"\b(?:book|schedule|create|add)\s+(?:a|an|the)?\s*(.+?)(?:\s+(?:on|for|at|to)\s+.*)?$",
    re.I,
)


def _booking(prompt: str) -> tuple[str | None, str | None, int | None]:
    match = _BOOKING.search(prompt.strip())
    if match is None:
        return None, None, None
    title = match.group(1).strip(" .!?").capitalize()
    if not title:
        return None, None, None
    iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", prompt)
    # The date goes first: `_hour` would read the first small number in it.
    hour = _hour(prompt.replace(iso.group(1), " ") if iso else prompt)
    if iso is not None:
        return title, iso.group(1), hour
    weekday = _named_weekday(prompt)
    if weekday is None:
        return title, None, hour
    return title, _next_weekday(weekday, datetime.date.today()), hour


def _next_weekday(name: str, today: datetime.date) -> str:
    """The next such weekday, today included; a booking has no page to resolve it against."""
    ahead = (WEEKDAYS.index(name) - today.weekday()) % 7
    return (today + datetime.timedelta(days=ahead)).isoformat()


def _named_weekday(prompt: str) -> str | None:
    """The weekday a phrase names, by three letters, because the page writes "Thu 13"."""
    return next((day for day in WEEKDAYS if day[:3] in prompt.lower()), None)


def _match_route(prompt: str) -> str | None:
    for route in ("agenda", "day", "week"):
        if route in prompt.lower():
            return route
    return None


def _hour(prompt: str) -> int | None:
    """The hour a phrase names; a written time wins, since "Fri 14 10:00" holds two numbers."""
    lowered = prompt.lower()
    match = re.search(r"\b(\d{1,2})(?::(\d{2})|\s*(?=am|pm))\s*(am|pm)?\b", lowered)
    if match is None:
        match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", lowered)
    if match is None:
        return None
    hour = int(match.group(1))
    meridiem = match.group(3)
    if meridiem == "pm" and hour < 12:
        hour += 12
    if meridiem == "am" and hour == 12:
        hour = 0
    return hour if 0 <= hour <= 23 else None


def _weekday_of(iso_day: Any) -> str | None:
    if not isinstance(iso_day, str):
        return None
    try:
        return WEEKDAYS[datetime.date.fromisoformat(iso_day).weekday()]
    except ValueError:
        return None


def _events(page: dict[str, Any]) -> list[dict[str, Any]]:
    return page.get("events") or []


def _words(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9]+", text.lower()) if len(word) > 2}


def _names(page: dict[str, Any]) -> str:
    labels = [item.get("label", "") for item in [*_events(page), *(page.get("backlog") or [])]]
    return "On the board: " + ", ".join(label for label in labels if label) if labels else ""


def _settled(turn: Turn, done: str, declined: str) -> str:
    """Report what the last tool actually returned, decline included."""
    return declined if _refused(turn) else done


#: How the component reports a client-side tool that raised. Its own literal, not
#: one of ``strings`` -- see `_refused`.
CLIENT_ERROR_PREFIX = "Error:"


def _reports_a_result(body: str) -> bool:
    """Whether a string result is a serialized report rather than a sentence."""
    try:
        return isinstance(json.loads(body), dict | list)
    except json.JSONDecodeError:
        return False


def _refused(turn: Turn) -> bool:
    """Whether the person refused: `denied`, or a bare sentence, since a host may translate it."""
    if turn.last_outcome == "denied":
        return True
    if turn.last_outcome == "failed":
        return False
    if not isinstance(turn.last, str):
        return False
    body = turn.last.strip()
    return not (_reports_a_result(body) or body.startswith(CLIENT_ERROR_PREFIX))


def _board_refused(turn: Turn) -> str | None:
    """The board's own reason for refusing, or None; the outcome says so in any language."""
    if turn.last_outcome != "failed":
        return None
    return turn.last.strip() if isinstance(turn.last, str) else "the board refused it"



def _rows(content: Any) -> Any:
    """The rows of a list tool's answer, however it is wrapped; text that is no JSON as it is."""
    rows = content
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except json.JSONDecodeError:
            return rows
    if isinstance(rows, dict):
        rows = rows.get("items", rows.get("results", rows.get("events", [])))
    return rows


def _summarise(content: Any, weekday: str | None = None) -> list[str]:
    """The board, or one day of it when the question named a day."""
    rows = _rows(content)
    if isinstance(rows, str):
        return [rows]
    if not isinstance(rows, list) or not rows:
        return ["The board is empty."]
    if weekday is not None:
        return _summarise_day(rows, weekday)
    scheduled = [row for row in rows if isinstance(row, dict) and row.get("day")]
    backlog = [row for row in rows if isinstance(row, dict) and not row.get("day")]
    lines = [f"You have {len(scheduled)} scheduled and {len(backlog)} in the backlog.\n\n"]
    for row in scheduled:
        lines.append(f"- {row.get('title')} on {row.get('day')} at {row.get('start_hour')}:00\n")
    for row in backlog:
        lines.append(f"- {row.get('title')} (backlog)\n")
    return lines


def _summarise_day(rows: list[Any], weekday: str) -> list[str]:
    """One day of the week, in the order the hours run."""
    named = weekday.capitalize()
    on_day = sorted(
        (
            row
            for row in rows
            if isinstance(row, dict) and _weekday_of(row.get("day")) == weekday
        ),
        key=lambda row: row.get("start_hour") or 0,
    )
    if not on_day:
        return [f"Nothing is scheduled on {named}."]
    lines = [f"On {named} you have {len(on_day)}:\n\n"]
    for row in on_day:
        lines.append(f"- {row.get('title')} at {row.get('start_hour')}:00\n")
    return lines
