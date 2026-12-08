---
name: agenda-has-no-drop-targets
description: Moving or scheduling an event from the agenda view. Read before any drag while the agenda is open.
metadata:
  django-spec-agents.routes: agenda
  django-spec-agents.tools: navigate_to_route drag_and_drop
  django-spec-agents.auto-load: true
---
The agenda view is a list. It has no slots to drop onto: its page map lists no `slots`, and
a `drag_and_drop` to a `slot-…` id fails because no such element is on the page. Its rows
cannot be dragged either: a drag that starts on one reports success and does nothing.

To put an event in a slot, first `navigate_to_route` to `week` (or `day` for today), read
the page, then drag the event onto the slot id that page reports.
