from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from board.models import Routine

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = ("board", "0005_event_change")


@pytest.fixture
def old_schema() -> Iterator[Any]:
    """The apps as they were when a routine had a `principal`; the schema is put back after."""
    executor = MigrationExecutor(connection)
    latest = [key for key in executor.loader.graph.leaf_nodes() if key[0] == "board"]
    executor.migrate([BEFORE])
    yield executor.loader.project_state([BEFORE]).apps
    MigrationExecutor(connection).migrate(latest)


def test_a_migrated_routine_still_runs_as_whom_it_ran_as(old_schema: Any) -> None:
    users = get_user_model().objects
    ana, ben = users.create(username="ana"), users.create(username="ben")
    company = old_schema.get_model("board", "Organisation").objects.create(name="Demo Co")
    for name, runs_as, written_by in (("Hers", ana, ana), ("His", ben, ana)):
        old_schema.get_model("board", "Routine").objects.create(
            organisation=company,
            name=name,
            agent_id="board",
            prompt="Book a review",
            schedule={"kind": "weekly", "weekdays": [0], "at": "08:00"},
            timezone="Europe/London",
            principal_id=runs_as.pk,
            created_by_id=written_by.pk,
        )

    executor = MigrationExecutor(connection)
    executor.migrate([key for key in executor.loader.graph.leaf_nodes() if key[0] == "board"])

    kept = {one.name: (one.requester, one.actor) for one in Routine.objects.all()}
    assert kept == {"Hers": (ana, ""), "His": (ben, "")}
