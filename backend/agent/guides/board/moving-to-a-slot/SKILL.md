---
name: moving-to-a-slot
description: Dragging an event onto a slot on the week or day view, and telling whether the move went through.
metadata:
  django-spec-agents.routes: week day
  django-spec-agents.tools: drag_and_drop read_page
  django-spec-agents.auto-load: true
---
Dropping an event on a `slot-…` saves at once, so the user is asked to confirm the drag
first. Pick a slot whose `taken` is false.

`drag_and_drop` reports only that the drag was dispatched, never whether the page accepted
it. A refused move (a slot already taken) shows as an error banner, which the page lists
under `alerts`. So after a drag, wait until `saving` is false and read the page: an alert
shown after this drag means the board refused the move, so say what it says and offer a
free slot.
