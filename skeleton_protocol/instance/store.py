"""The instance SQLite: configuration and setup state only, never application data.

Plain ``sqlite3`` from the standard library, not a ``DATABASES`` alias and without Django
migrations: the settings read it before Django exists. Secrets are stored as Fernet tokens;
the change log records which key changed and from where, never the value. Version 3 (#674)
drops the table of the administrative maintenance mode, which left the application: maintenance
is done in the infrastructure (proxy, Coolify).
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_VERSION = 3
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS setting ("
    " key TEXT PRIMARY KEY, value TEXT NOT NULL, secret INTEGER NOT NULL CHECK (secret IN (0, 1)),"
    " updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS setup_state (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS setup_token ("
    " token_hash TEXT PRIMARY KEY, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, used_at TEXT)",
    "CREATE TABLE IF NOT EXISTS change_log ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT NOT NULL, action TEXT NOT NULL,"
    " source TEXT NOT NULL, changed_at TEXT NOT NULL)",
    # The revision of the replicated configuration this copy holds (#1528). Additive and optional: an
    # older release ignores it, so the version stays the same.
    "CREATE TABLE IF NOT EXISTS replica (id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL)",
    # Version 3 (#674): the administrative maintenance table of version 2 (#446) is gone.
    "DROP TABLE IF EXISTS maintenance",
)


class InstanceStoreError(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


class InstanceStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.is_file()

    def _connect(self, *, create: bool) -> sqlite3.Connection:
        if not self.exists():
            if not create:
                raise InstanceStoreError(f"Armazém da instância ausente em {self.path}.")
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                os.close(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            except FileExistsError:
                pass
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=5.0)
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def initialize(self) -> None:
        with closing(self._connect(create=True)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            for statement in _SCHEMA:
                connection.execute(statement)
            current = connection.execute("SELECT max(version) FROM schema_version").fetchone()[0]
            if current is None:
                connection.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
            elif current < SCHEMA_VERSION:
                # Upgrades are additive (CREATE TABLE IF NOT EXISTS above), except the drop of version 3:
                # only the number moves.
                connection.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))
            connection.execute("COMMIT")

    def schema_version(self) -> int | None:
        if not self.exists():
            return None
        with closing(self._connect(create=False)) as connection:
            try:
                row = connection.execute("SELECT max(version) FROM schema_version").fetchone()
            except sqlite3.OperationalError:
                return None
        return row[0]

    def reencrypt_secrets(self, convert: Callable[[str], str], *, source: str) -> int:
        """Rewrite every secret value with ``convert`` in one transaction; logs the action, never a value (#342)."""
        if not self.exists():
            return 0
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                rows = connection.execute("SELECT key, value FROM setting WHERE secret = 1").fetchall()
                for key, value in rows:
                    connection.execute(
                        "UPDATE setting SET value = ?, updated_at = ? WHERE key = ?", (convert(value), _now(), key)
                    )
                connection.execute(
                    "INSERT INTO change_log (key, action, source, changed_at) VALUES (?, ?, ?, ?)",
                    ("*", "rotate-key", source, _now()),
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return len(rows)

    def settings(self) -> dict[str, tuple[str, bool]]:
        """Stored ``key -> (value, secret)``; secret values are still encrypted tokens."""
        if not self.exists():
            return {}
        with closing(self._connect(create=False)) as connection:
            try:
                rows = connection.execute("SELECT key, value, secret FROM setting").fetchall()
            except sqlite3.OperationalError as exc:
                raise InstanceStoreError(f"Armazém da instância ilegível em {self.path}.") from exc
        return {key: (value, bool(secret)) for key, value, secret in rows}

    def put(self, key: str, value: str, *, secret: bool, source: str, only_new: bool = False) -> bool:
        """Store a setting; with ``only_new`` (#1544) an existing one stays and False is returned."""
        self.initialize()
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existed = connection.execute("SELECT 1 FROM setting WHERE key = ?", (key,)).fetchone()
            if existed and only_new:
                connection.execute("ROLLBACK")
                return False
            connection.execute(
                "INSERT INTO setting (key, value, secret, updated_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value, secret = excluded.secret,"
                " updated_at = excluded.updated_at",
                (key, value, int(secret), _now()),
            )
            connection.execute(
                "INSERT INTO change_log (key, action, source, changed_at) VALUES (?, ?, ?, ?)",
                (key, "update" if existed else "create", source, _now()),
            )
            connection.execute("COMMIT")
        return True

    def delete(self, key: str, *, source: str) -> bool:
        if not self.exists():
            return False
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            removed = connection.execute("DELETE FROM setting WHERE key = ?", (key,)).rowcount
            if removed:
                connection.execute(
                    "INSERT INTO change_log (key, action, source, changed_at) VALUES (?, ?, ?, ?)",
                    (key, "delete", source, _now()),
                )
            connection.execute("COMMIT")
        return bool(removed)

    def replica_revision(self) -> int:
        """The revision this copy holds in ``replicated`` mode (#1528); 0 before the first one."""
        if not self.exists():
            return 0
        with closing(self._connect(create=False)) as connection:
            try:
                row = connection.execute("SELECT revision FROM replica WHERE id = 1").fetchone()
            except sqlite3.OperationalError:
                return 0
        return int(row[0]) if row else 0

    def replace_all(self, values: dict[str, tuple[str, bool]], *, revision: int, source: str) -> None:
        """Become the copy of ``revision``: every setting and its number in one transaction (#1528).

        A reader sees the previous copy or the new one, never a mix. The change log gets one row.
        """
        self.initialize()
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                moment = _now()
                connection.execute("DELETE FROM setting")
                connection.executemany(
                    "INSERT INTO setting (key, value, secret, updated_at) VALUES (?, ?, ?, ?)",
                    [(key, value, int(secret), moment) for key, (value, secret) in sorted(values.items())],
                )
                connection.execute(
                    "INSERT INTO replica (id, revision) VALUES (1, ?)"
                    " ON CONFLICT(id) DO UPDATE SET revision = excluded.revision",
                    (revision,),
                )
                connection.execute(
                    "INSERT INTO change_log (key, action, source, changed_at) VALUES (?, ?, ?, ?)",
                    ("*", f"revision-{revision}", source, moment),
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise

    def log_change(self, key: str, action: str, source: str) -> None:
        """A change-log row without any value (an export, #673)."""
        with closing(self._connect(create=False)) as connection:
            connection.execute(
                "INSERT INTO change_log (key, action, source, changed_at) VALUES (?, ?, ?, ?)",
                (key, action, source, _now()),
            )

    def changes(self) -> list[tuple[str, str, str, str]]:
        if not self.exists():
            return []
        with closing(self._connect(create=False)) as connection:
            return connection.execute("SELECT key, action, source, changed_at FROM change_log ORDER BY id").fetchall()

    def setup_state(self) -> dict[str, str]:
        if not self.exists():
            return {}
        with closing(self._connect(create=False)) as connection:
            try:
                return dict(connection.execute("SELECT key, value FROM setup_state").fetchall())
            except sqlite3.OperationalError as exc:
                if "no such table" in str(exc).lower():
                    return {}
                raise

    def put_setup_state(self, key: str, value: str) -> None:
        """Progress of the first-access setup (#146); never secrets or credentials."""
        self.initialize()
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO setup_state (key, value, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (key, value, _now()),
            )
            connection.execute("COMMIT")

    def add_setup_token(self, token_hash: str, *, now: datetime, expires_at: datetime) -> bool:
        """Insert a token only when no unused, unexpired one exists (one transaction): True if added.

        Several workers starting at once race here; exactly one of them issues the token.
        """
        self.initialize()
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            open_token = connection.execute(
                "SELECT 1 FROM setup_token WHERE used_at IS NULL AND expires_at > ?",
                (now.astimezone(UTC).isoformat(),),
            ).fetchone()
            if open_token is None:
                connection.execute(
                    "INSERT INTO setup_token (token_hash, created_at, expires_at, used_at) VALUES (?, ?, ?, NULL)",
                    (token_hash, _now(), expires_at.astimezone(UTC).isoformat()),
                )
            connection.execute("COMMIT")
        return open_token is None

    def has_open_setup_token(self, *, now: datetime) -> bool:
        if not self.exists():
            return False
        with closing(self._connect(create=False)) as connection:
            try:
                row = connection.execute(
                    "SELECT 1 FROM setup_token WHERE used_at IS NULL AND expires_at > ?",
                    (now.astimezone(UTC).isoformat(),),
                ).fetchone()
            except sqlite3.OperationalError:
                return False
        return row is not None

    def revoke_setup_tokens(self, *, now: datetime) -> int:
        """Mark every open token as used (one transaction); returns how many were open (#466)."""
        if not self.exists():
            return 0
        self.initialize()
        moment = now.astimezone(UTC).isoformat()
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute(
                "UPDATE setup_token SET used_at = ? WHERE used_at IS NULL AND expires_at > ?", (moment, moment)
            ).rowcount
            connection.execute("COMMIT")
        return int(changed)

    def consume_setup_token(self, token_hash: str, *, now: datetime) -> bool:
        """Mark the token used if it exists, is unused and not expired; True exactly once."""
        if not self.exists():
            return False
        with closing(self._connect(create=False)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute(
                "UPDATE setup_token SET used_at = ? WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (now.astimezone(UTC).isoformat(), token_hash, now.astimezone(UTC).isoformat()),
            ).rowcount
            connection.execute("COMMIT")
        return changed == 1
