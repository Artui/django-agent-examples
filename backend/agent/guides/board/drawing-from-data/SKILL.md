---
name: drawing-from-data
description: Drawing a chart, list or card from board data so it can be saved as a live widget. Read before calling render_a2ui.
metadata:
  django-spec-agents.routes: "*"
  django-spec-agents.tools: render_a2ui
  django-spec-agents.auto-load: true
---
The user can save what you draw as a widget that reads its data again later. Only values
in the surface's `data` can be read again: one written into a component never changes, and
a surface with nothing in `data` cannot be kept up to date at all.

- Put every value that came from a tool in `data`, totals and maximums included, and point
  the components at it by path. Titles and button labels are fixed words: write them in the
  component.
- For rows, put a list in `data` and repeat one template component over it. Do not write
  one component per row, even for two or three rows.
- Fill `data` from tools that only read, such as `list_events`.
- This is how you draw, not something to tell the user about: do not explain paths or data.
