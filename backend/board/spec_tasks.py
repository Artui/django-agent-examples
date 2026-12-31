from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from asgiref.sync import async_to_sync
from django.http import HttpRequest
from django_service_specs import SpecRegistry
from django_spec_agents import RunOutcome, ThreadRunStatus
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.routines import RoutineSweep
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from django_spec_agents.work_items import WorkQueue
from django_spec_agents.work_items.run_work_item import run_work_item
from django_spec_tasks import TaskBinding, enqueue, state_of
from django_spec_tasks.backends.django_tasks_backend import DjangoTasksBackend
from django_spec_tasks.models import SpecRun

from agent.child_sessions import CHILD_TIMEOUT, inbound_queue, run_store, runner
from board.models import Routine, WorkItem

# Each firing's deadline, and each work item's.
ROUTINE_TIMEOUT = 300.0
# A job also finishes the runs its own run started, and one may start as that run's time is up.
# The lease outlasts both and the writes after them, or a slow job loses its terminal write.
JOB_LEASE = timedelta(seconds=ROUTINE_TIMEOUT + CHILD_TIMEOUT + 60)

registry = SpecRegistry()
registry.register("run_routine", run_agent_spec(Routine, runner, timeout=ROUTINE_TIMEOUT))
# `queue` is where the asking thread is told of work refused or failed before its run could speak.
registry.register(
    "run_work_item",
    run_work_item(WorkItem, runner, timeout=ROUTINE_TIMEOUT, queue=inbound_queue),
)

routines = TaskBinding(
    name="routines",
    registry=registry,
    backend=DjangoTasksBackend(),
    lease=JOB_LEASE,
)

_LAPSED = {"ABANDONED", "AUTHORIZATION_LAPSED", "SPEC_UNAVAILABLE"}


class SpecTasksQueue:
    """The queue of routines and agents' work: each is a django-spec-tasks run on Django Tasks."""

    def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
        return enqueue(routines, spec_name, dict(params), actor=actor)

    def state(self, run_id: str) -> FiringState | None:
        state = state_of(routines, run_id)
        if state is None:
            return None
        if state in {"PENDING", "RUNNING"}:
            return FiringState.PENDING
        return FiringState.LAPSED if state in _LAPSED else FiringState.FINISHED

    def outcome(self, run_id: str) -> RunOutcome | None:
        # `state` answers `None` for a malformed id, which the query below would raise on.
        if self.state(run_id) is not FiringState.FINISHED:
            return None
        run = SpecRun.objects.filter(pk=run_id).first()
        if run is None:
            return None
        return RunOutcome(run.output["outcome"]) if run.state == "SUCCEEDED" else RunOutcome.ERROR


routine_sweep = RoutineSweep(queue=SpecTasksQueue(), spec_name="run_routine")
work_queue = WorkQueue(queue=SpecTasksQueue(), spec_name="run_work_item")


def thread_waits(thread_id: str, principal: Any) -> bool:
    """The run store is async and scoped by a request's owner, so one is built for the principal."""
    request = HttpRequest()
    request.user = principal
    state = async_to_sync(run_store.get)(thread_id, request=request)
    return state is not None and state.status == ThreadRunStatus.WAITING
