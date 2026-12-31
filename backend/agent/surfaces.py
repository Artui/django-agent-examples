from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

_COUNTED = re.compile(r"(\d{4}-\d{2}-\d{2}): (\d+)")
_BACKLOG = re.compile(r"Backlog: (\d+)")


@dataclass(frozen=True)
class Drawing:
    """A surface the scripted model can draw: the read that feeds it and how it is drawn."""

    tool: str
    arguments: dict[str, Any]
    surface: Callable[[Any], dict[str, Any]]

    def under(self, heading: str) -> Drawing:
        """The same drawing with another heading: the data and every path to it stay."""
        return replace(self, surface=lambda content: _headed(self.surface(content), heading))


def drawing_for(prompt: str) -> Drawing | None:
    """The drawing a prompt opening with "draw" names; the board itself is the MCP view's."""
    text = prompt.strip().lower()
    if re.match(r"draw\b(?! the board\b)", text) is None:
        return None
    return next((drawing for cue, drawing in _DRAWINGS if re.search(cue, text)), None)


def drawing_of(operations: list[dict[str, Any]]) -> Drawing | None:
    """The drawing a saved widget's operations came from, by the id of the surface they create."""
    created = (one["createSurface"]["surfaceId"] for one in operations if "createSurface" in one)
    surface = _DRAWN_AS.get(next(created, ""))
    return next((drawing for _, drawing in _DRAWINGS if drawing.surface is surface), None)


def _headed(surface: dict[str, Any], heading: str) -> dict[str, Any]:
    """Each surface has one heading: a chart's own title, or the text with the id `title`."""
    components = [
        one | {"title": heading}
        if one["component"] == "Chart"
        else one | {"text": f"**{heading}**"}
        if one["id"] == "title"
        else one
        for one in surface["components"]
    ]
    return surface | {"components": components}


def room_hours(content: Any) -> dict[str, Any]:
    hours: Counter[str] = Counter()
    for event in content["items"]:
        if event.get("day") is not None:
            hours[event.get("room") or "No room"] += event["duration_hours"]
    rows = [{"room": room, "hours": booked} for room, booked in hours.most_common()]
    return _bars(
        "room-hours",
        title="Hours booked per room",
        rows=rows,
        amount="hours",
        label={"@path": "room"},
        text=_counted("hours", "hour"),
        caption=_tally("room"),
    )


def room_chart(content: Any) -> dict[str, Any]:
    """The rows of `room_hours` as the component's own Chart, which takes only plain numbers."""
    surface = room_hours(content)
    return {
        "surfaceId": "room-chart",
        "components": [
            {"id": "root", "component": "Card", "child": "chart"},
            {
                "id": "chart",
                "component": "Chart",
                "kind": "bar",
                "title": "Hours booked per room",
                "rows": {"@path": "/rows"},
                "category": "room",
                "series": [{"label": "Hours", "field": "hours"}],
            },
        ],
        "data": {"rows": surface["data"]["rows"]},
    }


def week_days(content: Any) -> dict[str, Any]:
    """The overview is a sentence, so its counts are read out of it into rows."""
    said = str(content)
    backlog = _BACKLOG.search(said)
    return _bars(
        "week-days",
        title="Events per day",
        rows=[{"day": day, "events": int(count)} for day, count in _COUNTED.findall(said)],
        amount="events",
        label=_function("formatDate", value={"@path": "day"}, format="EEEE d MMM"),
        text=_counted("events", "event"),
        caption=_format("${/backlog} more in the backlog"),
        backlog=int(backlog.group(1)) if backlog else 0,
    )


def room_seats(content: Any) -> dict[str, Any]:
    """Another server's answer, so a room it half describes is drawn empty, not raised on."""
    rooms = [room for room in content.get("rooms") or [] if isinstance(room, dict)]
    return _bars(
        "room-seats",
        title="Seats per room, as Facilities lists them",
        rows=[
            {"name": room.get("name"), "floor": room.get("floor"), "seats": _amount(room, "seats")}
            for room in rooms
        ],
        amount="seats",
        label=_format("${name}, floor ${floor}"),
        text=_counted("seats", "seat"),
        caption=_tally("room"),
    )


def on_screen(content: Any) -> dict[str, Any]:
    """The page's own answer from `read_board`: the two counts it shows, under its room filter."""
    counts = {key: _amount(content, key) for key in ("scheduled", "backlog")}
    bars = [
        {
            "id": key,
            "component": "LoadBar",
            "label": label,
            "value": {"@path": f"/{key}"},
            "max": {"@path": "/most"},
            "text": _counted(f"/{key}", "event"),
        }
        for key, label in (("scheduled", "On the week"), ("backlog", "In the backlog"))
    ]
    return {
        "surfaceId": "on-screen",
        "components": [
            {"id": "root", "component": "Card", "child": "body"},
            {"id": "body", "component": "Column", "children": ["title", *counts, "caption"]},
            {"id": "title", "component": "Text", "text": "**What is on your screen**"},
            *bars,
            {
                "id": "caption",
                "component": "Text",
                "variant": "caption",
                "text": _format("Room filter: ${/filter}"),
            },
        ],
        "data": {**counts, "most": max(counts.values()), "filter": content.get("filter")},
    }


def longest_bookings(content: Any) -> dict[str, Any]:
    """Each booking with a button, whose event names the row's own id."""
    unplace = {"name": "send_to_backlog", "context": {"event_id": {"@path": "id"}}}
    return _bars(
        "longest-bookings",
        title="Longest bookings",
        rows=content,
        amount="duration_hours",
        label={"@path": "title"},
        text=_counted("duration_hours", "hour"),
        caption=_tally("booking"),
        repeated="booking",
        around=[
            {
                "id": "booking",
                "component": "Row",
                "align": "center",
                "children": ["amount", "to-backlog"],
            },
            {"id": "amount", "component": "Column", "weight": 1, "children": ["bar"]},
            {
                "id": "to-backlog",
                "component": "Button",
                "child": "to-backlog-label",
                "action": {"event": unplace},
            },
            {"id": "to-backlog-label", "component": "Text", "text": "To backlog"},
        ],
    )


def _bars(
    surface_id: str,
    *,
    title: str,
    rows: list[dict[str, Any]],
    amount: str,
    label: Any,
    text: Any,
    caption: Any,
    repeated: str = "bar",
    around: Sequence[dict[str, Any]] = (),
    **more: Any,
) -> dict[str, Any]:
    """Every value is bound, so new `data` redraws it; `repeated` is each row's outer component."""
    return {
        "surfaceId": surface_id,
        "components": [
            {"id": "root", "component": "Card", "child": "body"},
            {"id": "body", "component": "Column", "children": ["title", "bars", "caption"]},
            {"id": "title", "component": "Text", "text": f"**{title}**"},
            {
                "id": "bars",
                "component": "Column",
                "children": {"componentId": repeated, "path": "/rows"},
            },
            {
                "id": "bar",
                "component": "LoadBar",
                "label": label,
                "value": {"@path": amount},
                "max": {"@path": "/most"},
                "text": text,
            },
            *around,
            {"id": "caption", "component": "Text", "variant": "caption", "text": caption},
        ],
        "data": {
            "rows": rows,
            "most": max((row[amount] for row in rows), default=0),
            "count": len(rows),
            **more,
        },
    }


def _amount(row: dict[str, Any], key: str) -> int | float:
    value = row.get(key)
    return value if isinstance(value, int | float) else 0


def _function(name: str, **args: Any) -> dict[str, Any]:
    return {"@call": name, "args": args}


def _format(template: str) -> dict[str, Any]:
    return _function("formatString", value=template)


def _counted(field: str, noun: str) -> dict[str, Any]:
    one, other = _format(f"${{{field}}} {noun}"), _format(f"${{{field}}} {noun}s")
    return _function("pluralize", value={"@path": field}, one=one, other=other)


def _tally(noun: str) -> dict[str, Any]:
    one, other = _format(f"${{/count}} {noun}"), _format(f"${{/count}} {noun}s")
    return _function(
        "pluralize", value={"@path": "/count"}, zero="Nothing to show", one=one, other=other
    )


_DRAWINGS: tuple[tuple[str, Drawing], ...] = (
    (r"\bon (?:my|the) screen\b", Drawing("read_board", {}, on_screen)),
    (r"\bfacilities\b", Drawing("show_rooms", {}, room_seats)),
    (
        r"\blongest\b",
        Drawing(
            "query_model",
            {
                "app_label": "board",
                "model": "event",
                "filter": {"day__isnull": False},
                "order_by": ["-duration_hours", "title"],
                "fields": ["id", "title", "duration_hours"],
                "limit": 5,
            },
            longest_bookings,
        ),
    ),
    (
        r"^(?=.*\bchart\b)(?=.*\b(?:hours|rooms?)\b)",
        Drawing("list_events", {"limit": 1000}, room_chart),
    ),
    (r"\bhours\b|\brooms?\b", Drawing("list_events", {"limit": 1000}, room_hours)),
    (r"\bweek\b|\bdays?\b", Drawing("week_overview", {}, week_days)),
)

_DRAWN_AS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "room-hours": room_hours,
    "room-chart": room_chart,
    "week-days": week_days,
    "room-seats": room_seats,
    "on-screen": on_screen,
    "longest-bookings": longest_bookings,
}
