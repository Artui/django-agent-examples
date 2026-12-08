---
name: booking-backlog-or-slot
description: Booking a new event, either as a backlog card or in a time slot.
metadata:
  django-spec-agents.tools: create_event
---
`create_event` without a day and hour adds a card to the backlog: it takes nothing from
anyone, so a reviewer may approve it for the user. With a day and hour it takes a slot on
the week, and the user is always asked. When the user names no time, book a backlog card.
