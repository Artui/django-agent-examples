from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth import get_user_model
from rest_framework.authtoken.models import Token

from board.models import Event
from tests.wire import answered, calls, run, text, tool_calls, user_message

ASK_USER: dict[str, Any] = {
    "name": "ask_user",
    "description": "Ask the user a question and wait for their answer.",
    "parameters": {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}},
            "allow_custom": {"type": "boolean"},
        },
        "required": ["question"],
    },
}

READ_PAGE: dict[str, Any] = {
    "name": "read_page",
    "description": "Read the board's addressable surface.",
    "parameters": {"type": "object", "properties": {}},
}

DRAG: dict[str, Any] = {
    "name": "drag_and_drop",
    "description": "Drag one element onto another.",
    "parameters": {
        "type": "object",
        "properties": {"from": {"type": "string"}, "to": {"type": "string"}},
        "required": ["from", "to"],
    },
}

BOARD_TOOLS = [READ_PAGE, DRAG]
BOARD_TOOLS_WITH_ASK = [*BOARD_TOOLS, ASK_USER]

# Thursday 15:00 is occupied, so the free slots are the other three. The page is
# the authority on all of it — these ids and labels are the page's own.
PAGE: dict[str, Any] = {
    "view": "week",
    "slots": [
        {"id": "slot-2026-08-13-15", "label": "Thu 15:00", "day": "2026-08-13", "hour": 15},
        {"id": "slot-2026-08-14-11", "label": "Fri 11:00", "day": "2026-08-14", "hour": 11},
        {"id": "slot-2026-08-14-15", "label": "Fri 15:00", "day": "2026-08-14", "hour": 15},
        {"id": "slot-2026-08-14-17", "label": "Fri 17:00", "day": "2026-08-14", "hour": 17},
    ],
    "events": [
        {"id": "event-1", "label": "Standup", "day": "2026-08-10", "hour": 9},
        {"id": "event-2", "label": "Release checklist", "day": "2026-08-13", "hour": 15},
    ],
    "backlog": [],
}


@pytest.mark.django_db(transaction=True)
async def test_without_the_tool_the_agent_asks_in_prose() -> None:
    """A page that does not offer the question has to be told how to phrase one."""
    await _seed()
    history = [user_message("move standup to Friday")]
    first = await run(*history, tools=BOARD_TOOLS)

    settled = await run(*answered(history, first, PAGE), tools=BOARD_TOOLS)

    assert tool_calls(settled) == [], "nothing to call: the tool does not exist here"
    assert "tell me which day and hour" in text(settled).lower()


@pytest.mark.django_db(transaction=True)
async def test_with_the_tool_it_asks_the_page_which_slots_to_offer() -> None:
    """The options are the free slots the page reported, not a list held server-side."""
    await _seed()
    history = [user_message("move standup to Friday")]
    first = await run(*history, tools=BOARD_TOOLS_WITH_ASK)

    asked = await run(*answered(history, first, PAGE), tools=BOARD_TOOLS_WITH_ASK)

    assert tool_calls(asked) == ["ask_user"]
    question = calls(asked)[0].arguments
    assert question["question"] == "Which slot should Standup move to?"
    assert question["options"] == ["Fri 11:00", "Fri 15:00", "Fri 17:00"], (
        "narrowed to the day the user named, and the taken slot is not offered"
    )
    assert question["allow_custom"] is True


@pytest.mark.django_db(transaction=True)
async def test_the_answer_arrives_as_a_tool_result_and_the_move_proceeds() -> None:
    """One chosen option, and the run continues into the step it was missing."""
    await _seed()
    history, asked = await _asked()

    dragged = await run(*answered(history, asked, "Fri 17:00"), tools=BOARD_TOOLS_WITH_ASK)

    assert tool_calls(dragged) == ["drag_and_drop"]
    assert calls(dragged)[0].arguments == {"from": "event-1", "to": "slot-2026-08-14-17"}


@pytest.mark.django_db(transaction=True)
async def test_a_typed_answer_works_as_well_as_a_chosen_one() -> None:
    """The card offers three slots and the page has four; typing the fourth reaches it."""
    await _seed()
    history, asked = await _asked()

    dragged = await run(*answered(history, asked, "Thursday at 15:00"), tools=BOARD_TOOLS_WITH_ASK)

    assert calls(dragged)[0].arguments == {"from": "event-1", "to": "slot-2026-08-13-15"}


@pytest.mark.django_db(transaction=True)
async def test_a_chosen_option_is_matched_to_the_page_not_parsed() -> None:
    """This label carries no time, so parsing it would only ask the same question again."""
    await _seed()
    worded = {
        **PAGE,
        "slots": [
            {"id": "slot-2026-08-14-9", "label": "Friday morning", "day": "2026-08-14", "hour": 9},
            {"id": "slot-2026-08-14-14", "label": "Friday afternoon", "day": "2026-08-14", "hour": 14},
        ],
    }
    history = [user_message("move standup to Friday")]
    first = await run(*history, tools=BOARD_TOOLS_WITH_ASK)
    history = answered(history, first, worded)
    asked = await run(*history, tools=BOARD_TOOLS_WITH_ASK)
    assert calls(asked)[0].arguments["options"] == ["Friday morning", "Friday afternoon"]

    dragged = await run(*answered(history, asked, "Friday afternoon"), tools=BOARD_TOOLS_WITH_ASK)

    assert calls(dragged)[0].arguments == {"from": "event-1", "to": "slot-2026-08-14-14"}


@pytest.mark.django_db(transaction=True)
async def test_a_written_time_beats_a_bare_number_beside_it() -> None:
    """The page labels a slot `Fri 14 10:00`, where the first number is the day of the month."""
    await _seed()
    history, asked = await _asked()

    dragged = await run(*answered(history, asked, "Friday 14 11:00"), tools=BOARD_TOOLS_WITH_ASK)

    assert calls(dragged)[0].arguments == {"from": "event-1", "to": "slot-2026-08-14-11"}


@pytest.mark.django_db(transaction=True)
async def test_an_answer_naming_no_slot_is_not_asked_again() -> None:
    """One question per turn: a loop of cards is worse than a sentence."""
    await _seed()
    history, asked = await _asked()

    settled = await run(*answered(history, asked, "wherever you like"), tools=BOARD_TOOLS_WITH_ASK)

    assert tool_calls(settled) == []
    assert "tell me which day and hour" in text(settled).lower()


@pytest.mark.django_db(transaction=True)
async def test_the_inserted_question_does_not_renumber_the_steps_after_it() -> None:
    """Counted, the question would make the drag's result look like the second page read."""
    await _seed()
    history, asked = await _asked()
    history = answered(history, asked, "Fri 17:00")
    dragged = await run(*history, tools=BOARD_TOOLS_WITH_ASK)
    history = answered(history, dragged, {"dragged": True, "from": "event-1", "to": "slot-2"})

    verifying = await run(*history, tools=BOARD_TOOLS_WITH_ASK)
    assert tool_calls(verifying) == ["read_page"], "the drag is checked, not assumed"

    moved = {
        **PAGE,
        "events": [
            {"id": "event-1", "label": "Standup", "day": "2026-08-14", "hour": 17},
            PAGE["events"][1],
        ],
    }
    settled = await run(*answered(history, verifying, moved), tools=BOARD_TOOLS_WITH_ASK)

    assert "Standup is now at Fri 17:00" in text(settled)


async def _asked() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The conversation up to the question, and the run that asked it."""
    history = [user_message("move standup to Friday")]
    first = await run(*history, tools=BOARD_TOOLS_WITH_ASK)
    history = answered(history, first, PAGE)
    return history, await run(*history, tools=BOARD_TOOLS_WITH_ASK)


async def _seed() -> None:
    user = await get_user_model().objects.acreate(username="demo")
    await Token.objects.acreate(user=user, key="demo-token-not-a-secret")
    await Event.objects.acreate(owner=user, title="Standup", day="2026-08-10", start_hour=9)
