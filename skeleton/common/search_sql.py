"""SQL of the full-text search (#91): the unaccent function, vectors and labels (#927).

Used both by the migration operation that installs the indexes and by ``skeleton.system.search``
at query time, so the DDL and the queries always agree. Columns come from model metadata only.
"""

from __future__ import annotations

from typing import Any

UNACCENT = "skeleton.immutable_unaccent"
CONFIG = "portuguese"
ACCENTED = "áàâãäåéèêëíìîïóòôõöúùûüçñýÿÁÀÂÃÄÅÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑÝ"
PLAIN = "aaaaaaeeeeiiiiooooouuuucnyyAAAAAAEEEEIIIIOOOOOUUUUCNY"


def unaccent_function_sql() -> str:
    """DDL of the immutable unaccent function (lower-cased, accents removed)."""
    return (
        f"CREATE OR REPLACE FUNCTION {UNACCENT}(value text) RETURNS text "
        "LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT "
        f"AS $$ SELECT translate(lower(value), '{ACCENTED}', '{PLAIN}') $$"
    )


def _column(model: Any, name: str, *, qualified: bool) -> str:
    column = model._meta.get_field(name).column
    if qualified:
        return f'"{model._meta.db_table}"."{column}"'
    return f'"{column}"'


def vector_sql(model: Any, fields: tuple[str, ...], *, qualified: bool = True) -> str:
    joined = " || ' ' || ".join(f"coalesce({_column(model, name, qualified=qualified)}, '')" for name in fields)
    return f"to_tsvector('{CONFIG}'::regconfig, {UNACCENT}({joined}))"


def label_sql(model: Any, name: str, *, qualified: bool = True) -> str:
    return f"{UNACCENT}({_column(model, name, qualified=qualified)})"
