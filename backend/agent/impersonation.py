from __future__ import annotations

from typing import Any

from asgiref.sync import async_to_sync
from django.http import HttpRequest
from django_service_specs import Impersonating
from django_spec_agents import AgentDeps
from pydantic_ai.ui.ag_ui import AGUIAdapter

from agent.auth import token_or_sign_in_session_user
from agent.child_sessions import run_store
from support.models import ImpersonatedRun
from support.principal import runs_as

# The mount's routes that start a run, and so the ones an approval is answered on.
_RUN_ROUTES = frozenset({"endpoint", "resume", "fork"})


def signed_in_user(request: HttpRequest) -> Any:
    """Also resolves the switch: the deps are built on the event loop, where a query raises."""
    user = token_or_sign_in_session_user(request)
    request.runs_as = runs_as(user)
    return user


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
    """Refuses an approval given after the switch changed: it would write to the other board."""
    match = request.resolver_match
    if request.method != "POST" or match is None or match.url_name not in _RUN_ROUTES:
        return True
    try:
        run = AGUIAdapter.build_run_input(request.body)
    except ValueError:
        return True
    principal = request.runs_as
    subject = principal.subject if isinstance(principal, Impersonating) else None
    if run.resume and _asked_as(request, run.thread_id) != getattr(subject, "pk", None):
        return False
    if subject is not None:
        ImpersonatedRun.objects.get_or_create(
            actor=request.user, run_id=run.run_id, defaults={"subject": subject}
        )
    return True


def _asked_as(request: HttpRequest, thread_id: str) -> Any:
    """The subject of the thread's last run, the one its cards are from; None for the user's own."""
    state = async_to_sync(run_store.get)(thread_id, request=request)
    asked = ImpersonatedRun.objects.filter(
        actor=request.user, run_id=None if state is None else state.last_run_id
    )
    return asked.values_list("subject", flat=True).first()
