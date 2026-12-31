from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import AsyncClient

AUTH = {"authorization": "Token demo-token-not-a-secret"}

# The default: no page is involved, so the only tools on offer are the server's
# own. A test that drives a page declares its tools with `tools=`, exactly as a
# browser does — the client's list is what makes a frontend tool exist.
NO_CLIENT_TOOLS: list[dict[str, Any]] = []


@dataclass(frozen=True)
class Call:
    """One tool call, with its argument deltas reassembled."""

    id: str
    name: str
    raw_arguments: str

    @property
    def arguments(self) -> dict[str, Any]:
        return json.loads(self.raw_arguments) if self.raw_arguments else {}


async def run(
    *messages: dict[str, Any],
    resume: list[dict[str, Any]] | None = None,
    thread: str = "thread-test",
    tools: list[dict[str, Any]] | None = None,
    state: dict[str, Any] | None = None,
    path: str = "/agent/",
    auth: dict[str, str] | None = None,
    context: list[dict[str, Any]] | None = None,
    forwarded: dict[str, Any] | None = None,
    run_id: str | None = None,
    client: AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """POST one `RunAgentInput` to the mount at `path` and collect the events it streams back."""
    payload: dict[str, Any] = {
        "threadId": thread,
        "runId": run_id or f"run-{uuid.uuid4().hex[:8]}",
        "messages": list(messages),
        "tools": NO_CLIENT_TOOLS if tools is None else tools,
        "context": [] if context is None else context,
        "state": {} if state is None else state,
        "forwardedProps": {} if forwarded is None else forwarded,
    }
    if resume is not None:
        payload["resume"] = resume
    response = await (client or AsyncClient()).post(
        path,
        data=json.dumps(payload),
        content_type="application/json",
        headers=AUTH if auth is None else auth,
    )
    assert response.status_code == 200, response.content[:400]
    events: list[dict[str, Any]] = []
    async for chunk in response.streaming_content:
        for line in chunk.decode().splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


async def upload(content: bytes, *, name: str, mime: str) -> dict[str, Any]:
    """Upload one file, before any run, and return the ref that a message then carries."""
    response = await AsyncClient().post(
        "/agent/attachments/",
        data={"file": SimpleUploadedFile(name, content, content_type=mime)},
        headers=AUTH,
    )
    assert response.status_code == 201, response.content[:400]
    ref: dict[str, Any] = json.loads(response.content)
    return ref


def user_message(
    content: str, attachments: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """A user turn; refs go in `metadata`, since the AG-UI client deletes undeclared fields."""
    message: dict[str, Any] = {
        "id": f"msg-{uuid.uuid4().hex[:8]}",
        "role": "user",
        "content": content,
    }
    if attachments:
        message["metadata"] = {"attachments": attachments}
    return message


def calls(events: list[dict[str, Any]]) -> list[Call]:
    """Every tool call in the stream, in the order it started."""
    names: dict[str, str] = {}
    deltas: dict[str, list[str]] = {}
    for event in events:
        if event.get("type") == "TOOL_CALL_START":
            names[event["toolCallId"]] = event["toolCallName"]
            deltas.setdefault(event["toolCallId"], [])
        elif event.get("type") == "TOOL_CALL_ARGS":
            deltas.setdefault(event["toolCallId"], []).append(event["delta"])
    return [
        Call(id=call_id, name=name, raw_arguments="".join(deltas[call_id]))
        for call_id, name in names.items()
    ]


def tool_calls(events: list[dict[str, Any]]) -> list[str]:
    return [call.name for call in calls(events)]


def interrupts(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The interrupts a run finished on, which travel inside `RUN_FINISHED.outcome`."""
    for event in events:
        if event.get("type") == "RUN_FINISHED":
            outcome = event.get("outcome") or {}
            if outcome.get("type") == "interrupt":
                return list(outcome["interrupts"])
    return []


def transcript(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The run as messages to resend; a deferred call has no result, and `resume` needs it there."""
    messages: list[dict[str, Any]] = []
    by_parent: dict[str, dict[str, Any]] = {}
    for event in events:
        kind = event.get("type")
        if kind == "TEXT_MESSAGE_START":
            messages.append({"id": event["messageId"], "role": "assistant", "content": ""})
        elif kind == "TEXT_MESSAGE_CONTENT":
            messages[-1]["content"] += event["delta"]
        elif kind == "TOOL_CALL_START":
            parent = event.get("parentMessageId") or event["toolCallId"]
            if parent not in by_parent:
                by_parent[parent] = {
                    "id": parent,
                    "role": "assistant",
                    "content": "",
                    "toolCalls": [],
                }
                messages.append(by_parent[parent])
            by_parent[parent]["toolCalls"].append(
                {
                    "id": event["toolCallId"],
                    "type": "function",
                    "function": {"name": event["toolCallName"], "arguments": ""},
                }
            )
        elif kind == "TOOL_CALL_ARGS":
            _append_arguments(messages, event["toolCallId"], event["delta"])
        elif kind == "TOOL_CALL_RESULT":
            messages.append(
                {
                    "id": event["messageId"],
                    "role": "tool",
                    "toolCallId": event["toolCallId"],
                    "content": event["content"],
                }
            )
    return messages


def _append_arguments(messages: list[dict[str, Any]], call_id: str, delta: str) -> None:
    for message in messages:
        for call in message.get("toolCalls") or []:
            if call["id"] == call_id:
                call["function"]["arguments"] += delta
                return


def answered(
    history: list[dict[str, Any]], events: list[dict[str, Any]], result: Any
) -> list[dict[str, Any]]:
    """`history`, the run that just happened, and the browser's result for its frontend tool."""
    pending = calls(events)
    assert pending, "no frontend tool was called, so there is nothing to answer"
    last = pending[-1]
    return [
        *history,
        *transcript(events),
        {
            "id": f"t-{last.id}",
            "role": "tool",
            "toolCallId": last.id,
            "content": result if isinstance(result, str) else json.dumps(result),
        },
    ]


def approve(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_resolved(interrupt) for interrupt in interrupts(events)]


def deny(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_cancelled(interrupt) for interrupt in interrupts(events)]


def decide(
    events: list[dict[str, Any]], approved: Callable[[Call], bool]
) -> list[dict[str, Any]]:
    """Answer each interrupt on its own, by the call it gates."""
    by_id = {call.id: call for call in calls(events)}
    return [
        _resolved(interrupt)
        if approved(by_id[interrupt["toolCallId"]])
        else _cancelled(interrupt)
        for interrupt in interrupts(events)
    ]


def text(events: list[dict[str, Any]]) -> str:
    return "".join(
        event["delta"] for event in events if event.get("type") == "TEXT_MESSAGE_CONTENT"
    )


def _resolved(interrupt: dict[str, Any]) -> dict[str, Any]:
    return {
        "interruptId": interrupt["id"],
        "status": "resolved",
        "payload": {"approved": True},
    }


def _cancelled(interrupt: dict[str, Any]) -> dict[str, Any]:
    return {"interruptId": interrupt["id"], "status": "cancelled"}
