from __future__ import annotations

from django_ag_ui import (
    AGUIServer,
    DrawnSurfaces,
    RunContextConfig,
    SkillRegistry,
    build_ag_ui_config,
)
from django_ag_ui.connectors import ConnectorMount
from django_spec_agents import (
    ApprovalReviewerConfig,
    ReviewedApprovals,
    ToolGuardConfig,
)
from django_spec_agents.contrib.store.default_attachment_store import (
    DefaultAttachmentStore,
)
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.policy.audit.logging_audit_logger import LoggingAuditLogger
from django_spec_agents.spec_tools import SpecToolset

from agent.board_catalog import BOARD_CATALOG
from agent.child_sessions import (
    child_sessions,
    drain,
    inbound_queue,
    named_agent_work,
    run_store,
    runner,
)
from agent.conversations import conversation_store, conversations
from agent.delegation import delegation
from agent.guide_sets import BOARD_CLIENT_TOOLS
from agent.guide_sets import load as load_guides
from agent.impersonation import answers_as_it_was_asked, board_deps, signed_in_user
from agent.model import build_demo_model, build_reviewer_model, build_widget_compiler_model
from agent.people import people
from agent.skill_writes import own_skill_writes
from agent.staff_reads import staff_reads
from agent.tools import registry as tool_registry
from agent.transcribe import ScriptedTranscriptionBackend
from agent.widgets import widget_mount
from board.models import Routine, Skill, WorkItem
from connectors.models import Connector
from connectors.oauth_flow import McpOAuthFlow
from connectors.store import FernetCredentialStore
from board.specs import descriptions as spec_descriptions
from board.specs import registry as spec_registry

# Behaviour only: how to work the page is in `agent/guides/board/`, offered per view.
INSTRUCTIONS = """
You run a scheduling board for the user. The board is the source of truth, so act on
what it holds rather than on what you remember. Say what changed, in one sentence.
""".strip()

skills = SkillRegistry()
# No prompt text: the client sends the bare token and the agent decides what it
# means, so nothing internal is published to anyone who can reach the catalog.
skills.add("tidy-week", title="Tidy up my week", chip=True)
skills.add("what-is-on", title="What is on the board?", chip=True)
# The other kind, and the trade is the point. This one publishes its wording --
# the catalog is a plain GET, so anyone who can reach it reads the prompt -- and
# buys something a server-resolved skill cannot have: a `{day}` the *page* fills
# in. The server does not know which day the user is looking at, and the browser
# does.
#
# `{day}` is deliberately not always fillable. The apps supply it only in the day
# view, so in the week view the component refuses to send and says which value is
# missing, rather than sending a question with a hole in it. Switching views is
# the fix, which makes the guard something a reader can drive rather than read
# about.
skills.add(
    "plan-day",
    title="What is on this day?",
    prompt="What is on {day}?",
    description="Reads the day the board is showing.",
    send_immediately=True,
    chip=True,
)


board_tools = SpecToolset(spec_registry, descriptions=spec_descriptions)

agent = AGUIServer(
    tool_registry,
    id="board",
    name="Board assistant",
    description="Books, moves and reads events on the scheduling board.",
    model=build_demo_model(),
    instructions=INSTRUCTIONS,
    # The board's operations, declared once in board/specs.py, reaching the
    # agent as tools with no MCP hop in the path.
    # Pre-built so each tool carries its description: a registry source would
    # reach the model with none.
    service_specs=board_tools,
    # A sub-agent, the planner, which this agent can hand a question to. The
    # wrapper is what makes the hand-off visible: see `agent/delegation.py`.
    #
    # And a second model that may answer an approval card in the person's place.
    # The guard below still defers every gated write; the reviewer is asked one
    # yes/no question about each call it is named for, and a `no` runs the call
    # in the same run, marked `reviewer:<model>` on its result, which the tool
    # card draws as "approved by a reviewer model". A `yes`, an `unsure` or a
    # failed review leaves the card up exactly as before. It never denies.
    #
    # It is named for `create_event` only, and its question separates the two
    # kinds of booking: a card in the backlog takes nothing from anyone and is
    # one drag from gone, so the reviewer clears it, while a booking on the week
    # takes a slot and still waits for the person. Moves are not named, so they
    # always ask; a reorder is not gated at all (below). The mount takes it as a
    # capability because the transport does not forward `approval_reviewer` into
    # the agent config, and the capability orders itself before the handler that
    # raises the card.
    #
    # Beside the inline hand-off, a durable one: `start_session` opens a whole thread on the
    # MCP agent, or on this one, which runs headless and reports into this thread's inbox when
    # it settles; the report wakes this thread, and `drain` hands it to the model. The tool
    # result names the child's thread, which is what the card links to after a reload.
    #
    # And the admin agent's `query_model`, for staff and their own events alone: see
    # `agent/staff_reads.py`.
    #
    # And `delegate_to`, for an agent the message mentions: the task becomes a `WorkItem`,
    # which `make worker` runs in a thread of its own as that agent on the person's behalf.
    # `work_items` is how this mount knows such a thread: with no chain kept on it, as before the
    # worker starts or once it is deleted, a run there is refused, never done as the person alone.
    toolsets=[child_sessions(), staff_reads(), named_agent_work()],
    work_items=WorkItem,
    inbound_queue=inbound_queue,
    child_threads=runner,
    capabilities=[
        delegation(),
        drain("board"),
        own_skill_writes(),
        ReviewedApprovals(
            ApprovalReviewerConfig(
                model=build_reviewer_model(),
                question=(
                    "Does this booking take a time slot on the week, rather than only "
                    "adding a card to the backlog?"
                ),
                tools=["create_event"],
            )
        ),
    ],
    skills=skills,
    # Guides: the page's mechanics, each offered on the views it names and when the run has
    # the tools it names, the route ones loaded on their own. `check_guides()` is registered
    # in `agent/guide_sets.py`; the browser's tools are declared because the server cannot
    # see them.
    guides=load_guides("board"),
    guide_client_tools=BOARD_CLIENT_TOOLS,
    # Stored skills: the catalog adds each caller's, every run is offered them, the agent
    # gets the authoring tools, and `skills/editor/` lets the page write them. Who may
    # write where is `board/skill_policy.py`; the mount reserves the registry's names.
    skill_policy=Skill.skill_policy(),
    skill_editor=True,
    skill_authoring=True,
    # Routines: `routines/` lets the page list, write, pause and fire the caller's
    # routines on this mount, and each firing's thread names its routine in `threads/`.
    # The model, its policy and its queue are `board/`; `make routines` fires them.
    # Authoring lets the agent list, write and pause the caller's own under the same policy:
    # every write waits on a card, and a routine's own firing is never offered the tools.
    routine_model=Routine,
    routine_authoring=True,
    # Connectors: remote MCP servers a member adds for themself and an admin for the
    # whole organisation, with the panel's editor, the read-only list members see,
    # and sign-in over OAuth. The model, the policy, the Fernet store and the flow
    # are `connectors/`; `manage.py run_oauth_mcp` serves a server to connect to.
    #
    # `views=True` shows a connector tool's MCP Apps view, read through the connector
    # as the caller and named above its frame; `manage.py run_rooms_mcp` serves one.
    # The apps register MCP Apps with a proxy on another origin, without which the
    # component keeps a connector's view withheld whatever this says.
    connectors=ConnectorMount(
        policy=Connector.connector_policy(),
        store=FernetCredentialStore(),
        flow=McpOAuthFlow(),
        views=True,
    ),
    connector_editor=True,
    # The mount's own part of the table: `agent/conversations.py`.
    conversation_store=conversation_store,
    # Mentions: `@` finds a person or an agent and `#` one of the caller's own conversations, served at
    # `mentions/`, which `data-mentions-url` in the apps points at. A message carries ids, each
    # looked up again in every run, `#` as the run's user and `@` as the customer viewed as, if
    # any, so a forged one tells the agent nothing.
    # The agent gets a short text and the id; `read_conversation` reads what was said.
    mentions=[people, conversations],
    # A surface is pushed beside the conversation rather than stored in it, so a reopened
    # thread would say "drawn above" under nothing. This puts each one back from the
    # caller's own stored runs, a forked thread's from before the fork included. It takes
    # the same store as `step_store` below, which is where a widget's save looks too.
    thread_activity_source=DrawnSurfaces(DefaultStepStore),
    # Saved widgets: `widgets/` keeps a drawn surface outside the chat, refreshes it by
    # replaying its reads as whoever looks, and runs its button. It reads the surface back
    # from `step_store` below, never from what the browser sends. `agent/widgets.py` binds the
    # button itself, so no model is asked what it does, and every click still asks the person.
    # Who may see and share a widget is `board/widget_policy.py`.
    widgets=widget_mount(str(board_tools.id)),
    # Uploads. One argument turns on three things at once: the composer grows a
    # clip, `attachments/` is mounted beside the run endpoint, and the agent gains
    # a per-request `read_attachment` tool scoped to the acting user.
    #
    # What travels on the wire is a *ref* -- an id, a name, a type and a size --
    # so the bytes go up once, out of band, and every later turn resends four
    # short fields instead of a base64 file. The model is told a file exists
    # through the manifest the server derives from those refs, and it reaches the
    # content by asking, server-side, for the id.
    #
    # The frontends still have to point at it: without `data-attachments-url` the
    # endpoint exists and the composer has no clip. That is the seam a host can
    # replace wholesale (`uploadHandler`) to upload straight to S3 instead.
    attachment_store=DefaultAttachmentStore(),
    # Step persistence, and the reason it is a *class* rather than an instance:
    # this argument is a `request -> StepStore` factory. The harness's store
    # protocol carries no request, so the store binds one and is built fresh per
    # run -- which is also what makes every row owner-scoped without any tool
    # knowing about owners.
    #
    # A conversation store records what was said. This records how a run got
    # there: an append-only event log, a snapshot at each provider-valid
    # boundary, and a ledger of which tool calls started and which finished. That
    # last one is the part no message history can answer -- a run that died
    # mid-tool leaves a `started` row with no terminal record, which is the
    # signal that a side effect may or may not have landed.
    #
    # Mounting it adds `runs/`, `resume/<id>/` and `fork/<id>/`, which is what
    # `data-runs-url` in the apps points at. Both seed a *new* run from a saved
    # snapshot. The chat sends a resume under the conversation on screen, and a
    # fork under a new one, so the first keeps every turn.
    step_store=DefaultStepStore,
    # Runs outlive their connection. With a store the mount claims each thread for
    # one run at a time (a second start is a 409 naming it), logs the run's events,
    # and serves `threads/<id>/events/` and `cancel/`, which is what lets a client
    # that asked to detach come back to a run still going. A browser opts in per
    # run (`data-detach-runs`); a run that did not ask is still cancelled when its
    # client leaves. The same store is what a headless run records into.
    run_store=run_store,
    # Voice input, and the last of the gallery's offline stand-ins. Setting this
    # mounts `transcribe/` and turns the composer's mic on; leaving it unset is why
    # the mic does not exist at all rather than existing and failing -- the same
    # shape as the clip and the checkpoint control.
    #
    # A real deployment passes `OpenAITranscriptionBackend()` and nothing else
    # changes. This one is scripted for the same reason the model is: no provider,
    # no key, and CI can drive it.
    transcription_backend=ScriptedTranscriptionBackend(),
    # Where a failure's own words go, now that they no longer go to the browser.
    #
    # ``RUN_ERROR`` carries a fixed sentence unless ``TOOL_FAILURE`` opts into
    # detail, because pydantic-ai builds the message as ``str(error)`` and an
    # exception's words are written for an operator -- an ORM error carrying SQL,
    # an ``OSError`` carrying a server path. That redaction is right, and it is
    # only half a mechanism: the default ``audit_logger`` is a null one, so
    # leaving this unset redacts the message to the client *and drops it*, and a
    # refusal reaches nobody at all.
    #
    # A real deployment writes these somewhere queryable. This one writes them to
    # ``logging``, which is the smallest thing that is still honest.
    audit_logger=LoggingAuditLogger(),
    # Token in a header, so no ambient cookie authority is involved and CSRF
    # does not apply. A cookie-authenticated deployment must instead pass
    # `csrf_exempt=False` and send the CSRF token from the client.
    #
    # A connector's sign-in popup and its OAuth callback are browser navigations,
    # which carry no header: on those two GET routes alone the session's user
    # stands in (`/demo-login/?as=` gives one). Every write still needs the token.
    get_user=signed_in_user,
    # A staff member viewing as a customer: the board's tools answer as the customer, while
    # the thread, the skills, the routines and the widgets stay the staff member's.
    deps_factory=board_deps,
    # The deps are built again for the run that answers an approval card, so one raised
    # before the switch changed would be carried out on the other person's board.
    authorize=answers_as_it_was_asked,
    # Stated, because the skill and routines editors read an unstated value as `False`;
    # every other endpoint already resolved `None` to `True`.
    csrf_exempt=True,
    # The server-side half of confirmation, and it is a different mechanism from
    # the one the apps already show. `confirmPredicate` gates a *page action* in
    # the browser: the element asks before it dispatches, and the server never
    # hears about the refusal. This gates a *service tool* inside the agent loop:
    # the call is deferred rather than executed, the run finishes on an interrupt,
    # the component renders the approval card, and the loop resumes with the
    # answer. Nothing runs until it does, which is the difference that matters for
    # a write.
    #
    # A spec write reaching the agent through `SpecToolset` is gated already, by
    # the MCP annotations the toolset declares for it; the moves and bookings are
    # named anyway, so the policy reads here. A reorder is exempt: it takes
    # nothing from anyone, it is one drag from undone, and the page's own reorder
    # drag does not ask either, so the two paths agree.
    #
    # Per endpoint, not per project: this is `config=`, so the admin mount next
    # door keeps its own policy. `TOOL_GUARD` in settings would set the default
    # for both.
    config=build_ag_ui_config(
        tool_guard=ToolGuardConfig(
            enabled=True,
            require_approval=frozenset({"move_event", "create_event"}),
            exempt=frozenset({"reorder_event"}),
        ),
        # What the card actually asks. Without these the question is the call
        # spelled out -- `Approve create_event({"title": "Design sync", ...})?` --
        # which is accurate and not something to put in front of a person. A
        # registry tool would carry its own `confirm=`; a spec tool has no such
        # field, so the wording lives here, beside the policy that gates it.
        approval_prompts={
            "create_event": "Add this event to the board?",
            "move_event": "Move this event now? With no day, it goes back to the backlog.",
        },
        # A2UI surfaces: a page that posts a catalog is offered `render_a2ui`, which draws
        # from that catalog. The React app posts one; the others are not offered the tool.
        # A run with no page, a routine's or a child session's, draws from the copy held here.
        # It joins each such run's context, so it costs its size there, under `max_chars` below.
        a2ui_enabled=True,
        a2ui_catalog=BOARD_CATALOG,
        # A live save asks this model once for the recipe its refreshes follow; no refresh does.
        widget_compiler_model=build_widget_compiler_model(),
        # The catalog shares one ceiling with what else the page posts, and the page map,
        # which grows with the board, goes ahead of it: under the default a full week
        # would cut the catalog short for the model.
        run_context=RunContextConfig(
            client_context=True, attachment_manifest=True, max_chars=40_000
        ),
        # `RUN_FINISHED` carries the run's token usage, which the React app's
        # `show-usage` draws under each finished turn. Per endpoint like the rest:
        # the MCP mount and the admin keep the default and send none.
        include_usage=True,
        # A detached run needs a ceiling, or the mount refuses to let it outlive
        # its client: nothing else would ever stop one that hangs.
        run_timeout_seconds=300,
    ),
)
