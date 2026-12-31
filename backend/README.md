# The gallery's shared backend

One Django project serving every app in the gallery: a board API, an AG-UI agent
endpoint, and a scripted model so none of it needs an account anywhere.

```bash
uv sync
uv run python manage.py migrate
uv run python manage.py seed_board
uv run uvicorn demo.asgi:application --port 8000
```

ASGI is not optional — the agent endpoint streams.

## What is where

| File | What it holds |
| --- | --- |
| `board/models.py` | The event, in a grid cell or in the backlog, and `EventChange`, who really changed one; the routine, the named agent and its work items. |
| `board/services.py` | The write side: plain callables, the state rule that guards both writes, and the record each one leaves. |
| `board/selectors.py` | The read side. |
| `board/serializers.py` | Input dataclasses and the output serializer. |
| `board/specs.py` | The board's operations, declared once, in a `SpecRegistry`. |
| `board/acting.py` | Whose board a call is about, and who made it, when an agent acts for somebody. |
| `board/named_agent_policy.py` | Who may address, hand work to, edit and answer for a [named agent](#named-agents). |
| `board/views.py` | HTTP routes over those same specs. |
| `board/portable_specs.py` | A list and an add operation written on the kernel alone, for transports without DRF. |
| `board/pages.py` | Those two as HTML pages. |
| `support/access.py` | Who may view as whom: the impersonation policy. |
| `support/principal.py` | Whom a signed-in user runs as, and the hook the pages and the API share. |
| `support/views.py` | The support page, start and stop, and the read the apps' banner asks. |
| `agent/server.py` | The `AGUIServer` every single-page app points at. |
| `agent/admin_server.py` | The `AdminAgentServer` the admin sidebar points at. |
| `agent/mcp_server.py` | Two board operations served by an MCP server, and an agent that reaches them. |
| `agent/answers_server.py` | One-click answers about an event: one per reader, and one shared by a team. |
| `board/admin.py` | An ordinary `ModelAdmin`; the agent drives admin's own DOM. |
| `demo/demo_login.py` | A demo-only one-click sign-in, so no password is typed anywhere. |
| `agent/delegation.py` | The planner sub-agent, and the capability both agent mounts delegate to it with. |
| `agent/tools.py` | Server-side tools that are not board operations. |
| `agent/staff_reads.py` | django-admin-agent's `query_model` on the board mount, for staff. |
| `agent/surfaces.py` | The A2UI surfaces the offline model draws, and the read each is fed by. |
| `agent/board_catalog.py` | The React app's A2UI catalog, for the runs no page starts. |
| `agent/widgets.py` | Which of those may be kept as [saved widgets](#saved-widgets), and what their button calls. |
| `agent/scripted_compiler.py` | The offline model that writes a live widget's recipe. |
| `agent/scripted.py` | The offline model. |
| `agent/transcribe.py` | The offline speech-to-text, on the same terms. |
| `agent/auth.py` | Who is acting, on the agent endpoint. |
| `agent/impersonation.py` | The same switch for a run, and the refusal of an approval from before it changed. |
| `agent/people.py` | What `@` finds: the people in the organisation whose board is shown, and its agents. |
| `agent/conversations.py` | What `#` finds: the caller's own threads, and the tool that reads one. |
| `agent/board_events.py` | The board a function tool reads, asked for through the spec so the policy is asked too. |

## Endpoints

| Route | What it is |
| --- | --- |
| `GET /api/events/` | The acting user's board; `?fields=title,day` narrows each row. |
| `POST /api/events/move/` | Schedule or unschedule an event. |
| `POST /api/events/reorder/` | Reorder the backlog. |
| `POST /api/events/` | Create an event. |
| `GET /api/impersonation/` | `null`, or `{"actor", "subject"}`: whom the token's user is viewing as. |
| `GET /board/`, `GET`, `POST /board/add/` | The board and its add form as HTML pages, for the signed-in session. |
| `GET /support/` | Staff only: the customers, the switch and the recent changes. |
| `POST /support/start/<id>/`, `POST /support/stop/` | Turn the switch on and off; session and CSRF. |
| `POST /agent/` | The AG-UI run endpoint. |
| `GET /agent/tools/` | Tool label catalog, for the chat element's cards. |
| `GET /agent/skills/` | Skill catalog, for the prompt chips. |
| `GET /agent/threads/` | Thread index, for the history drawer. |
| `GET /agent/mentions/` | The characters that open a menu; with `?trigger=<name>&q=<text>`, what one finds. `&thread=<id>` leaves the open conversation out of `#`. |
| `POST /agent/attachments/` | Upload a file; answers with a ref, never the bytes. |
| `GET /agent/attachments/<id>/` | Download one, owner-checked. |
| `GET /agent/runs/` | Which runs have a snapshot, for the ⭯ checkpoint panel. |
| `POST /agent/resume/<id>/` | A new run seeded from that run's snapshot. |
| `POST /agent/fork/<id>/` | The same, for a run the chat puts in a conversation of its own. |
| `GET`, `POST /agent/widgets/` | The caller's saved widgets (`?pinned=1`, `?scope=shared`); save a drawn surface. |
| `GET`, `PATCH`, `DELETE /agent/widgets/<id>/` | One widget as this viewer may see it; share it or take it back; delete it. |
| `POST /agent/widgets/<id>/refresh/` | Read a live widget's data again, as this viewer. |
| `POST /agent/widgets/<id>/actions/` | A press on its button: asks first, then runs the tool. |
| `PUT`, `DELETE /agent/widgets/<id>/pin/` | This viewer's own pin. |
| `POST /agent/transcribe/` | A clip in, a transcript out; scripted, so no provider. |
| `/admin/` | The board through `django.contrib.admin`, with the agent in its chrome. |
| `POST /admin-agent/` | The admin's own AG-UI endpoint: session principal, CSRF on. |
| `GET /admin-agent/mentions/` | What `@` finds in the sidebar: the records of `MENTION_MODELS` that the signed-in user may view. |
| `POST /mcp-agent/` | An AG-UI endpoint whose tools come from an MCP server, not the specs. |
| `GET /mcp-agent/tools/` | Its label catalog, read off the server's registrations. |
| `GET`, `POST /answers/answers/explain-event/` | The reader's own answer about one of their events; read tools only. |
| `GET`, `POST /answers/team/answers/event-brief/` | One shared brief per event and version, for the owner's organisation; its own mount, no tools. |
| `GET /demo-login/` | Demo only, DEBUG only: signs the seeded user in. |

## One declaration, two transports

`board/specs.py` builds a `SpecRegistry` that declares each board operation
once. The viewset takes its specs from it, and `agent/server.py` wraps the whole
registry in a `SpecToolset` for `AGUIServer(service_specs=...)`, so the same
objects back both surfaces. A fifth operation added there becomes an agent tool
with no other wiring, though it needs its line in `descriptions`. HTTP does not
pick it up: it also needs its route in `board/views.py`, a `@service_action`
method for a write or a `@selector_action` method for a read.

Two consequences worth knowing:

- **Every spec sets `permissions`.** The board's are DRF permission classes in a
  `DRFPermissionCheck`. Off HTTP there is no viewset and no
  `DEFAULT_PERMISSION_CLASSES` to inherit, so an unset one would be callable by
  whatever the model decided to call. The `SpecRegistry` refuses to register a
  spec that leaves it unset, so `board/specs.py` fails at import, which is the
  behaviour you want to meet at deploy time.
- **A tool's description is declared, not read from a docstring.** The board
  mount's spec toolset takes one per operation (`descriptions` in
  `board/specs.py`) and warns at startup about an operation without one, because
  a model picks tools almost entirely by description.

A read-shaping argument is declared there too. `list_events` declares a `fields`
parameter in its spec's `shapes`, because over HTTP the query string supplies
`?fields=` and under the agent nothing does: the transport advertises it on the
tool, and the presenter hands the call's shapes to the serializer as the query
string of the request it renders under, so `SelectableEventSerializer` reads it
from `request.query_params` on either transport. A name no event has is
refused by the serializer in its own words -- a `400` over HTTP, and under the
agent a retry that also says the selection applies to each item in `items`, never
to the page around them. *just the titles on the board* shows that retry: the
scripted model aims its first selection at the page, on purpose, and corrects it.

## A model, or not

`agent/model.py` decides. With `DEMO_MODEL` unset you get `agent/scripted.py`: a
`FunctionModel` that routes a handful of phrasings to the tool sequence they
imply. It is not pretending to be an LLM — it exists so the gallery runs offline,
in CI, and on a machine with no API key.

```bash
DEMO_MODEL=anthropic:claude-sonnet-5-6 ANTHROPIC_API_KEY=... uv run uvicorn demo.asgi:application
```

With a real model, the provider's extra has to be installed
(`uv add "pydantic-ai-slim[anthropic]"`). Nothing else changes: the tools,
instructions, permissions and stores are the same.

Two things in the scripted model are not scaffolding, and the board's guides
(`agent/guides/board/`) tell a real model both. It **reads the page before acting**, so it
addresses ids the page reported rather than ones it invented. And after driving
the page it **reads the page again before reporting**, because a page action
returns as soon as the DOM event is dispatched — a refused move otherwise gets
announced as a success.

## Authentication, and what it is standing in for

The frontends send `Authorization: Token <key>`, seeded by `seed_board` as a
deliberately fake token. DRF authenticates its own routes. The AG-UI views are
plain Django views, so DRF's authentication classes do not reach them: the
endpoint takes a `get_user` hook instead (`agent/auth.py`), which resolves the
same header. One credential, two layers, and no cookie on either.

`/board/` and `/support/` are pages, so they use the session and Django's CSRF check.

Because no cookie is involved on the agent endpoint, CSRF does not apply and the endpoint's default
exemption is correct here. **A deployment that authenticates with session cookies
must pass `csrf_exempt=False`** and send the token from the client, or any
third-party page can drive the agent as the logged-in user.

The demo user owns every row it can see: `list_events` filters on `owner=user`
and `owned_event` resolves an id against its owner rather than against the id
alone. That is the only thing standing between two users' boards, on every
transport.

**`user` is not always who signed in.** `support/principal.py` turns the signed-in user into
the kernel's `Impersonating(actor, subject)` while they [view as a
customer](../README.md#impersonation). Three places ask it: `ImpersonationMixin` on the
viewset and on the pages, and `deps_factory=` on the agent mount. The kernel then asks
`SERVICE_SPECS_IMPERSONATION_POLICY` on every call, runs the operation with the subject as
`user`, and hands a service that names `impersonator` the member of staff.

- **The agent resolves it in `get_user`.** `AGUIServer` calls a `deps_factory` on the event
  loop, where a query raises, and `get_user` off it.
- **A function tool has to ask for itself.** The policy guards specs, so `week_overview` and
  `free_hours` read the board by dispatching `list_events` rather than from `ctx.deps.user`.
- **`reorder_event` opts out** with `allow_impersonation=False`: a `403` over the API and a
  failed result through the agent.

## Two mounts, two auth models

`agent/server.py` and `agent/admin_server.py` are the same class underneath and
differ where the deployment differs. The single-page apps send a token in a header:
no cookie, so CSRF does not apply and the endpoint's default exemption is right.
The admin authenticates with a session cookie, so `csrf_exempt=False` is mandatory
there — without it any third-party page could drive the admin as the signed-in
staff user. Neither mount knows about the other, which is what makes running both
in one project a useful thing to look at.

Static files are the admin's other requirement, and the reason `demo/urls.py` adds
`staticfiles_urlpatterns()`: the agent endpoint streams, so this runs under an ASGI
server, and a bare ASGI server serves no static files. The component's bundle is a
static file, so without that the sidebar is simply absent.

## The other route: an MCP server

`agent/mcp_server.py` reaches the board a second way. It builds a django-spec-mcp
`MCPServer`, registers two operations on it, and hands it to
`AGUIServer(mcp_server=...)` with no `service_specs=`. The bridge then calls the
server's own `tools/list` and `tools/call` in process, as the user the endpoint
resolved, so the schemas, argument checks and permission answers are the ones an
MCP client would get, with no network hop. The server is not mounted over HTTP:
authorizing an outside MCP client is the deployment's job.

An MCP server registers a kernel spec, so the two operations are declared there
the kernel's way over the same `board/selectors.py` and `board/services.py`
functions, not taken from `board/specs.py`, whose specs put DRF in their seats.
The functions, and what they import, are shared; the specs, validator,
presenters and permission checks here are the kernel's own, so the server is
handed nothing DRF-shaped. A blank title is the one
input rule the dataclass does not state, so `title_is_set` adds it there, and
a blank title is refused on every route.

The two routes stream a call the same way, by design. They differ in three
places, and `tests/test_mcp_bridge.py` holds each over the wire:

- **The labels.** The catalog at `/mcp-agent/tools/` carries the `title` and
  `description` the server registered. For a board operation, `/agent/tools/`
  carries a prettified name and, as its description, the docstring of the spec's
  selector or service. The model on the board mount reads `descriptions` in
  `board/specs.py` instead.
- **The gate.** The mount names no tool in `require_approval`. The bridge marks
  `create_event` destructive from the annotations the server lists, and the tool
  guard defers it on that alone.
- **The refusals.** A taken slot is a failed call the model reads, as on the
  board mount. A user without `board.add_event` is answered `-32006`, which the
  bridge raises as Django's `PermissionDenied`: the run ends on `RUN_ERROR`, the
  model is never asked to answer it, and the reason goes to the audit log.
  The server lists a user only the tools their permissions allow
  (`filter_listings_by_permissions`), and `create_event` is registered
  `always_listed=True` so that second refusal is reachable at all; without it
  `tools/list` hides the write from that user.

No frontend selects this mount; a client sees it by setting the chat element's
`endpoint` to `/mcp-agent/` and its `data-tools-url` to `/mcp-agent/tools/`.

## Delegating to a sub-agent

The board mount and the admin mount can each hand one question to a second agent,
the **planner**, which finds the free hours on a day of the board. Ask either one
*ask the planner when Friday is free*.

The planner runs in a run of its own: its own model, its one `free_hours` tool,
and none of the conversation that asked. pydantic-ai-harness's `SubAgents` gives
the parent the `delegate_task` tool that starts it; django-ag-ui's
`SubAgentObserver`, wrapped around that capability, is what tells the browser.
Without the wrapper the hand-off still works and the chat shows a
`delegate_task` card that waits silently until the answer arrives. With it the
stream carries, inside that one tool call:

| Event | What it says |
| --- | --- |
| `TOOL_CALL_*` with a `subagentRunId` | The planner's own tool call and its result. |
| `SUBAGENT_STARTED` | The planner is working, on the card whose `toolCallId` is its `parentToolCallId`. |
| `CUSTOM` `ag_ui.subagent` | One per tool call the planner makes, and one per result. On the board mount, also one when the planner can be stopped and one when a person stops it. |
| `SUBAGENT_FINISHED` | The planner is done; its answer is the call's `TOOL_CALL_RESULT`. |
| `SUBAGENT_ERROR` | The planner failed, or a person stopped it (`code` is `cancelled`). |

The web component draws them onto the card it already drew, with no setting
on the page. Under its default step-group display that card is one click down,
in the row the run's tool calls fold into. The admin sidebar draws the opened
call as a compact row: the planner's steps stay on it, and its arguments and
result are one click further. All four apps and the admin sidebar have been
driven to it in a browser.
`tests/test_delegation.py` reads them off both mounts' streams.

While the planner runs, its row on the board mount has a Stop button. The
scripted planner waits six seconds before it answers, so there is time to click
it. Stopping ends the planner and not the board agent's run: the agent is told
that a person stopped the planner, says so, and does not ask it again unasked.
The admin mount has no Stop, because django-ag-ui stops a delegation only on a
mount with a `run_store`.

## Routines

A routine is a stored prompt the board agent runs on a schedule, as the member who
wrote it. `seed_board` seeds one: every Monday at 08:00 (Europe/London) it books the
week's review. Its grant pre-approves `create_event`, which the board mount gates, so
each firing books unasked and the tool result is recorded as answered by the
routine. A firing that reaches a gated tool its routine was not granted parks its
thread instead, and the thread shows under "Needs you" in the agents home.

- `board/models.py` has `Routine`, scoped to the organisation. `board/routine_policy.py`
  decides who sees, writes and fires one: a member sees and writes their own, and a
  firing runs only while whoever it runs as is still in that organisation. An agent's own
  duty has no requester; its sponsor sees and writes it.
- `board/spec_tasks.py` binds the firing spec to django-spec-tasks on Django Tasks'
  database backend (`TASKS` in `demo/settings.py`), so a firing is a row in the same
  SQLite file and no broker is involved. The queue's `outcome` method reads that row, which is
  how the routines list says *Failed*, *Cancelled*, *Timed out* or *Waiting for an answer*
  where it would otherwise say *Finished*.
- The board mount serves the routines editor under `/agent/routines/`, and each row
  of `/agent/threads/` names the routine whose firing started it.
- A firing can draw, from the catalog in `agent/board_catalog.py`: its thread shows the
  surface in the React app, where it can be saved like any other.
- Asked for one in the chat (*set up a weekly recap*), the agent writes it itself: nothing
  is saved until the member approves the card, and a firing cannot write routines.

Nothing fires until two processes run beside the backend:

```bash
make worker     # db_worker: runs each queued firing, and the work named agents are handed
make routines   # run_due_routines and sweep_spec_runs, once a minute; also stops unsponsored agents
```

The worker and the backend share one SQLite file, so `demo/settings.py` sets
`transaction_mode` to `IMMEDIATE`: a transaction takes the write lock as it begins and the
next one waits for it, up to SQLite's five-second timeout, instead of failing at once with
"database is locked".

In a deployment, the second is a cron line or a systemd timer, not a shell loop:

```cron
* * * * * cd /path/to/backend; uv run python manage.py run_due_routines; uv run python manage.py sweep_spec_runs
```

SQLite ignores the row lock `run_due_routines` takes, but a second sweep waits for the
first one's write lock, up to the same timeout. One sweep at a time is still simplest; on
PostgreSQL two overlapping sweeps fire a routine once.

## Named agents

`seed_board` makes one, `triage`, with a user of its own that cannot sign in. [The gallery's
README](../README.md#an-agent-that-is-somebody) says what it does; this is where each part is.

- `board/models.py` has `NamedAgent` and `WorkItem`, and `Routine.named_agent_model()` names the
  first, which is what lets a routine be an agent's duty. The user itself is marked by
  `django_spec_agents.contrib.agent_users`.
- `agent/server.py` gives the board mount `work_items=`, the tool that hands work on, and the
  agents beside the people under `@`. `board/spec_tasks.py` binds the spec that does the work to
  the same queue as a routine's firing.
- **The worker also runs the reply where the agent was asked.** It does so inside the job that
  did the work, so a job may last its own time limit and then the reply's. The lease in
  `board/spec_tasks.py` leaves room for both. A child session's report wakes its parent in the
  server, unless a job on the worker started the child.
- **`user` may be several people.** In an agent's run a service or selector gets the kernel's
  `ActingFor`, the agent first and the person last. `board/acting.py` takes the owner from one
  end and the hand that made the change from the other; a permission class is asked of each.
- **A function tool has to refuse for itself.** `list_team_events` is guarded by its spec, but
  `query_model`, `read_conversation` and the four that write a skill go by the person's rights
  alone. An agent's run is not offered them, but for `read_conversation`, which refuses it when
  called. `read_attachment` stays, since the person may
  attach a file in the agent's thread, and it opens any file that person uploaded.
- **An agent is nobody to view as and nobody to invite.** `support/access.py` and the people
  under `@` both leave out a user with an agent's profile.

Migration `0006` renames `Routine.principal` to `requester` by hand. `makemigrations` writes a
drop and an add instead, which would lose whom each routine runs as.

## Saved widgets

A surface the board agent drew can be kept outside the chat, as a **snapshot** of its data
or **live**. A live widget holds a recipe: which of the chat's tool calls to make again, and
an expression for each value of its data. `agent/scripted_compiler.py` writes that recipe
offline (with `DEMO_MODEL` set, the real model does), and the server keeps only what gives
the drawn data again. A refresh asks no model: it makes the calls as whoever is looking.

| Ask for | Live | Fed by |
| --- | --- | --- |
| *draw the hours booked per room* | yes | `list_events` |
| *draw a chart of the hours per room* | yes | `list_events` |
| *draw the longest bookings* | yes; filled for staff only | `query_model` |
| *draw what is on my screen* | yes; the browser answers | `read_board`, a tool of the page's |
| *draw my week* | snapshot only | `week_overview` |
| *draw the facilities rooms* | snapshot only | a connector's `show_rooms` |

The last two cannot be live because a refresh calls only a tool that says it reads and that
asks nobody. `week_overview` carries no read-only hint, and the connector's tool asks before
it runs. Saving either live is a `400`.

- **Who sees and shares.** `board/widget_policy.py` decides. Everyone keeps widgets of their
  own, and an organisation's admin (the `demo` user) may share a live one with it. The
  `member` user sees shared widgets and cannot share. A shared snapshot is refused, since it
  would show everyone the saver's own data.
- **Shared later, and taken back.** The admin can share a widget of their own after making it,
  with **Share** on its card. It keeps its id and its pins. **Stop sharing** makes it its
  owner's alone again. If the owner's account is deactivated, nobody would see it then, so the
  card does not offer it, and a page that still does is told to delete the widget instead.
  Deleting an account deletes its widgets.
- **A shared widget shows each viewer their own board.** `seed_board` gives `member` a small
  week in another room, so the two users' "hours per room" differ. The longest bookings stay
  empty for `member`: `query_model` is offered to staff alone.
- **The button.** "To backlog" on a booking calls `move_event`, bound in `agent/widgets.py`,
  so no model decides what it does. Every press shows the question first. Pressed in the
  chat, before anything is saved, the agent makes the same call behind the same approval.
- **Updated from the chat.** In a chat about a widget, *change this widget's heading to Busy
  rooms* ends in django-ag-ui's `update_widget`, which asks and then replaces the drawing, the
  recipe and the title. It is final, and the card says so. Who may is `can_write` in
  `board/widget_policy.py`: the owner of a personal widget, and any admin of the organisation
  for a shared one. Nobody else is offered the tool. A shared widget that another admin updates
  still goes back to its `owner` when it is taken back, since that column is the gallery's own.
  The approval also works after a reload, when the chat no longer names the widget.
  `update_widget` takes a snapshot too, and then today's data replaces the day it kept, so the
  offline script declines one. A real model may still propose it, behind the same card.
- **Once a minute.** One viewer refreshes one widget at most once in 60 seconds; sooner is a
  `429` with `Retry-After`. A button that worked lets one refresh through early. A chat
  about a widget reads it through the same allowance.
- **One process.** The minute, the values last shown, a refresh that waits for the browser
  and the keys that keep a repeated save from making two widgets are in Django's cache. This
  project sets no `CACHES`, so that is the memory of the one `uvicorn` process. A second
  process needs a cache they share, such as Redis.

`tests/test_widgets.py` drives all of it over HTTP.

## Errors

Business-rule failures raise `ServiceError` (or `ServiceValidationError`), never a
DRF exception. The *member* says what kind of failure it is, and every transport
gets the distinction: `ServiceConflict` is a `409` and `ServiceNotFound` a `404`
over HTTP, and a readable tool error under the agent. A DRF `APIException` would
be correct over HTTP and an unhandled failure everywhere else.

This paragraph used to say that every non-validation service error maps to `422`
and that a `status_code` attribute on a subclass has no effect. That was true
when this gallery was built and stopped being true in drf-services 0.40.0, which
is where the two members arrived -- see the comment above `SlotTaken` in
`board/services.py`, which records how the change was noticed.

Under the agent, a refusal is a *failed* tool call. The service's
`ServiceConflict` reaches the model as a tool return marked
`outcome == "failed"` and carrying the service's own sentence, and django-ag-ui
forwards that flag onto the `TOOL_CALL_RESULT` the browser receives, under
`metadata`, which is where the web component reads it to settle the card as an
error. Two tests in `tests/test_approval.py` hold both copies of it, off the wire:

- `test_a_board_refusal_reaches_the_browser_marked_failed` books a slot that is
  already taken and asserts that the last `TOOL_CALL_RESULT` in the stream has
  `metadata.outcome == "failed"` and that its content carries the reason
  (`"already held by"`).
- `test_a_board_refusal_is_stored_marked_failed` reads the same conversation
  back through `/agent/threads/<id>/`, the copy a reload replays, and asserts
  the stored tool message carries the same `metadata.outcome`.

An answer therefore reads the flag, not the wording: `_import_verdict` and
`_board_refused` in `agent/scripted.py` both branch on `outcome == "failed"`.
The one refusal with no field is a decline made in the browser, which is an
ordinary successful return whose text says so, and `_refused` still tells that
one apart by its shape.

## Tests

```bash
uv run pytest
```

They drive the real endpoints the way a client does — a token in a header, a
`RunAgentInput` body, SSE parsed off the wire — including the multi-round tool
loop, the declined confirmation, and the verification read that waits for a page
that is still saving.
