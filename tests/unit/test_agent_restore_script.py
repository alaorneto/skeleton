"""The restore script of the agent (#989): the schema is emptied, the dump fits the server, rows stay."""

import io

from deployment_agent.restore_sql import EMPTY_SCHEMA, rewrite, write_script

DUMP = b"""--
-- PostgreSQL database dump
--
SET statement_timeout = 0;
SET lock_timeout = 0;
SET transaction_timeout = 0;
SELECT pg_catalog.set_config('search_path', '', false);
CREATE SCHEMA skeleton;
REVOKE ALL ON SCHEMA skeleton FROM PUBLIC;
CREATE TABLE skeleton.note (id integer, body text);
COPY skeleton.note (id, body) FROM stdin;
1\tCREATE SCHEMA skeleton;
2\tSET transaction_timeout = 0;
\\.
CREATE SCHEMA skeleton_extra;
"""


def script(dump=DUMP):
    output = io.BytesIO()
    write_script(io.BytesIO(dump), output)
    return output.getvalue()


def test_the_script_empties_the_schema_and_never_recreates_it(subtests):
    result = script()
    with subtests.test("the emptying block comes first, without DROP SCHEMA"):
        assert result.startswith(EMPTY_SCHEMA.encode())
        assert b"DROP SCHEMA" not in result
    with subtests.test("the dump's CREATE SCHEMA of the schema is left out, and only it"):
        statements = [line for line in result.splitlines() if line.startswith(b"CREATE SCHEMA")]
        assert statements == [b"CREATE SCHEMA skeleton_extra;"]
    with subtests.test("privileges and objects of the dump stay"):
        assert b"REVOKE ALL ON SCHEMA skeleton FROM PUBLIC;" in result
        assert b"CREATE TABLE skeleton.note (id integer, body text);" in result


def test_a_setting_newer_than_the_server_runs_only_where_it_exists(subtests):
    result = script()
    with subtests.test("transaction_timeout is guarded by the server version"):
        assert b"\nSET transaction_timeout = 0;\n" not in result
        assert (
            b"SELECT pg_catalog.set_config('transaction_timeout', '0', false) "
            b"WHERE pg_catalog.current_setting('server_version_num')::integer >= 170000;\n"
        ) in result
    with subtests.test("settings every supported server knows stay as they are"):
        assert b"SET statement_timeout = 0;\nSET lock_timeout = 0;\n" in result
    with subtests.test("a quoted value keeps its quotes"):
        assert list(rewrite([b"SET transaction_timeout = '5s';\n"])) == [
            b"SELECT pg_catalog.set_config('transaction_timeout', '5s', false) "
            b"WHERE pg_catalog.current_setting('server_version_num')::integer >= 170000;\n"
        ]


def test_rows_of_copy_blocks_are_never_rewritten():
    result = script()
    rows = result.split(b"FROM stdin;\n", 1)[1].split(b"\\.\n", 1)[0]
    assert rows == b"1\tCREATE SCHEMA skeleton;\n2\tSET transaction_timeout = 0;\n"


def test_windows_line_endings_are_recognized():
    lines = [b"CREATE SCHEMA skeleton;\r\n", b"SET lock_timeout = 0;\r\n"]
    assert list(rewrite(lines)) == [b"SET lock_timeout = 0;\r\n"]
