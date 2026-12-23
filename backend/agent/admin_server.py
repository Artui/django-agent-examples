from __future__ import annotations

from django_admin_agent import AdminAgentServer
from django_spec_agents import ScopedConversationStore
from django_spec_agents.contrib.store.default_conversation_store import (
    DefaultConversationStore,
)
from django_spec_agents.policy.audit.logging_audit_logger import LoggingAuditLogger

from agent import guide_sets
from agent.delegation import delegation
from agent.model import build_demo_model

# Behaviour only: how to work an admin page is django-admin-agent's bundled guides.
INSTRUCTIONS = """
You operate a Django admin on the user's behalf. Say what changed, in one sentence.
""".strip()

agent = AdminAgentServer(
    id="admin",
    name="Admin assistant",
    description="Works the Django admin for staff: changelists, records, bulk edits.",
    model=build_demo_model(),
    instructions=INSTRUCTIONS,
    # The same planner the board mount delegates to, in a capability of its own.
    # Here the sidebar draws the hand-off, and the planner's answer reads the
    # same table the changelist shows.
    capabilities=[delegation()],
    # The admin pages' mechanics are the package's own guides (`admin-changelist`,
    # `admin-change-form`), on the routes the sidebar's route map names; this passes
    # them back only to apply `GALLERY_GUIDES`.
    **guide_sets.admin(),
    # One table, one person, two agents: the demo user is staff here and holds
    # the board mount's token there, and a store keys a thread by owner and id.
    # Unscoped, the sidebar's drawer listed the board's conversations and
    # opening one continued it under this agent's tools and principal, which
    # owner scoping cannot catch because the owner is the same. The partition is
    # a thread-id prefix, so it needs no migration; it is opt-in because a
    # transport scoping by itself would orphan a single-mount project's history.
    conversation_store=ScopedConversationStore(DefaultConversationStore(), scope="admin"),
    # The admin authenticates with a session cookie, so CSRF applies. The sidebar
    # sends the token; without this the endpoint would let any third-party page
    # drive the admin as the logged-in staff user.
    csrf_exempt=False,
    # The same reason the board mount sets one, and the same consequence for
    # leaving it unset: ``RUN_ERROR`` is redacted to a fixed sentence because an
    # exception's words are written for an operator, and the default
    # ``audit_logger`` is a null one -- so a mount that configures neither
    # redacts the failure to the browser and then drops it, and the reason
    # reaches nobody. This mount had that gap while the board mount documented
    # it two files away.
    audit_logger=LoggingAuditLogger(),
)
