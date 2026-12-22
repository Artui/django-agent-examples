from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core import checks
from django.test import AsyncClient
from django_admin_agent import bundled_guides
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


def _ran_on(route_id: str, seen: list[str], *posted: dict[str, Any]) -> str:
    from asgiref.sync import async_to_sync

    async def post() -> None:
        # Bound here: older asgiref's `async_to_sync` takes a `context` keyword of its own.
        await run(
            user_message("what is on the board?"),
            tools=BROWSER_TOOLS,
            context=[*_place(route_id), *posted],
            thread=f"thread-{route_id}",
        )

    async_to_sync(post)()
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


def test_a_page_that_can_draw_is_told_to_bind_what_it_draws(
    seeded: None, instructions: list[str]
) -> None:
    # Here, because `test_surfaces` imports from this module.
    from tests.test_surfaces import POSTED

    given = _ran_on("week", instructions, *POSTED)

    assert "# Guide: drawing-from-data" in given


def test_a_page_that_cannot_draw_is_not_offered_the_drawing_guide(
    seeded: None, instructions: list[str]
) -> None:
    given = _ran_on("week", instructions)

    assert "# Guide: moving-to-a-slot" in given
    assert "drawing-from-data" not in given


def test_the_guides_check_is_registered_and_passes() -> None:
    assert guide_sets.check_mount_guides in checks.registry.registry.get_checks()
    assert _registered_at_startup() == "check_mount_guides"
    assert board.check_guides() == []
    assert admin.check_guides() == []
    assert guide_sets.check_mount_guides(None) == []


@pytest.mark.parametrize("mount", [board, admin], ids=["board", "admin"])
def test_the_guides_check_reads_each_mount(monkeypatch: Any, mount: Any) -> None:
    stray = Guide(name="stray", description="Names a tool no run has.", body="x", tools=("fly",))
    monkeypatch.setattr(mount, "_guides", (*mount._guides, stray))

    assert [error.id for error in guide_sets.check_mount_guides(None)] == ["django_spec_agents.E004"]


def _admin_ran_on(route_id: str, tools: frozenset[str], seen: list[str]) -> str:
    from asgiref.sync import async_to_sync, sync_to_async

    async def post() -> None:
        client = AsyncClient()
        staff = await get_user_model().objects.acreate(username="staff", is_staff=True)
        await sync_to_async(client.force_login)(staff)
        payload = {
            "threadId": f"thread-{route_id}",
            "runId": "run-admin",
            "messages": [user_message("what is registered in the admin?")],
            "tools": [_tool(name) for name in sorted(tools)],
            "context": _place(route_id),
            "state": {},
            "forwardedProps": {},
        }
        body = json.dumps(payload)
        response = await client.post("/admin-agent/", data=body, content_type="application/json")
        assert response.status_code == 200, response.content[:400]
        async for _ in response.streaming_content:
            pass

    async_to_sync(post)()
    return seen[0]


ADMIN_CLIENT_TOOLS = frozenset(tool for guide in bundled_guides() for tool in guide.tools)


@pytest.mark.parametrize(
    ("route_id", "tools", "loaded"),
    [
        ("board.event.changelist", ADMIN_CLIENT_TOOLS, {"admin-changelist"}),
        ("board.event.change", ADMIN_CLIENT_TOOLS, {"admin-change-form"}),
        ("board.event.add", ADMIN_CLIENT_TOOLS, {"admin-change-form"}),
        ("board.event.delete", ADMIN_CLIENT_TOOLS, set()),
        ("board.event.changelist", ADMIN_CLIENT_TOOLS - {"get_changelist_state"}, set()),
    ],
)
def test_the_admin_guides_load_on_the_route_ids_the_sidebar_sends(
    db: None, instructions: list[str], route_id: str, tools: frozenset[str], loaded: set[str]
) -> None:
    given = _admin_ran_on(route_id, tools, instructions)

    assert set(re.findall(r"# Guide: (\S+)", given)) == loaded


@pytest.mark.parametrize(
    ("arm", "expected"),
    [("off", {"bundled_guides": False}), ("deferred", 0), ("auto", 2)],
)
def test_the_admin_mount_takes_the_bundled_guides_under_each_arm(
    monkeypatch: Any, arm: str, expected: Any
) -> None:
    monkeypatch.setenv("GALLERY_GUIDES", arm)
    given = guide_sets.admin()

    if isinstance(expected, dict):
        assert given == expected
    else:
        names = [guide.name for guide in given["guides"]]
        assert sorted(names) == ["admin-change-form", "admin-changelist"]
        assert sum(guide.auto_load for guide in given["guides"]) == expected


@pytest.mark.parametrize(("arm", "loaded"), [("off", 0), ("deferred", 0), ("auto", 5)])
def test_the_comparison_arms_change_only_what_loads(
    monkeypatch: Any, arm: str, loaded: int
) -> None:
    monkeypatch.setenv("GALLERY_GUIDES", arm)
    guides = guide_sets.load("board")

    assert len(guides) == (0 if arm == "off" else 8)
    assert sum(guide.auto_load for guide in guides) == loaded
