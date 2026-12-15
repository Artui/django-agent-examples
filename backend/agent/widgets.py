from __future__ import annotations

from django_ag_ui.widgets import WidgetMount
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding

from board.models import Widget, WidgetPin

# Browser tools a refresh may ask the page to run: each reads what is on screen, changing nothing.
CLIENT_TOOLS = ["read_board"]


def widget_mount(board_tools: str) -> WidgetMount:
    """The board's saved widgets; `board_tools` is the id of the toolset holding `move_event`."""
    to_backlog = ActionBinding(
        tool="move_event", toolset=board_tools, context={"event_id": "/event_id"}
    )
    return WidgetMount(
        model=Widget,
        pins=WidgetPin,
        client_tools=CLIENT_TOOLS,
        actions={"send_to_backlog": to_backlog},
    )
