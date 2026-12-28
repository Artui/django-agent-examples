from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db.utils import ConnectionHandler


def test_a_read_then_write_transaction_survives_a_second_writer(
    tmp_path: Path, django_db_blocker: Any
) -> None:
    connections = ConnectionHandler(
        {"default": {**settings.DATABASES["default"], "NAME": tmp_path / "locks.sqlite3"}}
    )
    wrote = threading.Event()
    failed: list[Exception] = []

    def run(sql: str) -> None:
        with connections["default"].cursor() as cursor:
            cursor.execute(sql)

    def begin() -> None:
        connections["default"].set_autocommit(
            False, force_begin_transaction_with_broken_autocommit=True
        )

    def second_writer() -> None:
        try:
            begin()
            run("INSERT INTO note VALUES (2)")
            wrote.set()
            connections["default"].commit()
        except Exception as error:
            failed.append(error)
        finally:
            connections["default"].close()

    with django_db_blocker.unblock():
        run("CREATE TABLE note (number integer)")
        other = threading.Thread(target=second_writer)
        try:
            begin()
            run("SELECT * FROM note")
            other.start()
            # Times out when the second writer has to wait, as it should.
            wrote.wait(timeout=1)
            run("INSERT INTO note VALUES (1)")
            connections["default"].commit()
        finally:
            connections["default"].close()
            other.join()

    assert failed == []
