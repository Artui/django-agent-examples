from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from typing import Any

from django.core.checks import register

GUIDES = Path(__file__).resolve().parent / "guides"
# The browser tools the board apps and the admin sidebar declare, which the server cannot see.
BOARD_CLIENT_TOOLS = frozenset(
    {"read_page", "drag_and_drop", "scroll_to", "navigate_to_route", "list_routes", "ask_user"}
)
ADMIN_CLIENT_TOOLS = frozenset(
    {"get_page_snapshot", "fill_field", "apply_filter", "submit_form", "run_admin_action"}
)


def load(mount: str) -> tuple[Any, ...]:
    """A mount's guides, as `GALLERY_GUIDES` (`auto`, `deferred` or `off`) asks; `auto` by default."""
    from django_spec_agents.guides import load_guides

    arm = os.environ.get("GALLERY_GUIDES", "auto").strip() or "auto"
    if arm == "off":
        return ()
    guides = load_guides(GUIDES / mount)
    if arm == "deferred":
        return tuple(dataclasses.replace(guide, auto_load=False) for guide in guides)
    return guides


@register()
def check_mount_guides(app_configs: Any, **kwargs: Any) -> list[Any]:
    from agent.admin_server import agent as admin
    from agent.server import agent as board

    return [*board.check_guides(), *admin.check_guides()]
