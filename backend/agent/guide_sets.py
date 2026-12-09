from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

from django.core.checks import register

GUIDES = Path(__file__).resolve().parent / "guides"
# The browser tools the board apps declare, which the server cannot see.
BOARD_CLIENT_TOOLS = frozenset(
    {"read_page", "drag_and_drop", "scroll_to", "navigate_to_route", "list_routes", "ask_user"}
)


def load(mount: str) -> tuple[Any, ...]:
    """A mount's guides, as `GALLERY_GUIDES` (`auto`, `deferred` or `off`) asks; `auto` by default."""
    from django_spec_agents.guides import load_guides

    if _arm() == "off":
        return ()
    return _deferred_if_asked(load_guides(GUIDES / mount))


def admin() -> dict[str, Any]:
    """The admin mount's guide arguments: django-admin-agent's bundled guides, per the arm."""
    from django_admin_agent import bundled_guides

    if _arm() == "off":
        return {"bundled_guides": False}
    return {"guides": _deferred_if_asked(bundled_guides())}


def _arm() -> str:
    return os.environ.get("GALLERY_GUIDES", "auto").strip() or "auto"


def _deferred_if_asked(guides: tuple[Any, ...]) -> tuple[Any, ...]:
    if _arm() == "deferred":
        return tuple(dataclasses.replace(guide, auto_load=False) for guide in guides)
    return tuple(guides)


@register()
def check_mount_guides(app_configs: Any, **kwargs: Any) -> list[Any]:
    from agent.admin_server import agent as admin
    from agent.server import agent as board

    return [*board.check_guides(), *admin.check_guides()]
