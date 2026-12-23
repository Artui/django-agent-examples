# django-agent-examples

One scheduling board, built four times (`react/`, `vue/`, `svelte/`, `angular/`) against one
Django backend (`backend/`), which also serves the Django admin as a fifth surface. It shows
that the family's published packages work together, so everything is installed from PyPI and
npm, never from a local checkout. Nothing here is published: no version, no CHANGELOG, no
release. A change is done when it merges.

`README.md` says what the gallery demonstrates and lists the behaviour that surprises a
reader ("Things that are not obvious"). `backend/README.md` covers the backend's mounts, and
each app's README covers its framework.

## Run it

- Once: `make init` installs everything and seeds `backend/db.sqlite3`.
- `make backend` serves port 8000. It has to be ASGI, because the agent endpoint streams;
  `runserver` cannot do it.
- `make react`, `make vue`, `make svelte` or `make angular` in a second terminal.
  <http://localhost:8000/demo-login/> signs in to the admin.
- No API key is needed: `agent/scripted.py` plays the model. `DEMO_MODEL` names a real one.

## Check a change

- Backend, from `backend/`: `uv run python -m pytest -q`, `uv run python manage.py check` and
  `uv run python manage.py makemigrations --check --dry-run`. The check also refuses an agent
  guide that names a tool no run can have.
- Apps: `make build` type-checks and builds all four.
- Hooks: `uvx pre-commit run --all-files`. They hold every style rule here, and their messages
  say what to do. There is no ruff, no ty and no coverage gate: the gate is that everything
  builds, boots and still answers.
- CI also runs the suite on the lowest declared versions, boots the backend, and builds the
  three Vite apps with `VITE_DEMO_TOKEN` set and empty.

## Adopt a new release

The gallery is where a release of the family is first seen together with the others.

1. **Python**: raise the floor in `backend/pyproject.toml`, then name every package that moves
   in one command: `uv lock --upgrade-package <a> --upgrade-package <b>`. Read the versions in
   `uv.lock`: uv may settle on an older release and report no conflict.
2. `uv sync`, then the backend checks above.
3. **The web component**: raise the lower bound in all four `package.json` files, keeping the
   form `>=X.Y.Z <1.0.0`, then `pnpm install` in each. Never `pnpm update`: it rewrites the
   range to a caret, which holds a `0.x` package at its minor.
4. The admin's copy of the component comes inside `django-admin-agent`, so only that package's
   floor moves it.
5. `make build`.

Rules for the manifests:

- Every distribution the backend imports is declared, even one that would arrive anyway.
  `tests/test_dependencies_are_declared.py` fails otherwise.
- A version number appears in the pin and nowhere else. The comment above a pin says what the
  floor buys.
- `minimumReleaseAge: 0` in each `pnpm-workspace.yaml` is deliberate: a release is adopted here
  on the day it ships.
- Dependabot ignores the next TypeScript major in Vue, Svelte and Angular.
  `upstream-drift.yml` tries it every week and says when an ignore can go.

## Where code goes

- `board/specs.py` declares each board operation once. The agent takes every operation in its
  registry, so a new one needs its line in `descriptions` there. HTTP does not: a new one also
  needs its route in `board/views.py`.
- `agent/mcp_server.py` declares its own specs over the same selectors and services, to show
  the MCP route. A rule that lives in a DRF serializer has to be repeated there.
- The four apps register the same page map, route map and page state. A change to one of these
  goes into all four. Drawn surfaces, saved widgets and the week note are React only.

## Traps

- **A tool function's docstring is data**: the model reads it as the tool's description. Do not
  shorten one to tidy it. For a board spec the model reads `descriptions` in `board/specs.py`
  instead, but `/agent/tools/` serves the callable's docstring to the browser.
- **The order of the branches in `agent/scripted.py` matters.** Several match the same words, and
  the first one wins.
- **`slot_is_free` compares start hours only.** An event's duration blocks no other slot, and the
  planner's `free_hours` follows the same rule.
- **Each mount scopes its conversation store.** They share one database and one demo user, so an
  unscoped store lists another agent's threads.
- **`VITE_DEMO_TOKEN` is read as `import.meta.env.VITE_DEMO_TOKEN`, in full.** Vite does not
  replace a read through an alias, and the token is then dropped in silence.
- **`demo-token-not-a-secret` is allowed by its value in `.gitleaks.toml`.** Another token in
  a curl `Authorization` header (`-H` or `--header`, also on a continuation line a few lines
  down) fails the secret scan. The scan reads only added lines, so that rule sees a header on a
  continuation line only when the same commit also adds its `curl` line and every line between.
- **`upstream-drift.yml` never runs on a pull request.** `tests/test_upstream_drift_workflow.py`
  is what checks a change to it.
