"""A scripted local model, so the gallery runs with no API key and in CI.

This is a Pydantic-AI `FunctionModel`: a function that plays the part of a model,
reading the message history and emitting either text or a tool call. It routes a
handful of phrasings to the tool sequence they imply, which is enough to
demonstrate every interaction the frontends expose without pretending to be an
LLM. Anything it does not recognise gets a short help reply.

Two rules of the seam it sits behind:

- A response is either all text or all tool calls, never a mix.
- Which round of a turn we are in is derived from the history — the number of
  tool returns recorded since the last user prompt — so the same function serves
  every round without holding state.

The ids it acts on are never guessed. It asks the page for them with the web
component's `read_page` tool and matches the labels the page reported, so the
page stays the authority on what exists and what it is called.
"""

from __future__ import annotations

import csv
import datetime
import io
import html
import json
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from asyncio import sleep
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,
    TextContent,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from agent.surfaces import Drawing, drawing_for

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
    "- *set up a weekly recap* or *list my routines* (prompts that run on a schedule)\n"
    "- *show the facilities rooms* (a connector's view, once `run_rooms_mcp` is connected)\n"
    "- *draw the hours booked per room*, *draw my week*, *draw the longest bookings* or"
    " *draw what is on my screen* (surfaces, which the React app is the one that draws)"
)

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@dataclass(frozen=True)
class Attached:
    """One file the user uploaded, as the run instructions describe it."""

    id: str
    name: str


@dataclass(frozen=True)
class Turn:
    """One user utterance and everything the tools have answered since."""

    prompt: str
    returns: tuple[Any, ...]
    # One per return, from `ToolReturnPart.outcome`: "success", "failed",
    # "denied" or "interrupted". A denied approval is the only refusal in this
    # gallery that says so in a field rather than in prose.
    outcomes: tuple[str, ...] = ()
    # One per return: which tool answered. Only the branches that have to tell
    # their own steps apart from an inserted one read it.
    names: tuple[str, ...] = ()
    # The files this conversation carries. Not read from the messages like
    # everything else above -- see `_attached`.
    attached: tuple[Attached, ...] = field(default_factory=tuple)
    # One per call the transport handed back to be tried again: which tool, and
    # the text it sent with it. Deliberately not among `returns` -- see
    # `_read_turn` for why a retry must not advance `round`.
    retries: tuple[tuple[str, str], ...] = ()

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
        """This turn as if `name` had never been called.

        Every script here reads its position from the number of returns so far, so
        a step inserted in the middle would renumber everything after it — asking a
        question would make the drag think it was the verification read. Lifting the
        inserted step out is what keeps the rest of a branch counting what it always
        counted, and the alternative (name-based state everywhere) is a lot of
        machinery for one optional question.
        """
        keep = [index for index, called in enumerate(self.names) if called != name]
        return Turn(
            prompt=self.prompt,
            returns=tuple(self.returns[index] for index in keep),
            outcomes=tuple(self.outcomes[index] for index in keep),
            names=tuple(self.names[index] for index in keep),
            attached=self.attached,
            retries=self.retries,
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
    turn = _read_turn(messages, _attached(info.instructions))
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
    """The whole script: one utterance plus a round number in, one response out."""
    text = turn.prompt.lower()

    if text.startswith("<task_output"):
        return _report_script(turn)

    pressed = _pressed(turn.prompt)
    if pressed is not None:
        return _pressed_script(turn, available, pressed)

    # Offered on every turn while a widget is attached, so the words decide, as for a file.
    # A chip attached while a call waits joins a turn that began without it, and stays out.
    widget = "read_widget" in available and (turn.round == 0 or "read_widget" in turn.names)
    if widget and _ABOUT_THE_WIDGET.search(text):
        return _widget_script(turn)

    # Which surface is this? The tools the client declared say so, and they differ
    # completely: the board apps register page actions, the admin registers
    # admin-aware ones. Routing on capability rather than on configuration is how
    # one model serves both.
    if "open_changelist" in available:
        return _admin_respond(turn, available, text)

    if _MCP_AGENT.search(text):
        return _child_session_script(turn, available)
    # Before the facilities branch, which answers the same question in a sentence. A
    # drawing names its subject, and one that names the board falls through to the view.
    drawing = drawing_for(text)
    if drawing is not None:
        return _surface_script(turn, available, drawing, instructions)
    # Before every verb below: "show the facilities rooms" holds "show" and "room".
    if _FACILITIES.search(text):
        return _facilities_script(turn, available, instructions)
    # Before every verb below: "ask the planner to find a free hour" holds
    # "find", which the scroll branch would otherwise take.
    if _PLANNER.search(text):
        return _delegate_script(turn, available)

    # Before every verb below, because with a file in hand the verb is about the
    # file: "add these to the board" is an import, not a booking.
    #
    # Both halves of the condition are load-bearing. The manifest is derived from
    # the message history rather than from this run, so it rides *every* later
    # turn of the conversation -- deliberately, so the ids survive a reload. A
    # branch that keyed on the attachment alone would therefore hijack the next
    # "move standup to Friday" for as long as the thread lived.
    if turn.attached and _ABOUT_THE_FILE.search(text):
        return _attachment_script(turn, available)

    # Before the booking branch, which would take "create a routine".
    if _ROUTINE.search(text) and re.search(r"\bbook\b", text) is None:
        return _routine_script(turn, available, text)
    # Before the move branch: "book" and "schedule" are both scheduling verbs, and
    # this one writes through the server rather than through the page.
    if re.search(r"\b(book|schedule|create)\b", text) or re.search(r"^add\b", text):
        return _book_script(turn, available)
    if re.search(r"\b(move|reschedule|drag|shift)\b", text) and "backlog" not in text:
        return _move_script(turn, available)
    if re.search(r"\b(draw|show) the board\b", text):
        return _view_script(turn, available)
    if re.search(r"\b(scroll|jump|show me|find|where is)\b", text):
        return _scroll_script(turn, available)
    if re.search(r"\b(agenda|day view|week view|switch to|open the)\b", text):
        return _navigate_script(turn, available)
    if re.search(r"\b(backlog|first|top|reorder|before)\b", text):
        return _reorder_script(turn, available)
    # Before the filter branch, whose "only" would otherwise take "only the
    # titles": naming the fields a read returns narrows each row, and a filter
    # narrows which rows there are, so the two are different requests.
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
        # Sent once: a scripted call the server refused would be refused again.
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
    "- *ask the planner when Friday is free* (a sub-agent answers it)"
)

MODEL = {"app_label": "board", "model": "event"}


def _admin_respond(turn: Turn, available: set[str], text: str) -> list[Any]:
    # First, as on the board: "open", "show" and "what" all belong to branches
    # below, and a question for the planner may contain any of them.
    if _PLANNER.search(text):
        return _delegate_script(turn, available)
    if re.search(r"\b(rename|retitle|call it|change the title)\b", text):
        return _rename_script(turn, available)
    if re.search(r"\b(open|list|show|go to)\b", text) and "admin" not in text:
        return _changelist_script(turn, available)
    if re.search(r"\b(how many|count)\b", text):
        return _count_script(turn, available)
    if re.search(r"\b(registered|models|admin|what)\b", text):
        return _admin_models_script(turn, available)
    return [ADMIN_HELP]


def _changelist_script(turn: Turn, available: set[str]) -> list[Any]:
    """Navigate, which in an admin means a full page reload.

    `open_changelist` carries `x-navigates`, so the component writes a checkpoint,
    lets the browser leave, and completes the tool call from the page it lands on.
    The result this round sees is that landed page — the round trip is an
    observation point rather than a dropped conversation.
    """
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


def _rename_script(turn: Turn, available: set[str]) -> list[Any]:
    """Find it, open its form, type, save — across two page reloads.

    This is the multi-page shape in full: a server tool to find the row, a
    navigating tool to reach it, a destructive tool the user confirms, and a
    second navigating tool whose result is the page Django rendered in reply,
    validation errors included.
    """
    needed = {"query_model", "open_changeform", "fill_field", "submit_form"}
    if not needed <= available:
        return [_missing_tools(", ".join(sorted(needed)))]
    old, new = _rename_parts(turn.prompt)
    if new is None:
        return ['Say it as *rename standup to "Morning standup"*.']
    if turn.round == 0:
        return [
            _call(
                "query_model",
                {**MODEL, "filter": {"title__icontains": old}, "fields": ["id", "title"], "limit": 1},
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


def _rename_parts(prompt: str) -> tuple[str, str | None]:
    match = re.search(r"rename\s+(.+?)\s+to\s+(.+?)\s*$", prompt, re.I)
    if match is None:
        return prompt, None
    return match.group(1).strip(), match.group(2).strip().strip("\"'")


# --- the board surface --------------------------------------------------------


def _move_script(turn: Turn, available: set[str]) -> list[Any]:
    """Read the page, drag the card onto the slot, read the page again, report.

    The drag is what persists the move: the page's own drop handler posts it to
    the board API, which is also the operation this agent could have called
    directly as a spec tool. Driving the page is the point — the user watches the
    card move.

    The fourth step is there because of what the third one cannot tell us.
    `drag_and_drop` returns as soon as it has dispatched the drag; whether the
    page's own save succeeded is invisible to it, so a refused move (the slot was
    already taken) still comes back as a successful tool call. Reading the page a
    second time is how the claim gets checked before it is made. An agent that
    drives a page instead of calling the operation trades the server's answer for
    the visible action, and this is the price of that trade.

    One step is optional, and finding out why is what put it here. "Move standup to
    Friday" names a day and not an hour, and the board has four Friday slots — this
    used to take the first one, silently. So the ambiguity is the trigger: when more
    than one slot fits what the user said, ask which, using `ask_user`.

    That is a *frontend* tool, offered by the component when the host sets
    `askUser`. The agent calls it, the browser renders a card, and the answer comes
    back as that call's result — an ordinary client tool whose handler is a person.
    Nothing is configured server-side, and the options are the slots the page
    reported rather than a list held here, so the user is offered what exists.
    """
    if not {"read_page", "drag_and_drop"} <= available:
        return [_missing_tools("read_page and drag_and_drop")]
    if turn.round == 0:
        return [_call("read_page", {})]
    # Lifted out before the rounds below are counted -- see `Turn.without`.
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
        # More than one slot fits, or none does. Both are questions, and only one of
        # them is worth asking twice: having already asked and still not got a slot,
        # say how to phrase it rather than showing another card.
        if answer is None and "ask_user" in available:
            return [_ask_which_slot(page, card, choices)]
        return ["Tell me which day and hour to move it to, for example *Friday at 11:00*."]
    if turn.round == 2:
        if _refused(turn):
            return ["I left it where it was."]
        return [_call("read_page", {})]
    # The page reports when it is mid-save, so the verification waits for it
    # instead of racing it. Bounded: the client stops the loop at ten rounds, and
    # a page stuck saving is itself the answer.
    if _as_page(turn.last).get("saving") is True and turn.round < 6:
        return [_call("read_page", {})]
    return [_verdict(turn, answer)]


def _slot_choices(
    page: dict[str, Any], prompt: str, answer: Any = None
) -> list[dict[str, Any]]:
    """The slots consistent with the day and hour that were mentioned.

    Cardinality is the whole reason this exists rather than a first-match lookup:
    one slot means go, several mean ask, none means the utterance said nothing
    about where. An occupied slot is still a choice here — naming one outright is
    allowed to fail, and it failing visibly is what the verification read is for.
    The question offers only free ones, which is `_ask_which_slot`'s job.

    An answer is matched to a label first and only then parsed, because the options
    came from the page: a chosen one is that slot, whatever its label happens to
    read like, and a host free to label a slot "Friday morning" should not need the
    parser to understand it.

    Text that matches no label is parsed, and that is what makes `allow_custom`
    real: type *Friday at 17:00* and it resolves even if the card showed four other
    slots. An answer that narrows to nothing falls back to what was already known,
    so "wherever you like" leaves the original ambiguity in place instead of
    replacing it with silence.
    """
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
    """Ask which slot, offering the free ones among the candidates.

    Occupied slots are dropped here and only here: offering a cell that is already
    held would be inviting the user to pick a move the board will refuse.
    """
    taken = {(event.get("day"), event.get("hour")) for event in _events(page)}
    free = [slot for slot in choices if (slot.get("day"), slot.get("hour")) not in taken]
    label = card.get("label", "it")
    if not free:
        # Nothing worth offering, so ask in words rather than showing an empty card.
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
    """Did the move actually take? Compare the page before and after.

    The target is resolved from the first page read, the same way the drag resolved
    it — including the answer to any question — so the claim is checked against the
    slot the drag actually aimed at rather than a re-reading of the utterance.
    """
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
    """Reordering within the backlog list, by dragging one card onto another."""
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
    return [_settled(turn, "Reordered the backlog.", "I left the backlog alone.")]


def _server_reorder_script(turn: Turn) -> list[Any]:
    """The same reorder with no page, through the board's own spec tools."""
    if turn.round == 0:
        return [_call("list_events", {})]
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
    """Write a piece of the host's own state, through the tools it registered.

    `set_board` is stamped destructive by `registerPageState`, and this page's
    `confirmPredicate` returns false for it — so changing a filter does not
    prompt while a drag still does. The predicate is authoritative in both
    directions, which a static schema flag cannot be.
    """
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
    # The rooms are the page's, so match on the words it uses rather than a list
    # held here. Anything unrecognised falls back to showing everything.
    for word in re.findall(r"[A-Za-z]+", prompt):
        if word.istitle() and word.lower() not in {"filter", "room", "show", "only", "hide"}:
            return word
    return "all"


def _book_script(turn: Turn, available: set[str]) -> list[Any]:
    """Write through the server, which is where the approval gate lives.

    Nothing in this script mentions the gate, and that is the point. A gated call
    is deferred rather than executed: the run finishes on an interrupt, the
    component asks, and the resumed run delivers the tool return this script is
    already waiting for. So the round it sees is the round it would have seen
    unguarded, which is what makes gating a deployment decision rather than
    something a model has to be taught.

    The denial is the exception it does have to read, because a denied call also
    comes back as a tool return.
    """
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
        # The board itself refused -- a slot already taken reaches the model as
        # a `ServiceConflict` rendered into `{"error": ...}`, which is an
        # ordinary successful tool return carrying `outcome == "success"`. So
        # neither `_refused` nor the outcome says anything, and the only signal
        # is the shape of the content.
        #
        # Read before the fields below, because they are all absent on a refusal
        # and every one of them has a fallback: `title` becomes "it", `day` is
        # missing, and the answer used to be "Added it to the backlog." for a
        # write that created nothing. `_import_verdict` has always read this
        # correctly for a batch; the single booking had the same three outcomes
        # and read only one of them.
        return [f"The board refused that: {legacy}"]
    title = event.get("title") or "it"
    if event.get("day"):
        return [f"Booked {title} for {event['day']} at {event.get('start_hour')}:00."]
    return [f"Added {title} to the backlog."]


# --- the file the user attached -----------------------------------------------

# What makes an utterance about the attachment rather than about the board. Kept
# narrow on purpose: see the routing comment in `_respond`.
_ABOUT_THE_FILE = re.compile(r"\b(import|csv|file|attachment|attached|upload(?:ed)?|these)\b")

_ASKING_WHAT_IT_SAYS = re.compile(r"\b(what|read|says?|show|summar|contain)\b")


def _attachment_script(turn: Turn, available: set[str]) -> list[Any]:
    """Read the uploaded file, and put what it says on the board.

    The bytes never came through the conversation. The composer uploaded them to
    `attachments/` and sent an id, the server turned the ids into a manifest this
    model reads in its own instructions, and the content is fetched here, in a
    tool call, from the store. So a 2 MB file costs one upload rather than a
    base64 payload on every turn of the thread.

    A real model needs none of this spelled out; the manifest already names the
    tool to call. The parsing below is what an LLM would do with the CSV text once
    it had it, written out longhand because this stand-in cannot read.
    """
    if "read_attachment" not in available:
        # The tool is per-request and only exists when a store is configured, so
        # this is the reply a mount without `attachment_store=` would give.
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
        # One round, one call per row -- which is how a model that has just read
        # three rows actually behaves. Each call is gated independently, so the
        # component renders three cards and the run resumes once they are all
        # answered. Approving two and denying one is a supported outcome, and the
        # report below is written to describe it.
        return [_calls([("create_event", row) for row in rows])]
    return [_import_verdict(turn, attached.name)]


def _csv_rows(content: str) -> list[dict[str, Any]]:
    """The CSV as `create_event` arguments, one dict per usable row.

    Weekday names are resolved here rather than shipped as dates, so the sample
    file does not go stale — a fixed `2026-08-19` in the repository would import
    into the past a month later. A row with only one of day and hour lands in the
    backlog rather than half-scheduled, which is the service's own rule for an
    event with no slot.
    """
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
    """An ISO date as itself, a weekday name as that day of the week on screen.

    Deliberately not `_next_weekday`, which is what a spoken booking uses. A file
    listing "Wednesday" is describing the week the board is showing, so resolving
    it forwards would put half an import into next week — correct by the letter
    and invisible in a grid that displays one week. A booking is a request about
    the future and does resolve forwards. The two readings differ because the
    utterances do.
    """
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
    """Report the import from the returns, not from the calls that were made.

    Three rows can end three ways and every one of them is a tool *return*, so the
    calls say nothing: counting them would report three imports for one approval.
    Each return is read instead, and the three are told apart by what came back —

    - the created event, so the row landed;
    - `outcome == "denied"`, so the person said no to that card;
    - `outcome == "failed"`, so the board itself refused. That is the service's
      own `ServiceConflict` reaching the model, which is what a slot already
      taken looks like from here. It used to arrive as a successful return
      carrying `{"error": ...}` and told apart by that key; since
      djangorestframework-pydantic-ai 0.25 it is a failed one carrying the
      sentence, and the flag is what says so rather than the shape.

    A demo that reported only the first of those would call a refused import a
    success, which is the failure mode worth writing out.
    """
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
            # Neither flag, and no row came back. Pre-0.25 this is where a board
            # refusal landed, carrying its reason under `error`; after it, it is
            # a shape nothing here produces, and reporting it as a refusal is
            # the safe direction -- an import that says a row was refused when
            # it landed is a worse demo than one that says so when it did not.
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
    """The week note, which lives in AG-UI shared state rather than in the board.

    Two shapes, and the second is the interesting one. Given a body, this writes it
    straight through. Told to summarise the week into the note, it reads the board
    first and writes what it found — two tools, the second's argument coming from
    the first's result, with the page re-rendering off the state snapshot rather
    than off either tool's return value.
    """
    if "write_week_note" not in available:
        return [_missing_tools("write_week_note, read_week_note")]
    text = turn.prompt.lower()
    body = _note_body(turn.prompt)
    if body is None and re.search(r"\b(what|read|say|says|show|does)\b", text):
        if turn.round == 0:
            return [_call("read_week_note", {})]
        return [str(turn.last)]
    if body is None:
        # No body given: read the week, then write what it says.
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


def _titles_script(turn: Turn, available: set[str]) -> list[Any]:
    """Ask the board for one field, the way a model reading the tool first would.

    `list_events` declares a `fields` argument its serializer reads, and the tool
    documents answering with a page: `{"items": [...], "page", "totalPages",
    "hasNext"}`. A model that takes the second fact as the scope of the first asks
    for `items` -- and the serializer renders one event at a time, so it has no
    `items` field and refuses the name. That refusal comes back as a retry rather
    than as the end of the run, carrying the serializer's own words and a
    sentence saying the selection applies to each item, so the second call is
    the one a model reading that sentence makes.

    The first call is scripted to be wrong on purpose. A demo that only ever
    sends a correct selection would show nothing a reader could not have
    guessed; this one shows what happens to the mistake a real model is most
    likely to make here, and that it costs one round instead of the turn.
    """
    if "list_events" not in available:
        return [_missing_tools("list_events")]
    if turn.round == 0:
        said = turn.retried("list_events")
        if not said:
            return [_call("list_events", {"fields": "items"})]
        # Read the retry rather than assuming it. Only a refusal of the selection
        # is answered by changing the selection; anything else, or a second
        # refusal after the correction, is reported rather than tried again,
        # because a script that re-sent a call on every retry would spend the
        # whole retry budget and end the run on an error the reader never sees
        # the cause of.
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
    # The page says whether it is the whole board, so the answer can too.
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
_MCP_AGENT = re.compile(r"\bmcp agent\b")
_FACILITIES = re.compile(r"\bfacilities\b")
_REPORT = re.compile(r"^<task_output[^>]*>\n?(.*?)\n?</task_output>", re.DOTALL)


def _child_session_script(turn: Turn, available: set[str]) -> list[Any]:
    """Start a child session on the MCP agent with the question alone, then say where it went."""
    if "start_session" not in available:
        return [_missing_tools("start_session")]
    if turn.round == 0:
        question = _MCP_AGENT.split(turn.prompt.lower(), maxsplit=1)[-1].strip(" ,:")
        task = question or "what is on the board?"
        return [_call("start_session", {"agent": "mcp", "prompt": task})]
    receipt = turn.last
    thread = getattr(receipt, "thread_id", None) or (
        receipt.get("thread_id") if isinstance(receipt, dict) else None
    )
    if thread is None:
        return [f"The MCP agent could not take that: {getattr(receipt, 'reason', receipt)}"]
    return [
        "I have asked the MCP agent in a thread of its own; open it from the card to watch. "
        "When it reports I answer here, which shows once this thread is opened again."
    ]


def _report_script(turn: Turn) -> list[Any]:
    """Answer the user from a child's `<task_output>` report, which arrives as the prompt."""
    found = _REPORT.search(turn.prompt)
    said = html.unescape(found.group(1)).strip() if found else turn.prompt
    return [f"The MCP agent reports: {said}"]


def _delegate_script(turn: Turn, available: set[str]) -> list[Any]:
    """Hand the question to the planner sub-agent, then report what it said.

    The task is the user's own sentence, unedited. A delegated run never sees
    the parent's conversation, so whatever the planner needs has to be in the
    task -- and the sentence the user typed already names the day.
    """
    if "delegate_task" not in available:
        return [_missing_tools("delegate_task")]
    if turn.round == 0:
        return [_call("delegate_task", {"agent_name": "planner", "task": turn.prompt})]
    if turn.last_outcome != "success":
        return [f"The planner could not answer that: {turn.last}"]
    return [f"The planner says: {turn.last}"]


def build_scripted_planner() -> FunctionModel:
    """The planner sub-agent's stand-in model, in the same two-rule shape.

    Both halves of a `FunctionModel`, where the parent's has only the streamed
    one. The parent is always streamed by the transport; a child is streamed
    only when something handles its events. `SubAgentObserver` does, and a
    `SubAgents` left unwrapped does not, so with only the streamed half the
    planner would crash rather than answer quietly -- and a test showing the
    observer is what draws the hand-off would be measuring the crash.
    """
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
        yield chunk


def _planner_respond(turn: Turn, today: datetime.date) -> list[Any]:
    """One tool call for the day the task names, then the answer in a sentence.

    The day resolves inside the week the board shows, as an imported file's
    does: a person asking when Friday is free is looking at a grid with one
    Friday in it.
    """
    weekday = _named_weekday(turn.prompt) or WEEKDAYS[today.weekday()]
    if turn.round == 0:
        return [_call("free_hours", {"day": _this_week(weekday, today)})]
    answer = turn.last if isinstance(turn.last, dict) else {}
    hours = answer.get("free") or []
    label = f"{weekday.capitalize()} {answer.get('day', '')}".strip()
    if not hours:
        return [f"{label} is fully booked."]
    return [f"{label} is free at " + _join([f"{hour}:00" for hour in hours]) + "."]


def build_scripted_reviewer() -> FunctionModel:
    """The approval reviewer's stand-in, which answers the question `agent/server.py` asks.

    The reviewer is a second model asked one yes/no question about a gated call, where
    `no` runs the call without the person and `yes` leaves the approval card up. This
    one reads the call it was shown and says `yes` when a booking takes a slot on the
    week, and `no` when it only adds a card to the backlog, which is what the question
    asks. It never sees the person's words as instructions, and neither should a real
    reviewer: the harness frames the call as data.
    """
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
    """The uploaded files, read out of this run's own instructions.

    The one place this script reads its instructions instead of its messages, and
    that is where the manifest is: the server delivers it as additional run
    instructions, fenced and labelled as client-supplied data, so it is never
    merged into the operator's prompt, never stored on the thread, and never
    echoed back to the browser. A real model reads it the same way — as a list of
    ids it may pass to `read_attachment` — and this parses the lines it would read.

    The label is checked before the lines are matched, so a page that described
    itself in the same shape could not be mistaken for a file.
    """
    if not instructions or _MANIFEST_LABEL not in instructions:
        return ()
    return tuple(
        Attached(id=match.group("id").strip(), name=match.group("name").strip())
        for match in _MANIFEST_LINE.finditer(instructions)
    )


def _read_turn(messages: Sequence[ModelMessage], attached: tuple[Attached, ...]) -> Turn:
    """Pull the current utterance and the tool returns recorded after it."""
    prompt = ""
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
                prompt = content if isinstance(content, str) else _flatten(content)
                # A new utterance resets the round count.
                returns = []
                outcomes = []
                names = []
                retries = []
            elif isinstance(part, ToolReturnPart) and part.outcome == "retried":
                # From pydantic-ai 2.60 the same handed-back call is the call's
                # own `ToolReturnPart`, marked `retried`, rather than the
                # `RetryPromptPart` below. It is the same event, so it is read the
                # same way: kept apart from `returns`, for the reasons the next
                # arm gives. Both arms stay because the declared slim floor
                # predates the change; today the harness extra pulls a newer
                # release, so no resolution here produces the old part, and
                # `test_both_retry_shapes_are_read_as_retries` builds both.
                said = part.content if isinstance(part.content, str) else str(part.content)
                retries.append((part.tool_name, said))
            elif isinstance(part, ToolReturnPart):
                returns.append(part.content)
                outcomes.append(part.outcome)
                names.append(part.tool_name)
            elif isinstance(part, RetryPromptPart) and part.tool_name:
                # A call the transport handed back arrives as its own part, not
                # as a `ToolReturnPart`: nothing ran, and the model is being
                # asked to try again rather than told a result. So it is kept
                # apart from `returns` rather than counted as one. Counted, it
                # would advance `round` the way an inserted step would (see
                # `Turn.without`), and every script here reads its position from
                # that number -- a retry on round zero would read as round one,
                # and the script would answer from a "result" that is an error
                # message. Left out entirely, the script would see round zero
                # again and send the same call again until the retry budget ran
                # out. Kept separately, a script that expects a retry can read
                # it, and the ones that do not are unaffected.
                #
                # A retry with no tool name is the output validator's, which no
                # script here provokes.
                said = part.content if isinstance(part.content, str) else str(part.content)
                retries.append((part.tool_name, said))
    return Turn(
        prompt=prompt,
        returns=tuple(returns),
        outcomes=tuple(outcomes),
        names=tuple(names),
        attached=attached,
        retries=tuple(retries),
    )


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
    """Resolve "Thursday at 15:00" against the slots the page reported.

    Weekday names are compared against each slot's own date, so the calendar
    lives in the page rather than in this function.
    """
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
    """Pull a title, and a day and hour if the utterance carries both.

    With no day and hour the event lands in the backlog, which is the service's
    own rule rather than something this script decides.
    """
    match = _BOOKING.search(prompt.strip())
    if match is None:
        return None, None, None
    title = match.group(1).strip(" .!?").capitalize()
    if not title:
        return None, None, None
    iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", prompt)
    # `_hour` reads the first small number it finds, and an ISO date is full of
    # them, so the date is removed before the time is read rather than after.
    hour = _hour(prompt.replace(iso.group(1), " ") if iso else prompt)
    if iso is not None:
        return title, iso.group(1), hour
    weekday = _named_weekday(prompt)
    if weekday is None:
        return title, None, hour
    return title, _next_weekday(weekday, datetime.date.today()), hour


def _next_weekday(name: str, today: datetime.date) -> str:
    """The next occurrence of a weekday, today included.

    A page-driven move resolves a weekday against the slots the page reported, so
    the page stays the authority. A server-side booking has no page in the path,
    so this is the one place the script picks a date itself.
    """
    ahead = (WEEKDAYS.index(name) - today.weekday()) % 7
    return (today + datetime.timedelta(days=ahead)).isoformat()


def _named_weekday(prompt: str) -> str | None:
    """The weekday a phrase names, matched on three letters so "Thu 13" counts.

    Three letters because the page labels a day its own way -- "Thu 13" in the
    grid header -- and a skill's prompt is filled from that label. Matching the
    full word would make a templated question unanswerable for the reason that it
    was answered accurately.
    """
    return next((day for day in WEEKDAYS if day[:3] in prompt.lower()), None)


def _match_route(prompt: str) -> str | None:
    for route in ("agenda", "day", "week"):
        if route in prompt.lower():
            return route
    return None


def _hour(prompt: str) -> int | None:
    """The hour a phrase names, preferring one written as a time.

    Two patterns, tried in order, because a bare number is the loosest possible
    reading: "Fri 14 10:00" carries a day of the month before it carries an hour,
    and 14 is a perfectly plausible hour. An explicit `10:00` or `10am` says what it
    is, so it wins; a bare number is still accepted, since *move it to 11* is a
    reasonable thing to type.
    """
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
    """Whether the last tool return was a refusal rather than a result.

    A refused action is a tool *return*, not an error, which is why an answer
    reads the result instead of assuming the action happened: the tool call looks
    identical either way.

    The two mechanisms this gallery shows refuse differently, and only one of them
    is structured:

    - A **server-side** approval the user denies comes back with
      ``ToolReturnPart.outcome == "denied"``. That flag is the reliable signal, and
      it is checked first.
    - A **client-side** confirmation the user cancels is an ordinary successful
      tool result, and its content is the component's ``declinedAction`` string.
      Nothing in the result says "declined" in a field.

    The second case is read by **shape, not by wording**, and this repo is the
    reason. ``declinedAction`` is one of the component's ``strings``, so it is the
    host's to replace — and the Svelte app, the one built to demonstrate exactly
    that, sets it to "Vom Benutzer abgelehnt." Matching on the English words
    "declined", "denied" or "cancel" therefore misses a decline in the frontend
    most likely to produce one, and the move is then reported with a sentence
    blaming the *board* for a choice the person made.

    What is not the host's to replace is the shape. A page action that ran reports
    what it did as an object — ``{"dragged": true, ...}``, ``{"ok": true, ...}``, a
    page snapshot — while a refusal is a bare sentence. So a bare sentence is a
    refusal, in any language. The one bare sentence that is not is the component's
    own report of a tool that threw, which it prefixes itself: that prefix is a
    literal in the component rather than one of ``strings``, so unlike the decline
    it does not move with the language.
    A third case arrived with djangorestframework-pydantic-ai 0.25, and it is
    why this function no longer answers on shape alone. The board's own refusal
    used to come back as ``{"error": ...}`` -- an object, so the shape rule read
    it as a result and this returned False. It is now a bare sentence carrying
    ``outcome == "failed"``, which the shape rule alone would read as a decline:
    the demo would answer a slot the board rejected with "Nothing was booked",
    blaming the person for a choice the *board* made. That is the same confusion
    this docstring warns about above, running the other way.

    So a failed outcome is excluded here and answered by `_board_refused`
    instead. What is left for the shape rule is the one case that still has no
    field: a client-side decline, which is an ordinary successful return whose
    content is a sentence the host may have translated.
    """
    if turn.last_outcome == "denied":
        return True
    if turn.last_outcome == "failed":
        # The board refused. A different answer, and `_board_refused` gives it.
        return False
    if not isinstance(turn.last, str):
        return False
    body = turn.last.strip()
    return not (_reports_a_result(body) or body.startswith(CLIENT_ERROR_PREFIX))


def _board_refused(turn: Turn) -> str | None:
    """The board's own reason for refusing, or None if it did not.

    ``outcome == "failed"`` is the structural signal, new in
    djangorestframework-pydantic-ai 0.25: a ``ServiceError`` raised by a spec is
    reported as a failed tool call rather than returned as a successful one
    carrying ``{"error": ...}``. Reading the flag rather than the content means
    this does not care what the message says or which language it is in -- the
    same reason `_refused` reads the decline by shape rather than by wording.
    """
    if turn.last_outcome != "failed":
        return None
    return turn.last.strip() if isinstance(turn.last, str) else "the board refused it"



def _summarise(content: Any, weekday: str | None = None) -> list[str]:
    """The board, or one day of it when the question named a day.

    The day is why this takes an argument. A templated skill sends *What is on Thu
    13?* with the day filled in by the page, and answering it with the whole week
    would be a demo that reads well and lies -- the question would name a day the
    answer ignored.
    """
    rows = content
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except json.JSONDecodeError:
            return [rows]
    if isinstance(rows, dict):
        # ``items`` is the pagination envelope every list spec tool answers with --
        # never a bare array, so that "there is more" is sayable at all. It is
        # checked first because it is the shape this gallery's own transport
        # produces; the other two are what a hand-rolled DRF list or a bespoke
        # service returns, and a reader adapting this file may well have one.
        #
        # A model reading the real thing also gets ``page`` / ``totalPages`` /
        # ``hasNext`` beside the rows, which is what lets it ask for the next page
        # rather than answering confidently from the first hundred.
        rows = rows.get("items", rows.get("results", rows.get("events", [])))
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
