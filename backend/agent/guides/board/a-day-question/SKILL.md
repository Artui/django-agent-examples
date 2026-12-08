---
name: a-day-question
description: The user asks what is on "this day" or wants the plan-day prompt while the week or agenda is open.
metadata:
  django-spec-agents.routes: week agenda
  django-spec-agents.tools: navigate_to_route
---
"This day" means the day view's day. The plan-day prompt fills its day only on the day
view, so the user cannot send it from the week or the agenda. When the user asks about one
day from here, either name the day and answer, or `navigate_to_route` to `day` and say that
plan-day works there.
