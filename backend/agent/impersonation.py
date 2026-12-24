from __future__ import annotations

from typing import Any

from ag_ui.core import RunAgentInput
from asgiref.sync import async_to_sync
from django.http import HttpRequest
from django_service_specs import Impersonating
from django_spec_agents import AgentDeps
from pydantic_ai.ui.ag_ui import AGUIAdapter

from agent.auth import token_or_sign_in_session_user
from agent.child_sessions import run_store
from support.models import RunSubject
from support.principal import runs_as

# The mount's routes that start a run, and so the ones an approval is answered on.
_RUN_ROUTES = frozenset({"endpoint", "resume", "fork"})


def signed_in_user(request: HttpRequest) -> Any:
    """Also resolves the switch: the deps are built on the event loop, where a query raises."""
    user = token_or_sign_in_session_user(request)
    request.runs_as = runs_as(user)
    return user


def request_principal(request: HttpRequest) -> Any:
    """Whom a read outside the agent's tools runs as: the customer while the switch is on."""
    return getattr(request, "runs_as", None) or request.user


def board_deps(request: HttpRequest) -> AgentDeps:
    """A headless run, a routine's for one, passes no sign-in, so it runs as its own person."""
    principal = getattr(request, "runs_as", None)
    impersonated = isinstance(principal, Impersonating)
    return AgentDeps(
        user=request.user,
        principal=principal if impersonated else None,
        ip_address=request.META.get("REMOTE_ADDR"),
        call_context={"request": _with_its_user_kept(request) if impersonated else request},
    )


def _with_its_user_kept(request: HttpRequest) -> HttpRequest:
    """A DRF check or presenter writes the subject onto the request, whose thread is the actor's."""

    def kept(value: Any) -> property:
        return property(lambda self: value, lambda self, replaced: None)

    own = {name: getattr(request, name) for name in ("user", "auser") if hasattr(request, name)}
    names = {name: kept(value) for name, value in own.items()}
    copied = object.__new__(type("ActorsRequest", (type(request),), names))
    copied.__dict__.update(request.__dict__)
    return copied


def answers_as_it_was_asked(request: HttpRequest) -> bool:
    """Refuses an approval, or a run id sent again, that would now act for somebody else."""
    match = request.resolver_match
    if request.method != "POST" or match is None or match.url_name not in _RUN_ROUTES:
        return True
    try:
        run = AGUIAdapter.build_run_input(request.body)
    except ValueError:
        return True
    principal = request.runs_as
    impersonated = isinstance(principal, Impersonating)
    subject = principal.subject if impersonated else request.user
    if run.resume and not _still_asked_of(request, run, subject):
        return False
    if not impersonated and not request.user.is_staff:
        return True
    kept, _ = RunSubject.objects.get_or_create(
        actor=request.user, run_id=run.run_id, defaults={"subject": subject}
    )
    return kept.subject_id == subject.pk


def _still_asked_of(request: HttpRequest, run: RunAgentInput, subject: Any) -> bool:
    """Whether each card is one the thread waits on now, from a run that acted for `subject`."""
    actor = request.user
    runs = RunSubject.objects.filter(actor_id=actor.pk)
    if subject.pk == actor.pk and not runs.exclude(subject_id=actor.pk).exists():
        return True
    state = async_to_sync(run_store.get)(run.thread_id, request=request)
    if state is None:
        return False
    asked_of = runs.filter(run_id=state.last_run_id).values_list("subject", flat=True).first()
    waiting = {f"int-{call.tool_call_id}" for call in state.waiting}
    answered = {entry.interrupt_id for entry in run.resume or ()}
    return (asked_of or actor.pk) == subject.pk and answered <= waiting
