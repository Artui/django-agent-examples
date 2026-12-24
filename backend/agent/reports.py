from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from django.http import HttpRequest
from django_spec_agents import ThreadRef, WakingInboundQueue
from django_spec_agents.headless.types.headless_runner import HeadlessRunner


@dataclass
class WorkReportingQueue(WakingInboundQueue):
    """Wakes the asking thread through the worker when a named agent reports. Its run ends with
    the worker's event loop, which would take a reply started there with it."""

    on_worker: HeadlessRunner = field(kw_only=True)

    async def enqueue(
        self,
        thread: ThreadRef,
        kind: Any,
        body: Any,
        *,
        request: HttpRequest,
        sender: ThreadRef | None = None,
    ) -> int:
        waking = self
        if sender is not None and await _is_work(sender.thread_id):
            waking = replace(self, runner=self.on_worker)
        return await super(WorkReportingQueue, waking).enqueue(
            thread, kind, body, request=request, sender=sender
        )


async def _is_work(thread_id: str) -> bool:
    from board.models import WorkItem

    return await WorkItem.objects.filter(thread_id=thread_id).aexists()
