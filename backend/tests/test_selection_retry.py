from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from pydantic_ai.messages import ModelRequest, RetryPromptPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.tools import ToolDefinition
from rest_framework.authtoken.models import Token

from agent.scripted import _read_turn
from board.models import Event
from board.serializers import EventSerializer, SelectableEventSerializer
from tests.wire import AUTH, calls, run, text, user_message

PHRASE = "just the titles on the board"


@pytest.mark.django_db(transaction=True)
async def test_a_selection_aimed_at_the_page_is_retried_rather_than_ending_the_run() -> None:
    await _seed()

    events = await run(user_message(PHRASE))

    made = calls(events)
    assert [call.name for call in made] == ["list_events", "list_events"], (
        f"the refused selection should be followed by a corrected one, got {made!r}"
    )
    assert made[0].arguments == {"fields": "items"}, "the first call aims at the envelope"
    assert made[1].arguments == {"fields": "title"}, "the second aims at each row"

    errors = [event for event in events if event.get("type") == "RUN_ERROR"]
    assert errors == [], f"a refused selection must not end the run: {errors!r}"

    results = {
        event["toolCallId"]: event for event in events if event.get("type") == "TOOL_CALL_RESULT"
    }
    refused = results[made[0].id]
    assert "`fields`" in refused["content"], refused
    assert "Unknown field `items`." in refused["content"], refused
    assert "each item in `items`" in refused["content"], refused
    # The component settles a card as an error on any `outcome`, so a retry has to carry none.
    assert "outcome" not in refused, refused
    assert "outcome" not in (refused.get("metadata") or {}), refused

    answer = text(events)
    assert "Standup" in answer and "Write the release notes" in answer, answer


@pytest.mark.django_db(transaction=True)
async def test_the_list_tool_tells_the_model_what_a_selection_applies_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read off the model's request, since the tool catalog endpoint lists no parameters."""
    await _seed()
    served: dict[str, ToolDefinition] = {}
    original = FunctionModel.request_stream

    @asynccontextmanager
    async def recording(
        self: FunctionModel, messages: Any, settings: Any, parameters: Any, *args: Any, **kw: Any
    ) -> AsyncIterator[Any]:
        served.update({tool.name: tool for tool in parameters.function_tools})
        async with original(self, messages, settings, parameters, *args, **kw) as stream:
            yield stream

    monkeypatch.setattr(FunctionModel, "request_stream", recording)

    await run(user_message(PHRASE))

    assert "list_events" in served, f"the model was never offered the list: {sorted(served)}"
    fields = served["list_events"].parameters_json_schema["properties"].get("fields")
    assert fields is not None, "the `fields` argument the spec declares in `shapes` is not on the tool"
    description = fields["description"]
    assert description.startswith("Comma-separated names of the event fields"), description
    assert "each item in `items`, never to the page envelope" in description, description


def test_the_http_list_renders_every_field_when_no_selection_is_sent(db: Any) -> None:
    """The route every frontend reads the board through, unchanged."""
    user = _seed_sync()

    response = Client(headers=AUTH).get("/api/events/")

    assert response.status_code == 200
    assert response.json() == EventSerializer(
        Event.objects.filter(owner=user), many=True
    ).data


def test_the_http_list_honours_the_same_selection(db: Any) -> None:
    """The query string narrows it too, and a refusal is a 400 with the serializer's words."""
    _seed_sync()
    api = Client(headers=AUTH)

    narrowed = api.get("/api/events/", {"fields": "title"})
    refused = api.get("/api/events/", {"fields": "items"})

    assert narrowed.status_code == 200
    assert narrowed.json() == [{"title": "Write the release notes"}, {"title": "Standup"}]
    assert refused.status_code == 400
    assert refused.json() == {"non_field_errors": ["Unknown field `items`."]}


def test_a_render_with_no_request_is_not_narrowed(db: Any) -> None:
    """A shell, a test, a management command: no request, and nothing to read."""
    _seed_sync()
    event = Event.objects.get(title="Standup")

    assert SelectableEventSerializer(event).data == EventSerializer(event).data


async def _seed() -> None:
    user = await get_user_model().objects.acreate(username="demo")
    await Token.objects.acreate(user=user, key="demo-token-not-a-secret")
    await Event.objects.acreate(owner=user, title="Standup", day="2026-08-10", start_hour=9)
    await Event.objects.acreate(owner=user, title="Write the release notes", position=0)


def _seed_sync() -> Any:
    user = get_user_model().objects.create(username="demo")
    Token.objects.create(user=user, key="demo-token-not-a-secret")
    Event.objects.create(owner=user, title="Standup", day="2026-08-10", start_hour=9)
    Event.objects.create(owner=user, title="Write the release notes", position=0)
    return user


@pytest.mark.filterwarnings("ignore:`RetryPromptPart` is deprecated")
def test_both_retry_shapes_are_read_as_retries() -> None:
    """Built by hand, because the pydantic-ai resolved here produces only the newer shape."""
    turn = _read_turn(
        [
            ModelRequest(
                parts=[
                    UserPromptPart(content="list the events"),
                    RetryPromptPart(tool_name="list_events", content="old shape"),
                    ToolReturnPart(
                        tool_name="list_events", content="new shape", outcome="retried"
                    ),
                ]
            )
        ],
        (),
    )

    assert turn.retries == (("list_events", "old shape"), ("list_events", "new shape"))
    assert turn.returns == ()
    assert turn.outcomes == ()
