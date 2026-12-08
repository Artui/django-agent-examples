from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Any

import pytest
from django.core import checks
from django_spec_agents.guides import Guide

import agent.scripted as scripted
from agent import guide_sets
from agent.admin_server import INSTRUCTIONS as ADMIN_INSTRUCTIONS
from agent.admin_server import agent as admin
from agent.server import INSTRUCTIONS as BOARD_INSTRUCTIONS
from agent.server import agent as board
from tests.test_connectors_oauth import seeded  # noqa: F401
from tests.wire import run, user_message

PAGE_MECHANICS = re.compile(r"read_page|page|drag|scroll|reload|DOM|slot|filter", re.I)


def _tool(name: str) -> dict[str, Any]:
    return {"name": name, "description": name, "parameters": {"type": "object"}}


# The board apps' browser tools, sent on every run below so only the route can decide.
BROWSER_TOOLS = [_tool(name) for name in sorted(guide_sets.BOARD_CLIENT_TOOLS)]


def _place(route_id: str) -> list[dict[str, Any]]:
    value = json.dumps({"label": route_id.title(), "href": f"/{route_id}", "route_id": route_id})
    return [{"description": "place", "value": value}]


@pytest.fixture
def instructions(monkeypatch: Any) -> list[str]:
    seen: list[str] = []
    respond = scripted._respond

    def spy(turn: Any, available: set[str], given: str = "") -> list[Any]:
        seen.append(given)
        return respond(turn, available, given)

    monkeypatch.setattr(scripted, "_respond", spy)
    return seen


def _registered_at_startup() -> str:
    probe = (
        "import django; django.setup(); from django.core.checks import registry; "
        "print(*[c.__name__ for c in registry.registry.get_checks() if 'guide' in c.__name__])"
    )
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "demo.settings"}
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, env=env)
    return done.stdout.strip()


def _ran_on(route_id: str, seen: list[str]) -> str:
    from asgiref.sync import async_to_sync

    async_to_sync(run)(
        user_message("what is on the board?"),
        tools=BROWSER_TOOLS,
        context=_place(route_id),
        thread=f"thread-{route_id}",
    )
    return seen[0]


def test_the_instruction_strings_name_no_page_mechanics() -> None:
    assert PAGE_MECHANICS.findall(BOARD_INSTRUCTIONS) == []
    assert PAGE_MECHANICS.findall(ADMIN_INSTRUCTIONS) == []


def test_on_the_agenda_the_run_carries_the_no_drop_targets_guide(
    seeded: None, instructions: list[str]
) -> None:
    given = _ran_on("agenda", instructions)

    assert "# Guide: agenda-has-no-drop-targets" in given
    assert "# Guide: moving-to-a-slot" not in given


def test_on_the_week_the_run_carries_the_slot_guide_and_not_the_agenda_one(
    seeded: None, instructions: list[str]
) -> None:
    given = _ran_on("week", instructions)

    assert "# Guide: moving-to-a-slot" in given
    assert "# Guide: agenda-has-no-drop-targets" not in given


def test_the_guides_check_is_registered_and_passes() -> None:
    assert guide_sets.check_mount_guides in checks.registry.registry.get_checks()
    assert _registered_at_startup() == "check_mount_guides"
    assert board.check_guides() == []
    assert admin.check_guides() == []
    assert guide_sets.check_mount_guides(None) == []


def test_the_guides_check_reads_the_mounts(monkeypatch: Any) -> None:
    stray = Guide(name="stray", description="Names a tool no run has.", body="x", tools=("fly",))
    monkeypatch.setattr(board, "_guides", (*board._guides, stray))

    assert [error.id for error in guide_sets.check_mount_guides(None)] == ["django_spec_agents.E004"]


@pytest.mark.parametrize(("arm", "loaded"), [("off", 0), ("deferred", 0), ("auto", 4)])
def test_the_comparison_arms_change_only_what_loads(
    monkeypatch: Any, arm: str, loaded: int
) -> None:
    monkeypatch.setenv("GALLERY_GUIDES", arm)
    guides = guide_sets.load("board")

    assert len(guides) == (0 if arm == "off" else 7)
    assert sum(guide.auto_load for guide in guides) == loaded
