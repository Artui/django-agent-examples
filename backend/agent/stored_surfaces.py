from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from ag_ui.core import AssistantMessage, Message, ToolMessage
from django.http import HttpRequest
from django_ag_ui import ThreadActivity, a2ui_activity

# The React app's catalog (`react/src/assistant/boardCatalog.ts`): a call does not name it,
# so a second id would need the old surfaces told apart here.
BOARD_CATALOG_ID = "https://github.com/Artui/django-agent-examples/a2ui/board/v1"


class StoredSurfaces:
    """A reopened thread's surfaces, rebuilt from the `render_a2ui` calls it stores."""

    async def activities_for(
        self, thread_id: str, *, messages: Sequence[Message], request: HttpRequest
    ) -> Sequence[ThreadActivity]:
        calls = {
            call.id: call.function
            for message in messages
            if isinstance(message, AssistantMessage)
            for call in message.tool_calls or []
            if call.function.name == "render_a2ui"
        }
        return [
            _surface(message, json.loads(calls[message.tool_call_id].arguments))
            for message in messages
            if isinstance(message, ToolMessage)
            and message.tool_call_id in calls
            and _was_painted(message)
        ]


def _was_painted(result: ToolMessage) -> bool:
    """Whether the call drew: a refused one is stored too, answered with its problems."""
    return result.content.startswith("Surface ")


def _surface(result: ToolMessage, arguments: dict[str, Any]) -> ThreadActivity:
    """The activity the run pushed, under the id it had, after the result it followed."""
    surface = arguments["surfaceId"]
    operations: list[dict[str, Any]] = [
        {"createSurface": {"surfaceId": surface, "catalogId": BOARD_CATALOG_ID}},
        {"updateComponents": {"surfaceId": surface, "components": arguments["components"]}},
    ]
    if arguments.get("data") is not None:
        filled = {"surfaceId": surface, "path": "/", "value": arguments["data"]}
        operations.append({"updateDataModel": filled})
    return ThreadActivity(
        event=a2ui_activity(
            [{"version": "1.0", **operation} for operation in operations],
            message_id=f"a2ui-surface-{result.tool_call_id}",
        ),
        after_message_id=result.id,
    )
