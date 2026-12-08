---
name: driving-the-board
description: How to act on the scheduling board page. Read before reading, scrolling or dragging anything on it.
metadata:
  django-spec-agents.routes: week day agenda
  django-spec-agents.tools: read_page
  django-spec-agents.auto-load: true
---
Read the page with `read_page` before acting on it, and address events, slots and days by
the ids the page reports (`event-…`, `slot-…`). Drive the page yourself (`scroll_to`,
`drag_and_drop`, `navigate_to_route`) rather than telling the user what to click.

A page action returns as soon as it is dispatched. When the page map says `saving: true`,
the page is still saving: read it again before you conclude anything. After you navigate,
read the page again before the next action; an action on a page you have not read since it
changed is refused.
