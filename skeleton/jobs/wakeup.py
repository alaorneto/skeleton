"""Wake an idle worker when a job is enqueued (#1223): ``NOTIFY`` without data, ``LISTEN`` in the worker.

The notice carries nothing: no job, organization or person. It only says "look at the queue";
what runs is still decided by ``claim``. PostgreSQL delivers it when the transaction of the
enqueue commits, so a rolled back enqueue wakes nobody. The worker's periodic look at the
queue stays as the safety net: a job due in the future, a lost notice, a transaction pooler.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from django.db import connections

CHANNEL = "skeleton_jobs"
# After a failure, the listening connection is tried again at most this often.
RECONNECT_EVERY_S = 15.0

logger = logging.getLogger("skeleton.jobs")


def notify(using: str = "default") -> None:
    """Tell the listening workers, at commit, that the queue has a job to look at."""
    connection = connections[using]
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_notify(%s, '')", [CHANNEL])


def listening_supported(using: str = "default") -> bool:
    """``LISTEN`` needs a session of its own: not behind a transaction pooler (#676)."""
    connection = connections[using]
    return connection.vendor == "postgresql" and not connection.settings_dict.get("DISABLE_SERVER_SIDE_CURSORS")


class Listener:
    """The worker's own connection in autocommit, listening to the channel.

    ``wait`` returns as soon as a notice arrives, or after the time limit. Without the
    connection (transaction pooler, connection lost, server restarting) it only sleeps: the
    worker goes on with the periodic look at the queue and tries to listen again later.
    """

    def __init__(self, using: str = "default") -> None:
        self.using = using
        self.enabled = listening_supported(using)
        self._connection: Any = None
        self._retry_at = 0.0

    @property
    def listening(self) -> bool:
        return self._connection is not None

    def open(self) -> bool:
        """Start listening now, so a job enqueued from here on is never missed by ``wait``."""
        if not self.enabled or self._connection is not None:
            return self._connection is not None
        if time.monotonic() < self._retry_at:
            return False
        raw = None
        try:
            wrapper = connections[self.using]
            raw = wrapper.get_new_connection(wrapper.get_connection_params())
            raw.autocommit = True
            raw.execute(f"LISTEN {CHANNEL}")
        except Exception as error:  # noqa: BLE001 - any failure means "poll instead", never a dead worker
            self._failed(error, raw)
            return False
        self._connection = raw
        return True

    def wait(self, seconds: float) -> bool:
        """Wait up to ``seconds`` for a notice; True when one arrived."""
        if seconds <= 0:
            return False
        if not self.open():
            time.sleep(seconds)
            return False
        connection = self._connection
        try:
            woke = any(True for _ in connection.notifies(timeout=seconds, stop_after=1))
            if woke:  # Several enqueues are one reason to look: drain what else is waiting.
                for _ in connection.notifies(timeout=0):
                    pass
            return woke
        except Exception as error:  # noqa: BLE001 - see open()
            self._failed(error, connection)
            return False

    def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: BLE001, S110 - closing a broken connection
                pass

    def _failed(self, error: BaseException, connection: Any) -> None:
        self._connection = None
        self._retry_at = time.monotonic() + RECONNECT_EVERY_S
        if connection is not None:
            try:
                connection.close()
            except Exception:  # noqa: BLE001, S110 - closing a broken connection
                pass
        # Only the class of the error: a connection error message may carry the address.
        logger.warning("job.wakeup_unavailable", extra={"error_class": type(error).__name__[:200]})
