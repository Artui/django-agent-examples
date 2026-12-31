# Framework integration gallery

One demo app, built once per frontend framework, against one shared Django
backend: a **scheduling board** the user can drag around and the agent can drive.
The point is not the board. The point is that the same
[`<ag-ui-chat>`](https://github.com/Artui/agents-web-components) element, the same
AG-UI endpoint, and the same service specs work inside each framework's own
idioms, and that you can watch an agent scroll, drag, navigate and read a real
host page.

Every package here is installed **from PyPI and npm**, the way a stranger would
install it. Nothing is linked to a local checkout.

| Directory | What it is | Port |
| --- | --- | --- |
| [`backend/`](backend/) | The shared Django backend: board API, two agent mounts, the admin, an offline model | 8000 |
| [`react/`](react/) | React 19, Vite, React Router | 5173 |
| [`vue/`](vue/) | Vue 3 (`<script setup>`), Vite, Vue Router | 5174 |
| [`svelte/`](svelte/) | Svelte 5 runes, Vite, a twenty-line router | 5175 |
| [`angular/`](angular/) | Angular 22, standalone components, signals, zoneless | 4200 |

There is a fifth surface with no directory of its own: **the Django admin**, served
by the same backend at `/admin/`. It is the one place in this gallery where the
pages are server-rendered, the principal is a session, the component arrives as a
vendored bundle instead of an npm dependency, and every navigation is a real page
reload. See [The admin surface](#the-admin-surface).

## Quick start

Two terminals. The backend first:

```bash
cd backend && uv sync && uv run python manage.py migrate && uv run python manage.py seed_board && uv run uvicorn demo.asgi:application --port 8000
```

Then any of the apps — they are interchangeable, and all four talk to that one
backend:

```bash
cd react && pnpm install && pnpm dev
```

Open <http://localhost:5173> for the React app, or
<http://localhost:8000/demo-login/> for the admin surface (that URL signs the demo
user in; it works only while `DEBUG` is on, and it exists so the gallery needs no
password typed anywhere). No API key, no account, no model provider: the
backend answers with a scripted local model unless you tell it otherwise (see
[backend/README.md](backend/README.md#a-model-or-not)).

Ask the assistant:

- *what is on the board?*
- *just the titles on the board* — the first call aims its `fields` selection at
  the page the tool returns rather than at each event, and the retry that comes
  back is what corrects it
- *move standup to Friday at 11:00*
- *book a design sync on Friday at 14:00*
- *scroll to Friday 17:00*
- *switch to the agenda view*
- *put the onboarding doc first in the backlog*
- *show only the Basalt room*
- *move standup to Friday* — a day and no hour, so it asks which slot
- *ask the planner when Friday is free* — the agent hands the question to a
  sub-agent, and the tool card shows the planner working until it answers. Stop
  on its row ends the planner, and the agent carries on
- *draw the hours booked per room*, *draw a chart of the hours per room*, *draw my week* or
  *draw the longest bookings*, in the React app, whose catalog the agent draws from
  ([Drawn surfaces](#drawn-surfaces))
- *in a session of its own, draw the hours booked per room*: the drawing is made in a
  conversation of its own, listed under this one, which reports back when it is done
- *@triage book a retro on Friday at 18:00* or *@triage how busy is the team?*, picking
  `@triage` from the menu and with `make worker` running: an agent with a user and permissions
  of its own does it ([Named agents](#an-agent-that-is-somebody))

To be someone else, set `VITE_DEMO_TOKEN` before `pnpm dev` or `pnpm build` in the
React, Vue or Svelte app, or put it in that app's `.env.local` (git-ignored).
`seed_board` seeds a second person, `member-token-not-a-secret`, in the demo user's
organisation but not its admin, so the skill editor has someone to refuse a company
skill. Unset or empty, the app sends the demo user's
`demo-token-not-a-secret`. The Angular app has no `import.meta.env` and always sends
the demo user's token ([angular/README.md](angular/README.md)).

Or press the **What is on this day?** chip, in a fresh chat, or from `/` once a
message is sent. In the day view it sends *What is on Thu 13?*, because the page
filled the day in; in the week view it refuses to send and says which value is
missing.

Or attach [`samples/week.csv`](samples/week.csv) with the clip in the composer and
say *import these events*. The file uploads out of band, the agent reads it
server-side, and each row it finds asks before it is written — so that one sentence
also shows what a batch of gated writes looks like.

## Drawn surfaces

In the React app the agent can answer with an A2UI surface: it reads with a tool, then
calls `render_a2ui` with components and the rows to fill them.

- **The page brings the components.** `react/src/assistant/boardCatalog.ts` is the
  catalog: A2UI's basic components, the library's `Chart` (`chartComponent()`) and one of
  the app's own, `LoadBar`, a labelled bar.
  `registerA2ui(chat, { catalog })` posts it with each run, and the backend offers
  `render_a2ui` only to a page that did. The other three apps post none, so there the
  agent says it has nothing to draw with, and lists the facilities rooms in words.
- **A run with no page draws too.** A routine's firing and a child session have no page to
  post a catalog, so the board mount holds a copy of React's (`a2ui_catalog=` in
  `backend/agent/server.py`). Run `pnpm catalog` in `react/` after changing the catalog; CI
  fails when `backend/agent/board_catalog.json` is behind. The copy joins the context of
  every such run, about 13,500 characters of the 40,000 `max_chars` allows.
  A child session is offered only the tools its parent had, so it draws when it was started
  from the React app.
- **Only React shows them.** Opened in the Vue, Svelte or Angular app, a thread a routine or
  a child session drew in has the tool steps and the agent's words, and nothing in the
  drawing's place.
- **Six surfaces, five reads.** Hours per room, as bars or as a chart, come from
  `list_events`, the week from `week_overview`, the longest bookings from `query_model`
  (django-admin-agent's, kept here to the user's own events and offered to staff only),
  *draw what is on my screen* from the page's own `read_board`, and *draw the facilities
  rooms* from the Facilities connector's `show_rooms`, set up [below](#connectors).
- **Values are bound, not written in.** The tool's rows go in the surface's data and the
  components point at them, so the same components can be filled again from a later read.
  A real model is told so by the `drawing-from-data` guide, since a value it writes into a
  component cannot be refreshed once the surface is saved as a live widget.
- **A reopened thread draws them again.** A surface is pushed beside the conversation,
  not stored in it. django-ag-ui's `DrawnSurfaces` puts each one back from the stored run
  that drew it, and a forked thread keeps those drawn before the fork.

### Saved widgets

A drawn surface can outlive its conversation. In the React app, press **Save as a widget**
under one, on the board or on the agents home with the board agent in front: a live widget
reads its data again, a snapshot keeps it as it was.
[The backend's README](backend/README.md#saved-widgets) says which can be live and who may share.

- **On the board**, `<ag-ui-widgets>` lists them under **Saved widgets**, to refresh or pin.
  A button that writes first shows the call and asks, and the board reloads after it.
- **On the agents home**, the pinned ones are in the rail. One saved there is listed on the
  board, where Pin puts it in the rail. A pin is each person's own, so a widget the admin
  shares appears in every member's list on the board, and in a member's rail once that member
  pins it. The save button comes from the board agent's
  directory entry, which names its `widgets_url`; the MCP agent's names none.
- **Some data is the page's.** *Draw what is on my screen* is refreshed by the server asking
  the page to run `read_board`, which `react/src/widgets/SavedWidgets.tsx` registers as
  `refreshable`. The home has no board to read, so there that widget says its data could not
  be read.
- **Chat about this** names the widget to the chat, which shows it as a chip. On the home the
  board agent comes to the front first, since it is the one that can read a widget.
- **The chat can change the widget.** After **Chat about this**, say *change this widget's
  heading to Busy rooms*. The agent reads the widget, reads its data again, draws it, and asks.
  Approving replaces the widget for good: its id, its pins and who sees it stay, and the old
  drawing is not kept. An open page draws the new one at its next refresh. The offline script
  leaves a snapshot alone, since drawing it again would replace the day it keeps.

## Connectors

The header's **More** menu has a **Connectors** panel on the board mount of every
app. It connects remote MCP servers over OAuth: discovery, dynamic client
registration and PKCE, against any server that follows the MCP authorization spec.
`backend/connectors/` is the consumer side of django-spec-agents' connectors: the
model, the policy, a Fernet credential store that refreshes tokens, and the sign-in
flow. The React app's agents home has the same panel for the board agent, whose
directory entry names its URL.

- **Who connects what.** A member's connectors are their own. An admin's are the
  team's: members see them read-only, sign in to each as themselves, and every call
  to a team connector's tools asks first. An admin can tick **One credential for
  everyone**, connect it once, and every member uses that sign-in.
- **Something to connect to.** A third terminal serves an OAuth-protected MCP server
  with three note tools on loopback, which `DEBUG` lets a connector reach:

  ```bash
  cd backend && uv run python manage.py run_oauth_mcp
  ```

  Add a connector at `http://127.0.0.1:8765/mcp`, press **Save and connect**, and
  allow access in the popup.
- **The popup signs in as the session, not the token.** It cannot carry the app's
  `Authorization` header, so the authorize and callback routes fall back to the
  Django session. Visit <http://localhost:8000/demo-login/> first, or
  `/demo-login/?as=member` when the app runs with the member's `VITE_DEMO_TOKEN`.
  If the two differ, the sign-in is saved for the session's user, and the panel
  keeps asking.
- **A connector's view.** A fourth terminal serves a second MCP server, Facilities,
  built with django-spec-mcp, whose `show_rooms` tool draws an MCP Apps view. It
  signs in at the notes server's authorization server and checks each token there,
  so the notes server must be running too:

  ```bash
  cd backend && uv run python manage.py run_rooms_mcp
  ```

  Add a connector at `http://127.0.0.1:8766/mcp/` (with the slash), connect, press
  **Test**, turn `show_rooms` on and save, then say *show the facilities rooms*.
  The call asks first; once allowed, the view draws under a line naming the
  connector. The view is framed through `http://127.0.0.1:8000/sandbox-proxy/`, a
  page on the backend's origin rather than the app's, which is what lets the
  component show a third party's view at all. To see a changed view withheld,
  restart the server with `--view-uri ui://facilities/rooms-v2`: the tool still
  answers, its view is not drawn, and the editor's Test marks the tool View
  changed until it is approved again.
- **A view that calls back.** Facilities also has `book_room`, a tool only its view
  may call (`visibility: ["app"]`): the model is never offered it. To book from the
  view, open the connector, press **Test**, turn `book_room` on under **Used by this
  connector's view**, and save. Then ask for the rooms again, press a room's **Book**
  button in the view, and **Confirm** the card that names the connector, the tool and
  the room. The view redraws with the room booked by your Facilities sign-in. Every
  call asks; there is no always allow. With `book_room` off, the route refuses the
  call and nothing is booked. Bookings last until the server restarts.
- **A member who has not connected.** Run an app with the member's `VITE_DEMO_TOKEN`
  while the admin's Facilities connector is approved, and ask for the rooms. The run
  leaves Facilities out without contacting it, the agent says it is not connected, and
  the chat draws a row naming Facilities with **Connect**. Connect opens the panel on
  that connector; sign in (as the member, `/demo-login/?as=member`), the row goes, and
  asking again offers the Facilities tool. The row is never stored, so a reopened thread
  shows none.
- **Keys.** Credentials are sealed with `CONNECTOR_FERNET_KEYS` (comma-separated,
  newest first). Under `DEBUG` one is derived from `SECRET_KEY`. Without `DEBUG` there
  is none, and storing or reading a credential fails until it is set.

## Impersonation

A member of staff can view the board as a customer: on a page, through the API and through
the agent. Every change records who really made it.

With the backend and one app running:

1. Open <http://localhost:8000/support/>. It signs you in as `demo`, who is staff, and
   lists the customers. The seeded one is `member`. Press **Start**.
2. You land on `/board/`, the board as plain HTML pages, showing `member`'s events under a
   banner: *Signed in as demo, viewing member's board*, with a **Stop** button. Add an event
   there, *Check the door keys*: it goes to `member`'s backlog.
3. Go back to the app. It asks again when its window gets the focus, sees that the answer
   changed and reloads: the same banner, and `member`'s week.
4. Ask *what is on the board?* and the agent answers with `member`'s events. *Book a design
   sync on Friday at 14:00* books it on `member`'s board, after the usual approval.
5. Ask it to *put the door keys first in the backlog*. It is refused: the order of a
   backlog is its owner's alone, so that one operation cannot be done for somebody else.
6. Open `/support/` again. The changes listed there say both events are `member`'s and were
   made by `demo`. Press **Stop**, and every surface is `demo`'s own again.

**The switch is a row in the database**, one per member of staff, so it covers every session
and every token of theirs. Signing out does not end it; only **Stop** does. Nothing a client
sends names either person: a page, a request and a run all read the same row.

**The policy is asked on every call**, not only at the start. `may_impersonate` in
`backend/support/access.py` allows an active member of staff to view an active customer, and
never another member of staff, a superuser or themselves. Somebody who loses their staff
rights is refused on the next call, and can still stop.

| Follows the switch | Stays the staff member's |
| --- | --- |
| `/board/` and its form | `/admin/` and its assistant, `/admin-agent/` |
| `/api/events/` | `/mcp-agent/`, the agent whose tools come from an MCP server |
| The board agent's operations, its week overview and the planner's free hours | `/answers/`, the one-click answers |
| What a saved widget reads and what its button does, and the people `@` finds | The conversations, `#` included, the saved widgets, routines and the sessions an agent starts |

What that means in use:

- **An approval belongs to the board it was asked about.** A card raised as `member` and
  approved after **Stop**, or the other way round, is refused with a `403` and nothing is
  written. Start again and the same card can be approved, unless the conversation has moved
  on since: whoever has used the switch can answer only a card the thread is waiting on now.
- **A run that is already streaming** when you press **Stop** finishes on the board it began on.
- **The explain button** on a customer's event finds nothing, since that answer is about the
  reader's own events. The team's brief works when both are in one organisation, as the two
  seeded users are.
- **`@` offers no agent.** The customer never asked for its work, so only somebody who is
  acting as themselves may hand an agent any.
- **`query_model` is withheld**, so *draw the longest bookings* draws nothing while viewing.
- **A widget can lag by a minute.** Its last values are kept per signed-in user, so a widget
  refreshed just before the switch shows those until it may be refreshed again.
- **The record is of the board's operations.** An event edited in `/admin/` is in the
  admin's own history instead.

## Guides

The agents' instruction strings say only how to behave. How to work each page lives in
guides: Agent Skills `SKILL.md` files under `backend/agent/guides/board/`, loaded by
`agent/guide_sets.py`, and on the admin mount the two django-admin-agent bundles
(`admin-changelist`, `admin-change-form`). Each guide names the routes it applies to and
the tools it relies on. A run is offered a guide only when it has all of those tools, and
a guide matching the current route loads on its own. The
route comes from each app's route map (`week`, `day`, `agenda`; the admin's
`app.model.changelist`, `.add`, `.change`). So on the agenda the run carries "the
agenda has no drop targets, go to the week first", and on the week it carries how a drag
onto a slot saves and how to tell whether it went through.

`manage.py check` runs each mount's `check_guides()`: a guide naming a tool no run can
have, or one too long to load, fails it. `GALLERY_GUIDES=deferred` offers every guide
without loading any, and `GALLERY_GUIDES=off` offers none. The comparison below uses
both.

### Comparing guide arms against a live model

A manual command, not part of CI or the default `pytest` run. It drives the React board
in Chrome (installed Google Chrome, through `playwright-core`; nothing is downloaded)
against a real model, so it spends API credit:

```bash
ANTHROPIC_API_KEY=... pnpm --dir react compare
```

It runs three arms (`off`, `deferred`, `auto`) × five slot moves (three started on
`/agenda`, two on `/week`) × ten trials. For each arm it starts its own backend on a
throwaway database (`GALLERY_DATABASE`) and serves a fresh build of the app with
`vite preview`, so a board or dev server you have open is left alone. It reseeds before
every trial, confirms each card the run raises, answers up to two questions the
same way in every arm ("Yes, go ahead." and the task where the card takes text, otherwise
the choice naming the day, the hour or a yes), counts a question it could not answer
apart, and scores a run right when the event
lands in the target slot, nothing else moved and no failed-drag banner showed. A right
move made through `move_event` is counted apart from one made on the page, and the
deferred arm's `load_capability` calls are counted. Results go to a JSON file and a
table.

The key comes from the shell that runs the command and is passed through to the backend
it starts; the backend reads `DEMO_MODEL` and `ANTHROPIC_API_KEY` from its environment
only. There is no `.env` file and none should be added. `DEMO_MODEL` defaults to
`anthropic:claude-sonnet-5-5`; the Anthropic client is added for the run with
`uv run --with`, so the backend's declared dependencies do not change. Options:
`--arms`, `--tasks`, `--trials`, `--headed`, `--out`. `--scripted` runs the offline
scripted model instead, which checks the driver without a key.

## What the gallery demonstrates

| Interaction | How |
| --- | --- |
| Scroll a target into view, vertically | built-in `scroll_to` plus the page map |
| Scroll a target into view, horizontally | the same call, two-axis scroll container |
| Move an event to a new slot | built-in `drag_and_drop`, the page's own drop handler saves |
| Reorder within a list | the same call, list drop targets |
| Navigate between views | `routeMap` plus the host's `navigate` seam |
| Read the board's state | `read_page`, `read_board`, and the server's own `list_events` |
| Gate a saving move behind a confirmation | `confirmPredicate`, in the browser |
| Gate a server-side write behind an approval | the agent's own tool guard, over the wire |
| Refetch after a write the page did not make | the component's `ag-ui-run-finished` and `ag-ui-missed-calls` events |
| Co-edit one object with the agent | AG-UI shared state, in the React app's week note |
| Read a file the user attached | `attachment_store=` and the composer's `data-attachments-url` |
| Mention a person with `@`, or one of your own conversations with `#` | `mentions=` and the composer's `data-mentions-url` ([Mentions](#a-mention-is-an-id-and-the-id-is-a-claim)) |
| Mention a record in the admin with `@` | `DJANGO_ADMIN_AGENT["MENTION_MODELS"]` ([The admin surface](#the-admin-surface)) |
| Ask the user a question mid-run | `askUser`, the component's built-in `ask_user` frontend tool |
| Resume or fork a past run | `step_store=` and the ⭯ panel's `data-runs-url` |
| Launch a prompt the page completes | a skill with a `{placeholder}`, filled from `skillContext` |
| Share a skill with the organisation, and take it back | `place` and `name_taken` on the skill policy ([Sharing a skill](#sharing-a-skill-moves-it-and-the-host-says-who-may)) |
| Make the widget look like the host | four different mechanisms, one per app (below) |
| Run the whole thing in another language | the component's `strings`, in the Svelte app |
| Dictate instead of typing | `transcription_backend=` and the composer's `data-transcribe-url` |
| Narrow a read, and recover from narrowing the wrong thing | a `fields` shape on the list spec, and the retry the transport sends back |
| Draw a tool's result as titled rows, ids left out | `FieldMarking` on the spec's presenter, in `board/specs.py` and `agent/mcp_server.py` |
| Hand a question to a sub-agent, and show it working | `SubAgents` wrapped in `SubAgentObserver`, on the board and admin mounts |
| Connect a remote MCP server over OAuth, for yourself or the team | `ConnectorMount` and the component's `data-connectors-url` ([Connectors](#connectors)) |
| View the board as a customer, with a record of who really changed it | one `get_principal` hook for the pages and the API, and a `deps_factory` for the agent ([Impersonation](#impersonation)) |
| Hand work to an agent that has permissions of its own | `agent_mention_source`, `DelegationToolset` and `work_items=` on the board mount ([Named agents](#an-agent-that-is-somebody)) |

All four apps implement the first nine, and every one of them has been driven
agent-side in a browser rather than only compiled. The admin surface adds two more
that no single-page app can show — filling a form field and saving it, across full
page reloads. An interaction that needs a *new* built-in tool belongs upstream in
the web component, not here.

## What each framework taught us

The board copies across cleanly. What does not is the one boundary that matters:
several of the element's inputs are read once, while it connects, and the thread
history is fetched at that same moment. Each framework reaches that window
differently — and only one of them reaches it declaratively.

| App | Pre-insertion window | What it does |
| --- | --- | --- |
| React | None; refs attach after insertion | `createElement`, configure, `appendChild` |
| **Vue** | **Yes** — a directive's `beforeMount` | Attributes in the template, properties in the directive |
| Svelte | None; `use:` actions and `$effect` run after insertion | Same as React |
| Angular | None; bindings apply during change detection | Same as React, in `ngOnInit` with `@ViewChild({static: true})` |

Each app's README has the worked version, plus that framework's own surprise —
Vue's `isCustomElement`, Angular's `:host { display: contents }`, Svelte's runes.
The fallback in every framework is `element.reload()` once configuration lands.

## Four ways to make it look like yours

The widget is a shadow DOM, which is a wall with named doors in it. Each app opens a
different one, so the four together are the whole surface rather than one recipe
copied four times.

| App | Mechanism | Reaches | Cannot reach |
| --- | --- | --- | --- |
| [React](react/) | `--ag-ui-*` custom properties | any colour, radius or font the component parameterised — and they inherit, so dark mode comes free | anything it did not parameterise |
| [Vue](vue/) | `::part()` | any element the component named, structurally: the header is a plain bar and the bubbles are square | elements without a part; names are looked up, and a wrong one fails silently |
| [Angular](angular/) | named slots | *content* — this app projects its own SVG icons into the header buttons | layout, which is the shadow root's |
| [Svelte](svelte/) | `strings` | every word the component composes at runtime, in German | text the **server** sends: skills, tool labels, what the model says |

The last row is the one worth reading twice. Localizing the component does not
localize the conversation: the Svelte app's chips still read *Tidy up my week*
because that catalog comes from `/agent/skills/`, and localizing it is the server's
job, per request. `strings` covers what the component says about itself.

## The admin surface

`http://localhost:8000/admin/` is the same board through `django.contrib.admin`,
with [django-admin-agent](https://github.com/Artui/django-admin-agent) putting the
assistant in the admin chrome. It is in the gallery because it is *different from
the other four in every way that matters*, not because it is another framework:

| | The four apps | The admin |
| --- | --- | --- |
| Pages | One, client-routed | Many, server-rendered |
| Principal | A token in a header | A session cookie |
| CSRF | Does not apply (no cookie) | Applies, so `csrf_exempt=False` |
| The component | An npm dependency you bundle | A vendored bundle served as a static file |
| Navigation | `navigate` keeps the run in memory | A real reload, so the run is checkpointed and resumed |
| Tools | The board's own page actions | Admin-aware ORM and DOM tools |

Ask it:

- *how many events are there?* — answered server-side from the ORM
- *open the events list* — a navigating tool, completed from the page it lands on
- *rename Retro to Sprint retro* — find the row, open its form, type into the
  field, save: four tools across two full page reloads, with a confirmation at
  each write
- *tell me about @…* — type `@` and pick an event or a skill; the agent reads that one
  record by its id. *Open @…* goes to its form and *rename @… to Sprint retro* renames
  that event and no other of the same name. After a reload, *what room is it in?* is
  still about it
- *ask the planner when Friday is free* — the same sub-agent the board mount
  delegates to, drawn in the sidebar on the `delegate_task` card

**Serving static files is not optional, and a bare ASGI server does not.** The
agent endpoint streams, so the project runs under uvicorn; `runserver` would serve
static files but cannot stream. The component's bundle *is* a static file, so a
project that follows only the "deploy under ASGI" half gets an admin with no agent
in it and no error to explain why. This backend adds
`staticfiles_urlpatterns()` (DEBUG only) to close the gap; a real deployment uses
`collectstatic` behind a web server, or WhiteNoise.

## How the pieces fit

**One spec set, two transports.** The board's operations are declared once
in `backend/board/specs.py` as `ServiceSpec` / `SelectorSpec` objects in a
`SpecRegistry`. The DRF viewset reads that registry for its HTTP routes (all but the
team's week, which only an agent asks for), and
`AGUIServer(service_specs=registry)` turns the same objects into agent tools with
no MCP hop in the path. So the drag a user performs and the move an agent
performs end in the same service, with the same permission check and the same
business rules.

**The page is the authority on what exists.** The app reports its addressable
surface — event cards, grid slots, days, the backlog — through `getPageMap`, and
resolves those ids back to elements through `resolvePageTarget`. The agent never
guesses a selector: it reads the page, then names something the page told it
about. Everything else follows from that: a stale id fails cleanly, and the same
agent works against four different DOMs.

**A move is the page's to save.** The built-in `drag_and_drop` fires the native
drag sequence and the app's own drop handler posts the change. That is why the
element gates it behind a confirmation card here, and why the agent reads the page
again afterwards rather than assuming (see the notes below).

## Things that are not obvious

Nineteen things that cost us time, each one its own heading so you can skim the
outline and read only what is about to bite you. Nothing here is a workaround for a
broken package — most of it is a seam that behaves correctly and differently from
how it reads.

- **Driving a page** — [native drag and drop](#the-board-must-use-native-html5-drag-and-drop) · [dispatch is not outcome](#a-page-action-reports-that-it-fired-not-that-it-worked) · [a page that saves late](#a-page-that-saves-asynchronously-should-say-so) · [the context field goes nowhere](#runagentinputcontext-does-not-reach-the-model) · [embedded needs a bounded box](#placementembedded-fills-the-box-the-host-gives-it) · [scrolling](#both-ends-of-a-two-axis-scroll-are-not-centred)
- **Approvals and writes** — [two confirmation mechanisms](#there-are-two-confirmation-mechanisms-and-they-are-not-variants-of-each-other) · [a server write the page cannot see](#a-server-side-write-is-invisible-to-the-page-showing-the-data) · [which refusal it is](#a-refused-write-says-which-kind-of-refusal-it-is) · [a batch of gated writes](#a-batch-of-gated-writes-asks-once-per-call-in-that-calls-own-card)
- **Channels to and from the model** — [shared state](#shared-state-is-the-other-channel-and-it-is-not-a-substitute) · [attachments](#an-attached-file-never-travels-on-the-wire) · [mentions](#a-mention-is-an-id-and-the-id-is-a-claim) · [skills](#a-skill-either-publishes-its-prompt-or-keeps-it) · [sharing a skill](#sharing-a-skill-moves-it-and-the-host-says-who-may) · [voice](#voice-is-one-method-and-the-gallerys-is-scripted-like-the-model) · [asking a question](#asking-a-question-is-a-tool-call-not-an-interrupt)
- **Runs that outlive a page** — [resuming](#a-resumed-run-is-a-new-run-seeded-from-a-snapshot) · [reading the run list](#the-run-list-is-readable-and-has-one-rough-edge-left) · [errors after the first byte](#an-error-after-the-first-byte-of-a-stream-is-an-event-not-a-status-code)

### The board must use native HTML5 drag and drop

`drag_and_drop` dispatches the standard sequence — `dragstart`, `dragenter`,
`dragover`, `drop`, `dragend` — with one shared `DataTransfer`. A board built on a
pointer-event drag library (dnd-kit, most "modern" React DnD packages) listens to
`pointerdown`/`pointermove` and will not react at all: the agent's drag becomes a
silent no-op. Pick a library that listens to drag events, or use the native API as
these apps do. React's synthetic `onDrop` does receive the dispatched sequence,
including the `DataTransfer`.

### A page action reports that it fired, not that it worked

`drag_and_drop` returns as soon as it has dispatched the drag. Whether the page's own
save succeeded is invisible to it, so a refused move still looks like a successful
tool call. Two things follow, and both are in these apps: the page reports its own
refusals (the banner, which each app's page map lists under `alerts` through the
component's `pageAlertsFrom()`), and the agent reads the page again before claiming
anything, saying what the banner says when there is one.
Where the truth matters more than the visible action, call the operation as a server
tool instead — `move_event` returns the real error.

### A page that saves asynchronously should say so

The page map carries a `saving` flag, because a verification read straight after a
drag can outrun the page's own save and conclude that nothing happened. An agent can
wait for a page that tells it when it is busy; it cannot wait for one that does not.

### `RunAgentInput.context` does not reach the model

The element can auto-inject the page map into every run's `context`, but the
Pydantic-AI AG-UI adapter does not read that field, so on this backend it goes
nowhere. The `read_page` tool is the channel that works, and it is the one these apps
rely on. Nothing to configure; just do not expect the injected copy to be visible
server-side.

### `placement="embedded"` fills the box the host gives it

So give it one. A grid or flex item defaults to `min-height: auto`, which lets a
growing transcript push the composer off the bottom of the window instead of
scrolling inside the panel. `min-height: 0` plus `overflow: hidden` on the containing
element is the fix, and it belongs to the page.

### Both ends of a two-axis scroll are not centred

`scroll_to` centres the target vertically and brings it into view horizontally
(`inline: "nearest"`), so on a wide board the target lands at the near edge rather
than the middle. It is in view, which is the contract.

Related, if you drive these apps with an automated browser and `scroll_to` appears to
do nothing: check whether a plain `scrollTo({behavior: "smooth"})` works there at all.
Under `prefers-reduced-motion` the component scrolls instantly instead, which is the
path that always works.

### There are two confirmation mechanisms, and they are not variants of each other

`confirmPredicate` gates a *page action* inside the browser: the element asks before
it dispatches, and if you refuse, the server never hears about it. The agent's tool
guard gates a *service tool* inside the run: the call is deferred rather than
executed, the run finishes carrying an interrupt, the component renders the approval
card, and the loop resumes with your answer. Nothing runs until it does, which is the
difference that matters for a write. The board's moves and bookings are gated the
second way, per endpoint (`config=`), so the admin mount next door keeps its own policy.
A backlog reorder asks on neither path: the guard exempts `reorder_event`, and the
page's predicate asks only for a drop on a slot.

Two consequences worth knowing before you copy the pattern. A gated call is invisible
to the model — the tool stays in its list and the resumed round looks like any other
round, so gating is a deployment decision rather than something a model has to be
taught. And a *refusal* is a tool return, not an error: a denied approval carries
`outcome == "denied"`, while a cancelled page action is an ordinary successful result
whose text happens to say so. Read the outcome, not the wording.

### A server-side write is invisible to the page showing the data

Closing that is three lines. Approving a booking writes the row while the board keeps
showing what it fetched on mount, because nothing told it otherwise. That gap is what
produced the component's `ag-ui-run-finished` event, and all four apps listen for it:

```js
for (const heard of ["ag-ui-run-finished", "ag-ui-missed-calls"]) {
  chat.addEventListener(heard, () => void board.reload());
}
```

They refetch after every run, whatever the event lists. Its `invalidated` is empty for a run
the server started and finished between two of the chat's checks, so a page that waited for a
key there would stay stale. `ag-ui-missed-calls` tells of the calls no finished run lists,
such as one approved in another tab.

### A refused write says which kind of refusal it is

The board raises `ServiceConflict` for a taken slot and `ServiceNotFound` for an
event that is absent *or not yours* — the same answer for both, deliberately, since a
403 on a row you cannot see confirms that it exists. Over HTTP that is `409` and
`404`; under the agent it is a readable tool error either way. These were plain
`ServiceError` subclasses when this gallery was built, because there was nothing else
to raise: everything non-validation mapped to a fixed `422`. Writing a `status_code`
attribute here, watching the 422 come back, and going to look is what produced the
two members upstream.

### A batch of gated writes asks once per call, in that call's own card

Importing three rows defers three `create_event` calls, and the wire takes a
different answer for each. Each question renders **inside the tool card of the call it
gates**, above that call's arguments, and all of them appear at once — so a batch is
answered per row rather than in the order the cards happen to arrive.

The reason the card matters is that the *question* cannot tell them apart: prompt text
comes from the tool, so all three read "Add this event to the board?". What
distinguishes them is the arguments displayed above each one. While the run waits,
those cards read **`waiting for you`** rather than "running…", because nothing is
running — the stream is over and the server is idle. A frontend tool like `ask_user`
does keep saying "running…", correctly: the browser is executing it.

### Shared state is the other channel, and it is not a substitute

The React app's **week note** rides `RunAgentInput.state`: the page sends it with
every run, a server-side tool rewrites it, and the snapshot streams back, so the page
re-renders having executed nothing. `registerPageState` is the opposite arrangement —
the agent calls back into the page's own writer. Ask for *summarise the week into the
note* and you can watch both halves at once: two server tools in **one** request, the
second's argument composed from the first's result, and the note appearing on the page
from the state event rather than from either tool's return value.

Worth being precise about, because it is easy to overstate: the write is still a tool
call, so it still renders a card and could still be gated. What differs is who holds
the value and who changes it.

### An attached file never travels on the wire

And the model is told about it in its instructions. The composer uploads to
`attachments/` and keeps a ref — an id, a name, a type, a size — which rides the
message it sends. The server collects the refs off the posted messages, renders them
as a fenced manifest, and hands that to the model as *additional run instructions*:
not a message, not part of the prompt, never stored on the thread. The model reaches
the content by passing an id to `read_attachment`, which exists only for that request
and only for that user, so an id the client invents resolves to nothing.

Two consequences worth knowing: a large file costs one upload rather than a payload on
every turn, and — because the manifest is derived from the *messages* — it rides every
later turn of the conversation, which is durable across a reload and therefore not a
signal that the current question is about the file.

### A mention is an id, and the id is a claim

Type `@mem` and pick *member*, or `#` and pick an earlier conversation. The message reads
as plain text and carries an id for each in its `metadata`. The server asks each source to
find that id again, in every run, with the rights of the person who sent it, or for `@` the
customer's while they view as one. A thread id somebody made up, or one of another person's
threads, reaches the model as *not found or not permitted*.
`agent/people.py` and `agent/conversations.py` are the two sources; `@` also finds
[named agents](#an-agent-that-is-somebody).

The model is told a short text and the id, not what the conversation says. It reads that
with `read_conversation`, a tool that asks the store for the caller's own thread and finds
nothing else. Try *what was said in #…* after picking one, or *who is @member*.

The admin's `@` is django-admin-agent's own source, over the models `MENTION_MODELS` lists
in `demo/settings.py`. Each needs `search_fields` on its `ModelAdmin`, or the server refuses
to start. It asks the `ModelAdmin` who may view what, so staff who are not superusers are
offered their own events only, and nothing of a model they have no view permission for.

### An agent that is somebody

`@triage` is an agent with a user of its own, so it has permissions of its own and its name
goes on what it changes. Mention it and the board's agent hands your message on. The work is
queued, runs in a thread of its own that you can open, and answers in the thread you asked
from. The board's chat, left open on that thread, checks every five seconds for a run the
server started and shows its answer, also when the whole run fell between two checks. The
agents home's chat does not check, so open the thread again there.

**It may do only what both of you may.** Every permission is asked of the agent and of you, so
handing work on never widens what you can reach. `seed_board` lets `triage` and `demo` read
the whole team's week, and `member` not:

| Who asks | *@triage how busy is the team?* |
| --- | --- |
| `demo` | the agent counts everyone's events |
| `member` | refused, though the agent may read them when nobody asked it |

**It works on your board, and the record names it.** *@triage book a retro on Friday at 18:00*
waits in the agent's thread for your approval, as a booking in your own chat does. The event is
then yours, and `EventChange` says `triage` made it.

**A person answers for it.** `demo` is its sponsor. Deactivate that user, or take their admin
role in the organisation away, and work already queued is refused when the worker reaches it.
The next `run_due_routines` switches the agent off, and `@` stops offering it. Seeding again
does not switch it back on.

**It has a duty of its own.** *Weekday team check* is a routine with nobody behind it: it runs
as the agent alone and may use only the tools in the agent's charter, here the one read. Its
threads belong to the sponsor. What another member asked the agent stays theirs: the sponsor
cannot open that thread.

[backend/README.md](backend/README.md#named-agents) says how it is wired.

### A skill either publishes its prompt or keeps it

And the choice is a real one. Two of the three chips carry no prompt text: the client
sends the bare `/name` token and the agent decides what it means, so nothing internal
reaches anyone who can read the catalog — and `/agent/skills/` is a plain GET. The
third publishes *What is on {day}?* on purpose, because it buys something the other
kind cannot have: a placeholder **the page fills in**. The server does not know which
day you are looking at, and the browser does.

`skillContext` is that seam — a callback read at the moment the chip is pressed. The
apps return a day only in the day view, so in the week view the placeholder cannot be
filled, and the component does something better than refusing: it puts the
partly-filled prompt in the composer with `{day}` **selected**, focuses it, and says
which value it wanted. The next keystroke replaces the placeholder. Switching to the
day view is the other fix, which makes the guard something you can drive rather than
read about.

### Sharing a skill moves it, and the host says who may

A stored skill is personal or the company's. In the skill editor, an admin of the
organisation can share a skill they wrote: everyone in the organisation then has it in
their catalog and their runs, and nobody outside does. *Stop sharing* gives it back to
the person who wrote it, whichever admin presses it. A new skill of an admin's is the
company's unless the form is set to personal. A member is offered neither choice.

None of that is a setting on the component. The editor draws what the server offers,
and the server asks this gallery's own policy, `OrganisationSkillPolicy` in
[`backend/board/skill_policy.py`](backend/board/skill_policy.py). `can_write` says who
may share, `place` sets the columns that hold the scope, and `name_taken` refuses a
second skill of one name in one scope. A policy without `place` offers no sharing.

`place` also refuses to give a skill back when its writer has no active account in the
organisation, since nobody would have it then. The seeded `/meeting-brief` is such a
skill: no person wrote it, so it can be turned off but not taken back.

### Voice is one method, and the gallery's is scripted like the model

The mic posts a clip to `transcribe/`, the backend answers with text, and the text
lands in the composer — not sent, so you read it first. A `TranscriptionBackend` is a
single async method with no store and no artefact behind it, which is why swapping in
a real provider is one argument on the mount:
`transcription_backend=OpenAITranscriptionBackend()`.

This one maps the clip's **byte length** onto a fixed list of phrases the board
already answers. That keeps it a function of the audio rather than of a counter: the
same recording always transcribes the same way, nothing is held between requests, and
every test stays independent of the order it ran in. A dictated sentence is an
ordinary one from there — it reaches the same approval gate a typed one does.

### Asking a question is a tool call, not an interrupt

`askUser` offers the agent the component's built-in `ask_user`: the browser runs it,
renders a card, and returns the answer as that call's result. Nothing is configured
server-side and no interrupt is involved — unlike a gated write, where the call is
*deferred* and answered through `resume`. Both look like "the run paused" from the
outside, and only one of them has anything waiting on the server.

Two things this gallery does with it are worth copying. The options are the slots the
**page** reported, so the user is offered what exists rather than a list the backend
guessed at; and the free-text answer goes through the same matcher as the original
request, which is what makes `allow_custom` more than decoration — type a slot the
card never offered and it still resolves. The trigger is *ambiguity*, not a missing
word: "move standup to Friday" names four possible slots, and picking one silently is
the behaviour the question replaced.

### A resumed run is a new run seeded from a snapshot

Not a stream you rejoin. The ↺ panel lists runs the server says have a snapshot; type
the next turn, pick *Resume* or *Fork*, and the component posts **only that turn** to
`resume/<id>/` or `fork/<id>/` — the prior history comes from the snapshot, so sending it
again would duplicate it. Both start a new run with a fresh id and `parent_run_id`
pointing back, so neither spends the snapshot it came from.

They differ in the conversation the run lands in. *Resume* continues the one on screen,
so only its newest run offers it. *Fork* opens a new conversation from the run you
picked, and the one it came from keeps every turn.

**A run's log holds a copy of its conversation.** Every mount with a `run_store=` keeps one
for each run, and deleting the thread does not delete it. A project schedules
`manage.py agent_store_prune_run_logs`; the gallery has no schedule for it.

Neither resume nor fork is a reconnect. The board's chat sets `data-detach-runs`, so the server finishes a run
whose connection dropped, and the chat draws it at its next check. The `?agent=mcp` chat does
not set it, and there a dropped run is lost until somebody resumes it.

### The run list is readable, and has one rough edge left

Each row leads with **the prompt that run answered**, from the index's `preview`
field, with the time beside it — so the runs of one conversation read apart, a resumed
or forked one included, rather than as a list of timestamps. A run continued past a
tool approval posts no new prompt, so it keeps the question it is still answering.
Rows arrive newest first.

The edge: two runs that answered the *same sentence* still read alike, because the
words are the row's identity and those words are identical. Recorded as a finding
against the component.

**If you build your own panel over a `StepStore` rather than over this endpoint,
sort it yourself.** The store answers **oldest first** — that is the harness
protocol's documented order, so callers can take the most recent with `[-1]` — and
newest-first is this endpoint's presentation choice, not the store's.

### An error after the first byte of a stream is an event, not a status code

The run endpoint sends `RUN_STARTED` immediately, which commits the response at
`200`. Everything that can go wrong afterwards — a colliding run id, a model failure
— arrives as `RUN_ERROR` in the stream. A client that checks only `response.ok` will
call those runs successful.

## Conventions across the apps

Each app is expected to:

- install the published `@artooi/agents-web-components`, not a local build;
- proxy `/api` and `/agent` to `127.0.0.1:8000` from its own dev server, so the
  browser sees one origin and CORS stays out of the demo;
- send the demo token in the `Authorization` header, both from its own API calls
  and through the element's `headers`;
- register the same page map, route map and page state, so the agent behaves
  identically no matter which app it is looking at;
- document that framework's custom-element gotcha in its own README.

## Not a package

These are runnable apps, not something you install. The gate is that each one
builds, type-checks and boots against the backend, and that the agent can perform
every interaction in the table. The backend carries a small test suite that drives
the agent endpoint the way a client does; run it with `cd backend && uv run pytest`.

## License

MIT, the same as the packages it demonstrates — see [LICENSE](LICENSE). Copy what
is useful: that is the point of the repo, and the reason it carries a license at
all rather than being readable but unusable.
