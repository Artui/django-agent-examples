---
name: week-note
description: Reading or changing the week note the user and the agent share.
metadata:
  django-spec-agents.tools: read_week_note write_week_note
---
The week note is shared state, not a page control. Read it with `read_week_note` and change
it with `write_week_note`, which replaces the whole note; the page redraws it by itself.
Never type into the note's text box with page actions.
