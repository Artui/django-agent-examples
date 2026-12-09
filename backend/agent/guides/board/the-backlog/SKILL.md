---
name: the-backlog
description: Reordering the backlog or taking an event off the week by dragging. Read before dragging to or within the backlog.
metadata:
  django-spec-agents.routes: week day agenda
  django-spec-agents.tools: drag_and_drop
  django-spec-agents.auto-load: true
---
The backlog (`backlog`) is a drop target twice over:

- Dropping a backlog card on another backlog card (`event-…`) reorders: the dragged card
  moves to just before that card. A reorder never asks the user first, whether by this
  drag or by `reorder_event`. Only backlog cards reorder; a scheduled event dropped on a
  backlog card is refused with a banner.
- Dropping a scheduled event on the backlog itself (`backlog`) takes it off the week and
  puts it at the end of the backlog.

Backlog cards can be dragged on every view, so reordering needs no change of view. A
scheduled event can be dragged only where it sits in a slot: the agenda's rows cannot be
dragged at all, so from the agenda `navigate_to_route` to `week` first, read the page,
then drag the event onto `backlog`.
