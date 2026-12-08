---
name: admin-pages
description: Acting on a Django admin changelist, add or change page.
metadata:
  django-spec-agents.routes: "*.*.changelist *.*.add *.*.change"
  django-spec-agents.tools: get_page_snapshot
  django-spec-agents.auto-load: true
---
Read the page (`get_page_snapshot`, or the form and changelist state tools) before acting
on it. Prefer the typed admin tools (`fill_field`, `apply_filter`, `submit_form`,
`run_admin_action`) over the generic DOM ones. A save or a filter reloads the page: the run
continues on the page it lands on, so read that page before the next step.
