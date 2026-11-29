"""The SQL script of a PostgreSQL restore: empty the schema, then the dump, in one transaction (#989).

``Backend.restore`` turns the custom-format backup into SQL with ``pg_restore --no-owner --file`` and
runs this script with ``psql --single-transaction --set ON_ERROR_STOP=1``. Two things of the dump
cannot run as they are on a standard installation:

- ``CREATE SCHEMA skeleton``: the owner of ``deploy/postgres/bootstrap.sql`` owns the schema but has
  no ``CREATE`` on the database, so the schema is never dropped and recreated. The script empties it
  instead (relations, routines, types and sequences that no extension owns) and keeps its OID and
  privileges; the dump's ``CREATE SCHEMA`` line is left out.
- Session settings newer than the server: a newer client writes ``SET transaction_timeout = 0;``
  (PostgreSQL 17) also for an older server. Such a line becomes a ``set_config`` that runs only on a
  server that knows the setting.

Only lines outside the ``COPY ... FROM stdin;`` data blocks are rewritten: a row is never touched.
An object the emptying does not cover makes the dump's ``CREATE`` fail, and the transaction undoes
everything (it fails closed). Standard library only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import BinaryIO

SCHEMA = "skeleton"
# The server version (server_version_num) from which each session setting exists.
SETTINGS_SINCE = {"transaction_timeout": 170000}
_SET = re.compile(rb"^SET (?P<name>[a-z_]+) = (?P<value>'(?:[^']|'')*'|[A-Za-z0-9_.-]+);$")
_COPY = re.compile(rb"^COPY .+ FROM stdin;$")
_CREATE_SCHEMA = f"CREATE SCHEMA {SCHEMA};".encode()

# A fixed statement, with the schema written out: every name inside goes through format('%I').
EMPTY_SCHEMA = """DO $restore$
DECLARE
    item record;
BEGIN
    -- Everything of the schema that no extension owns; CASCADE takes triggers, policies and indexes.
    FOR item IN
        SELECT c.relname AS name, c.relkind AS kind FROM pg_catalog.pg_class c
        WHERE c.relnamespace = 'skeleton'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d
                          WHERE d.classid = 'pg_catalog.pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('DROP %s IF EXISTS skeleton.%I CASCADE',
            CASE item.kind WHEN 'v' THEN 'VIEW' WHEN 'm' THEN 'MATERIALIZED VIEW'
                           WHEN 'f' THEN 'FOREIGN TABLE' ELSE 'TABLE' END, item.name);
    END LOOP;
    FOR item IN
        SELECT c.relname AS name FROM pg_catalog.pg_class c
        WHERE c.relnamespace = 'skeleton'::regnamespace AND c.relkind = 'S'
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d
                          WHERE d.classid = 'pg_catalog.pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('DROP SEQUENCE IF EXISTS skeleton.%I CASCADE', item.name);
    END LOOP;
    FOR item IN
        SELECT p.proname AS name, p.prokind AS kind, pg_catalog.pg_get_function_identity_arguments(p.oid) AS arguments
        FROM pg_catalog.pg_proc p
        WHERE p.pronamespace = 'skeleton'::regnamespace
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d
                          WHERE d.classid = 'pg_catalog.pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('DROP %s IF EXISTS skeleton.%I(%s) CASCADE',
            CASE item.kind WHEN 'a' THEN 'AGGREGATE' ELSE 'ROUTINE' END, item.name, item.arguments);
    END LOOP;
    FOR item IN
        SELECT t.typname AS name, t.typtype AS kind FROM pg_catalog.pg_type t
        LEFT JOIN pg_catalog.pg_class c ON c.oid = t.typrelid
        WHERE t.typnamespace = 'skeleton'::regnamespace AND t.typelem = 0
          AND (t.typtype IN ('e', 'd', 'r') OR (t.typtype = 'c' AND c.relkind = 'c'))
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d
                          WHERE d.classid = 'pg_catalog.pg_type'::regclass AND d.objid = t.oid AND d.deptype = 'e')
    LOOP
        EXECUTE format('DROP %s IF EXISTS skeleton.%I CASCADE',
            CASE item.kind WHEN 'd' THEN 'DOMAIN' ELSE 'TYPE' END, item.name);
    END LOOP;
END
$restore$;
"""


def _setting(line: bytes) -> bytes:
    """A ``SET`` the server may not know, as a ``set_config`` guarded by the server version."""
    match = _SET.match(line.rstrip(b"\r\n"))
    if match is None or match["name"].decode() not in SETTINGS_SINCE:
        return line
    name = match["name"].decode()
    value = match["value"].decode()
    literal = value if value.startswith("'") else "'" + value + "'"
    return (
        f"SELECT pg_catalog.set_config('{name}', {literal}, false) "
        f"WHERE pg_catalog.current_setting('server_version_num')::integer >= {SETTINGS_SINCE[name]};\n"
    ).encode()


def rewrite(lines: Iterable[bytes]) -> Iterator[bytes]:
    """The dump's lines for this restore: without ``CREATE SCHEMA``, settings guarded, rows untouched."""
    copying = False
    for line in lines:
        bare = line.rstrip(b"\r\n")
        if copying:
            copying = bare != b"\\."
            yield line
        elif _COPY.match(bare):
            copying = True
            yield line
        elif bare == _CREATE_SCHEMA:
            continue
        else:
            yield _setting(line)


def write_script(dump_sql: BinaryIO, output: BinaryIO) -> None:
    """Empty the schema, then the rewritten dump."""
    output.write(EMPTY_SCHEMA.encode())
    for line in rewrite(dump_sql):
        output.write(line)
