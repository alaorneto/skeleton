"""Busca sobre querysets já autorizados. O filtro precede contagem e paginação."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from django.core.exceptions import ValidationError
from django.db import connections
from django.db.models import BooleanField, FloatField, Func
from django.utils.translation import gettext

from skeleton.common.search_sql import compile_search
from skeleton.common.search_sql import escape_like as _escape_like  # noqa: F401
from skeleton.common.text_query import MAX_TERM, MIN_TERM, TextQuery, parse_query  # noqa: F401


def clean_term(term: Any) -> str:
    return parse_query(term).text


class SearchExpression(Func):
    """F() resolvidos pelo compilador do Django, inclusive em subconsultas e joins."""

    def __init__(
        self, fields: tuple[str, ...], query: TextQuery, *, individual: bool, fragments: bool, rank: bool = False
    ):
        self.query = query
        self.individual = individual
        self.fragments = fragments
        self.rank = rank
        super().__init__(*fields, output_field=FloatField() if rank else BooleanField())

    def as_sql(self, compiler: Any, connection: Any, **extra_context: Any) -> tuple[str, list[str]]:
        columns = []
        for expr in self.get_source_expressions():
            sql, params = compiler.compile(expr)
            if params:
                raise ValueError("A busca exige colunas do modelo.")
            columns.append(sql)
        model = self.get_source_expressions()[0].target.model
        return compile_search(
            columns,
            self.query,
            individual=self.individual,
            fragments=self.fragments,
            rank=self.rank,
            tenant=hasattr(model, "organization_id"),
        )


def filter_text(
    rows: Any,
    fields: tuple[str, ...],
    query: TextQuery,
    *,
    individual: bool = True,
    fragments: bool = True,
    order: tuple[str, ...] = ("created_at", "pk"),
    rank: bool = True,
) -> Any:
    if not query.groups:
        return rows.none()
    rows = rows.filter(SearchExpression(fields, query, individual=individual, fragments=fragments))
    if not rank:
        return rows
    return rank_text(rows, fields, query, order, fragments, individual=individual)


def rank_text(
    rows: Any,
    fields: tuple[str, ...],
    query: TextQuery,
    order: tuple[str, ...],
    fragments: bool = True,
    *,
    individual: bool = True,
) -> Any:
    score = SearchExpression(fields, query, individual=individual, fragments=fragments, rank=True)
    return rows.annotate(_sk_rank=score).order_by("-_sk_rank", *order)


def apply_search(queryset: Any, spec: Any, term: Any) -> Any:
    fields = tuple(getattr(spec, "search_fields", ()) or ())
    if not fields:
        raise ValidationError({"q": gettext("Esta tabela não tem busca.")})
    query = parse_query(term)
    table = queryset.model._meta.db_table
    with connections[queryset.db].cursor() as cursor:
        cursor.execute("SELECT to_regclass(%s)", [f'skeleton."{table}_sk_fragment"'])
        fragments = cursor.fetchone()[0] is not None
    return filter_text(queryset, fields, query, individual=False, fragments=fragments)


def apply_label_search(queryset: Any, label: str | None, term: Any) -> Any:
    query = parse_query(term, config="simple")
    if label is None:
        return queryset.none()
    return filter_text(queryset, (label,), query)


def search_people_rows(rows: Any, term: str, *, membership: bool = False, email: bool = True, minimum: int = 2) -> Any:
    """Um conjunto de IDs por termo. Não há OR entre tabelas que impeça o uso dos GIN."""
    from skeleton.accounts.models import User, UserProfile

    query = parse_query(term, config="simple", minimum=minimum)
    if not query.groups:
        return rows.none()
    names = ("first_name", "last_name") + (("email",) if email else ())
    prefix = "user__" if membership else ""
    fields = tuple(prefix + name for name in ("profile__display_name", *names))
    from django.db.models import Q

    any_group = Q()
    for group in query.groups:
        all_terms = Q()
        for item in group:
            single = TextQuery(((replace(item, excluded=False),),), "simple", item.text)
            fragments = not item.excluded or item.literal
            people = (
                filter_text(User.objects.all(), names, single, rank=False, fragments=fragments).order_by().values("pk")
            )
            profiles = (
                filter_text(UserProfile.objects.all(), ("display_name",), single, rank=False, fragments=fragments)
                .order_by()
                .values("user_id")
            )
            condition = Q(**{prefix + "pk__in": people.union(profiles, all=True)})
            all_terms &= ~condition if item.excluded else condition
        any_group |= all_terms
    return rank_text(rows.filter(any_group), fields, query, (prefix + "pk",))


def search_problems(using: str = "default") -> tuple[list[str], list[str]]:
    """(errors, warnings) of the deployed search infrastructure, for ``check_deployed_schema``."""
    from django.db import connections

    from skeleton.system.registry import all_specs

    errors: list[str] = []
    warnings: list[str] = []
    with connections[using].cursor() as cursor:
        cursor.execute(
            "SELECT p.provolatile FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            "WHERE n.nspname = 'skeleton' AND p.proname = 'immutable_unaccent'"
        )
        row = cursor.fetchone()
        if row is None or row[0] != "i":
            errors.append("skeleton.immutable_unaccent is missing or not IMMUTABLE.")
        for spec in all_specs():
            fields = tuple(getattr(spec, "search_fields", ()) or ())
            if not fields:
                continue
            table = spec.model._meta.db_table
            cursor.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = 'skeleton' AND indexname = %s",
                [f"{table}_sk_search"],
            )
            found = cursor.fetchone()
            columns = [spec.model._meta.get_field(name).column for name in fields]
            if found is None or "to_tsvector" not in found[0] or any(column not in found[0] for column in columns):
                errors.append(f"{table}: search index is missing or does not match search_fields.")
            cursor.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = 'skeleton' AND tablename = %s AND indexname = %s",
                [table, f"{table}_sk_fragment"],
            )
            fragment = cursor.fetchone()
            if fragment is None:
                warnings.append(f"{table}: add InstallSearchFragmentIndex for fragment and typo search.")
            else:
                definition = fragment[0]
                indexed = re.findall(r'COALESCE\(\(?"?([\w]+)"?,', definition)
                if indexed != columns or not all(
                    x in definition for x in ("USING gin", "immutable_unaccent(", "gin_trgm_ops")
                ):
                    errors.append(f"{table}: fragment index does not match search_fields.")
        cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm' AND extnamespace = 'public'::regnamespace")
        if not cursor.fetchone():
            errors.append("pg_trgm is required in public. Run the pg_trgm block of deploy/postgres/bootstrap.sql.")
    return errors, warnings


def title_field(spec: Any) -> str | None:
    """The scalar, readable field that names a record of ``spec``; ``None`` when there is none."""
    from skeleton.system.presentation import get_model_ui

    model = spec.model
    requested = get_model_ui(model._meta.label_lower).list.title_field
    for name in (requested,) if requested else ("title", "name", "code"):
        if name and name in spec.read_fields and not model._meta.get_field(name).is_relation:
            return name
    return None
