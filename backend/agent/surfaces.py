from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_COUNTED = re.compile(r"(\d{4}-\d{2}-\d{2}): (\d+)")
_BACKLOG = re.compile(r"Backlog: (\d+)")


@dataclass(frozen=True)
class Drawing:
    """A surface the scripted model can draw: the read that feeds it and how it is drawn."""

    tool: str
    arguments: dict[str, Any]
    surface: Callable[[Any], dict[str, Any]]


def drawing_for(prompt: str) -> Drawing | None:
    """The drawing a prompt that opens with "draw" names, or `None` when it names none."""
    text = prompt.strip().lower()
    if re.match(r"draw\b", text) is None:
        return None
    return next((drawing for cue, drawing in _DRAWINGS if re.search(cue, text)), None)


def rows_of(content: Any) -> list[dict[str, Any]]:
    """The rows of a read, whether the tool answers a list or a page of `items`."""
    rows = content.get("items") if isinstance(content, dict) else content
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def room_hours(content: Any) -> dict[str, Any]:
    hours: Counter[str] = Counter()
    for event in rows_of(content):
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
    rooms = content.get("rooms") if isinstance(content, dict) else None
    kept = ("name", "floor", "seats")
    return _bars(
        "room-seats",
        title="Seats per room, as Facilities lists them",
        rows=[{key: room.get(key) for key in kept} for room in rooms or []],
        amount="seats",
        label=_format("${name}, floor ${floor}"),
        text=_counted("seats", "seat"),
        caption=_tally("room"),
    )


def longest_bookings(content: Any) -> dict[str, Any]:
    return _bars(
        "longest-bookings",
        title="Longest bookings",
        rows=rows_of(content),
        amount="duration_hours",
        label={"@path": "title"},
        text=_counted("duration_hours", "hour"),
        caption=_tally("booking"),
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
    **more: Any,
) -> dict[str, Any]:
    """`render_a2ui` arguments whose every value is a binding, so new `data` alone redraws them."""
    return {
        "surfaceId": surface_id,
        "components": [
            {"id": "root", "component": "Card", "child": "body"},
            {"id": "body", "component": "Column", "children": ["title", "bars", "caption"]},
            {"id": "title", "component": "Text", "text": f"**{title}**"},
            {
                "id": "bars",
                "component": "Column",
                "children": {"componentId": "bar", "path": "/rows"},
            },
            {
                "id": "bar",
                "component": "LoadBar",
                "label": label,
                "value": {"@path": amount},
                "max": {"@path": "/most"},
                "text": text,
            },
            {"id": "caption", "component": "Text", "variant": "caption", "text": caption},
        ],
        "data": {
            "rows": rows,
            "most": max((row[amount] for row in rows), default=0),
            "count": len(rows),
            **more,
        },
    }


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
                "fields": ["title", "duration_hours"],
                "limit": 5,
            },
            longest_bookings,
        ),
    ),
    (r"\bhours\b|\brooms?\b", Drawing("list_events", {}, room_hours)),
    (r"\bweek\b|\bdays?\b", Drawing("week_overview", {}, week_days)),
)
