"""Wake an idle worker when a job is enqueued (#1223): ``NOTIFY`` without data, ``LISTEN`` in the worker.

The notice carries nothing: no job, organization or person. It only says "look at the queue";
what runs is still decided by ``claim``. PostgreSQL delivers it when the transaction of the
enqueue commits, so a rolled back enqueue wakes nobody. The worker's periodic look at the
queue stays as the safety net: a job due in the future, a lost notice, a transaction pooler.
"""

from __future__ import annotations

import logging
import select
import socket
import time
from collections.abc import Callable
from contextlib import suppress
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

    def __init__(
        self,
        using: str = "default",
        *,
        wake_socket: socket.socket | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> None:
        self.using = using
        self.enabled = listening_supported(using)
        self._connection: Any = None
        self._retry_at = 0.0
        self._wake_socket = wake_socket
        self._should_stop = should_stop

    @property
    def listening(self) -> bool:
        return self._connection is not None

    def _stopped(self) -> bool:
        return bool(self._should_stop and self._should_stop())

    def _drain_wake(self) -> None:
        if self._wake_socket is None:
            return
        with suppress(OSError):
            self._wake_socket.recv(1024)

    def sleep(self, seconds: float) -> None:
        """Sleep up to ``seconds``, returning at once when the wake socket fires (#1293)."""
        if seconds <= 0 or self._stopped():
            return
        if self._wake_socket is None:
            time.sleep(seconds)
            return
        deadline = time.monotonic() + seconds
        while not self._stopped():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            try:
                ready, _, _ = select.select([self._wake_socket], [], [], remaining)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                return
            if not ready:
                return
            self._drain_wake()

    @staticmethod
    def _drain_notifies(connection: Any) -> bool:
        woke = any(True for _ in connection.notifies(timeout=0, stop_after=1))
        if woke:  # Several enqueues are one reason to look: drain what else is waiting.
            for _ in connection.notifies(timeout=0):
                pass
        return woke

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
        if seconds <= 0 or self._stopped():
            return False
        if not self.open():
            self.sleep(seconds)
            return False
        connection = self._connection
        try:
            if self._wake_socket is None:
                woke = any(True for _ in connection.notifies(timeout=seconds, stop_after=1))
                if woke:  # Several enqueues are one reason to look: drain what else is waiting.
                    for _ in connection.notifies(timeout=0):
                        pass
                return woke
            if self._drain_notifies(connection):
                return True
            deadline = time.monotonic() + seconds
            while not self._stopped():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                try:
                    ready, _, _ = select.select([connection.fileno(), self._wake_socket], [], [], remaining)
                except InterruptedError:
                    continue
                if not ready:
                    return False
                if self._wake_socket in ready:
                    self._drain_wake()
                    if self._stopped():
                        return False
                if connection.fileno() in ready and self._drain_notifies(connection):
                    return True
            return False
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
