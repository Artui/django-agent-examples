---
name: the-backlog
description: Reordering the backlog or taking an event off the week by dragging. Read before dragging to or within the backlog.
metadata:
  django-spec-agents.routes: week day agenda
  django-spec-agents.tools: drag_and_drop
  django-spec-agents.auto-load: true
---
The backlog (`backlog`) is a drop target twice over:

- Dropping a card on another backlog card (`event-…`) reorders: the dragged card moves to
  just before that card. This does not ask the user first.
- Dropping a card on the backlog itself (`backlog`) takes it off the week and puts it at
  the end of the backlog.

The backlog is on every view, so neither needs a change of view.
