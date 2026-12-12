"""What the validation of a record can decide without asking the database (#1220).

``Model.full_clean`` spends one statement on every foreign key, uniqueness and constraint and, in
Django 6.1 inside a transaction, three on every condition it evaluates (a savepoint around the
``SELECT``). A record is validated on every write, so a page or a job that writes many rows pays
each of them per row. This module holds what lets ``SystemRecord`` leave out the statements whose
answer is already known:

- ``evaluate`` computes a condition made only of simple comparisons on the values in memory, with
  the three-valued logic of SQL. Anything else is ``UNSUPPORTED`` and goes to the database as before.
- ``constraint_plan`` says which columns a constraint reads, so that an update revalidates only the
  constraints over a column that changed.
- ``unique_among_violated`` and ``check_violations`` ask the database what is left with one plain
  statement instead of three per constraint.

The database keeps every constraint, foreign key and guard: this only decides what is worth a round
trip before the write, and every answer given here is the one Django's own validation would give.

Models, instances and constraints are typed ``Any`` where the functions repeat Django's validation
with the helpers Django itself uses for it (``_get_field_expression_map``, ``_expression_refs_exclude``,
``_get_expr_references``), which its type stubs do not declare.
"""

from __future__ import annotations

import datetime
import decimal
import uuid
import weakref
from contextlib import nullcontext
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

from django.core.exceptions import FieldDoesNotExist, FieldError, ValidationError
from django.db import DatabaseError, connections, models, transaction
from django.db.models import BooleanField, Q, Value
from django.db.models.constants import LOOKUP_SEP
from django.db.models.functions import Coalesce
from django.db.models.sql import Query
from django.db.models.sql.constants import SINGLE


class _Unsupported:
    """The condition is not one this module computes: the database answers, as before."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSUPPORTED"


UNSUPPORTED: Final = _Unsupported()

# Values that cannot change in place: equal to the loaded value means the column did not change.
_IMMUTABLE = (
    type(None),
    bool,
    int,
    float,
    str,
    bytes,
    Decimal,
    uuid.UUID,
    datetime.date,
    datetime.time,
    datetime.timedelta,
)


def unchanged(loaded: Any, current: Any) -> bool:
    """Whether a column still holds the loaded value; a value that may change in place never does."""
    return isinstance(loaded, _IMMUTABLE) and isinstance(current, _IMMUTABLE) and loaded == current


def _field(model: type[models.Model], name: str) -> Any:
    try:
        field = model._meta.pk if name == "pk" else model._meta.get_field(name)
    except FieldDoesNotExist:
        return None
    if field is None or not getattr(field, "concrete", False) or getattr(field, "generated", False):
        return None
    return field


def _field_kind(field: Any) -> str | None:
    """What the column holds, for the stock Django fields whose SQL comparison Python repeats exactly."""
    if field.is_relation:
        return "relation"
    # A field class of an app may transform the value on its way to the database.
    if not type(field).__module__.startswith("django.db.models."):
        return None
    if isinstance(field, models.BooleanField):
        return "bool"
    if isinstance(field, models.IntegerField):
        return "integer"
    if isinstance(field, models.DecimalField):
        return "decimal"
    if isinstance(field, (models.CharField, models.TextField)):
        return "text" if getattr(field, "db_collation", None) is None else None
    if isinstance(field, models.UUIDField):
        return "uuid"
    if isinstance(field, models.DateTimeField):
        return "datetime"
    if isinstance(field, models.DateField):
        return "date"
    return None


def _stored(field: Any, kind: str, value: Any) -> bool:
    """Whether the database receives ``value`` exactly as it is: nothing rounded, cast or refused."""
    if kind == "bool":
        return type(value) is bool
    if kind == "integer":
        return type(value) is int
    if kind == "decimal":
        if type(value) is int:
            return True
        if type(value) is not Decimal or not value.is_finite():
            return False
        try:
            context = decimal.Context(prec=field.max_digits) if field.max_digits else None
            stored = value.quantize(Decimal(1).scaleb(-(field.decimal_places or 0)), context=context)
        except decimal.DecimalException:
            return False
        return bool(stored == value)
    if kind == "text":
        return isinstance(value, str) and "\x00" not in value
    if kind == "uuid":
        return isinstance(value, uuid.UUID)
    if kind == "datetime":
        return isinstance(value, datetime.datetime)
    if kind == "date":
        return type(value) is datetime.date
    return False


_ORDER = {
    "gt": lambda left, right: left > right,
    "gte": lambda left, right: left >= right,
    "lt": lambda left, right: left < right,
    "lte": lambda left, right: left <= right,
}


def _comparison(model: type[models.Model], instance: models.Model, lookup: str, value: Any) -> Any:
    """One ``field__lookup=value`` on the instance: ``True``, ``False``, ``None`` (UNKNOWN) or ``UNSUPPORTED``."""
    name, _, operator = lookup.partition(LOOKUP_SEP)
    operator = operator or "exact"
    field = _field(model, name)
    if field is None or field.attname not in instance.__dict__:  # unknown, generated or deferred
        return UNSUPPORTED
    kind = _field_kind(field)
    current = instance.__dict__[field.attname]
    if kind is None or hasattr(current, "resolve_expression"):
        return UNSUPPORTED
    if kind != "relation" and current is not None and not _stored(field, kind, current):
        return UNSUPPORTED  # not what the column stores: the database converts it its own way
    if operator == "isnull":
        return (current is None) is value if isinstance(value, bool) else UNSUPPORTED
    if operator == "exact" and value is None:  # Django writes ``field=None`` as IS NULL
        return current is None
    if kind in ("relation", "datetime"):
        return UNSUPPORTED
    if operator == "exact":
        if not _stored(field, kind, value):
            return UNSUPPORTED
        return None if current is None else bool(current == value)
    if operator == "in":
        if not isinstance(value, (list, tuple, set, frozenset)) or not value:
            return UNSUPPORTED
        if not all(_stored(field, kind, item) for item in value):
            return UNSUPPORTED
        return None if current is None else any(current == item for item in value)
    if operator in _ORDER:
        if kind not in ("integer", "decimal") or not _stored(field, kind, value):
            return UNSUPPORTED
        return None if current is None else bool(_ORDER[operator](current, value))
    return UNSUPPORTED


def evaluate(model: type[models.Model], condition: Any, instance: models.Model) -> Any:
    """The value of ``condition`` for the values in memory, as SQL would compute it.

    ``True``, ``False`` or ``None`` for UNKNOWN (a comparison with NULL), exactly what the statement
    of ``Q.check`` returns for the same values; ``UNSUPPORTED`` for anything beyond ``isnull``,
    ``exact``, ``in`` and the order of numbers over stock fields, joined by AND, OR and NOT.
    """
    if not isinstance(condition, Q) or condition.connector not in (Q.AND, Q.OR) or not condition.children:
        return UNSUPPORTED
    results = []
    for child in condition.children:
        if isinstance(child, Q):
            result = evaluate(model, child, instance)
        elif isinstance(child, tuple) and len(child) == 2 and isinstance(child[0], str):
            if hasattr(child[1], "resolve_expression"):
                return UNSUPPORTED
            result = _comparison(model, instance, child[0], child[1])
        else:
            return UNSUPPORTED
        if result is UNSUPPORTED:
            return UNSUPPORTED
        results.append(result)
    outcome: bool | None
    if condition.connector == Q.AND:
        outcome = False if False in results else None if None in results else True
    else:
        outcome = True if True in results else None if None in results else False
    if condition.negated and outcome is not None:
        outcome = not outcome
    return outcome


@dataclass(frozen=True, slots=True)
class ConstraintPlan:
    kind: str  # "check" or "unique" for the stock constraints, "other" for anything else
    columns: frozenset[str] | None  # the columns it reads; None when that is not known
    identity: bool = False  # a uniqueness that contains the primary key: the key alone already holds it


def _columns(model: Any, expressions: Any) -> frozenset[str] | None:
    names: set[str] = set()
    for expression in expressions:
        if expression is None:
            continue
        for reference in model._get_expr_references(expression):
            field = _field(model, reference[0])
            if field is None:
                return None
            names.add(field.attname)
    return frozenset(names)


def _plan(model: Any, constraint: Any) -> ConstraintPlan:
    if type(constraint) is models.CheckConstraint:
        return ConstraintPlan("check", _columns(model, [constraint.condition]))
    if type(constraint) is not models.UniqueConstraint:
        return ConstraintPlan("other", None)
    fields = [_field(model, name) for name in constraint.fields]
    rest = _columns(model, [constraint.condition, *constraint.expressions])
    if rest is None or any(field is None for field in fields):
        return ConstraintPlan("unique", None)
    identity = not constraint.condition and not constraint.expressions and any(field.primary_key for field in fields)
    return ConstraintPlan("unique", rest | {field.attname for field in fields}, identity)


_PLANS: weakref.WeakKeyDictionary[type, dict[str, ConstraintPlan]] = weakref.WeakKeyDictionary()


def constraint_plan(model: type[models.Model], constraint: Any) -> ConstraintPlan:
    """What a constraint of ``model`` is and which columns it reads; computed once per model."""
    plans = _PLANS.setdefault(model, {})
    plan = plans.get(constraint.name)
    if plan is None:
        plan = plans[constraint.name] = _plan(model, constraint)
    return plan


def plain_reference(field: Any) -> bool:
    """A foreign key whose validation is only "the target row exists": no ``limit_choices_to``, stock ``validate``."""
    return (
        isinstance(field, models.ForeignKey)
        and type(field).validate is models.ForeignKey.validate
        and not field.remote_field.parent_link
        and not field.remote_field.limit_choices_to
        and field.target_field.primary_key
    )


def clean_reference(field: Any, instance: models.Model) -> None:
    """What ``field.clean`` does to a foreign key, except asking the database whether the target exists."""
    value = field.to_python(getattr(instance, field.attname))
    models.Field.validate(field, value, instance)
    field.run_validators(value)
    setattr(instance, field.attname, value)


def missing_reference(field: Any, value: Any) -> ValidationError:
    """The error of ``ForeignKey.validate`` for a target that does not exist."""
    return ValidationError(
        field.error_messages["invalid"],
        code="invalid",
        params={
            "model": field.remote_field.model._meta.verbose_name,
            "pk": value,
            "field": field.remote_field.field_name,
            "value": value,
        },
    )


def answers_in_memory(using: str) -> bool:
    """Whether this database computes a condition as ``evaluate`` does (PostgreSQL does)."""
    features = connections[using].features
    return bool(features.supports_comparing_boolean_expr and not features.interprets_empty_strings_as_nulls)


def check_violated(constraint: Any, model: Any, instance: Any, exclude: Any) -> Any:
    """Whether the values in memory violate a check constraint; ``UNSUPPORTED`` when the database must say."""
    if exclude and constraint._expression_refs_exclude(model, constraint.condition, exclude):
        return False
    verdict = evaluate(model, constraint.condition, instance)
    # A check constraint does not fail when it evaluates to UNKNOWN.
    return UNSUPPORTED if verdict is UNSUPPORTED else verdict is False


def unique_among_violated(constraint: Any, model: Any, instance: Any, exclude: Any, using: str) -> Any:
    """Whether a uniqueness over ``fields`` among the rows of a ``condition`` is violated.

    Django asks ``condition AND EXISTS(the other rows of the condition)`` in one checked statement:
    three round trips inside a transaction. When the condition is computed in memory, a row outside
    it needs no statement and any other row needs one plain ``EXISTS``. ``UNSUPPORTED`` leaves the
    constraint to ``UniqueConstraint.validate``. Only for a database where ``answers_in_memory``.
    """
    if (
        not constraint.fields
        or constraint.expressions
        or not constraint.condition
        or constraint.nulls_distinct is False
    ):
        return UNSUPPORTED
    lookup = {}
    for name in constraint.fields:
        if exclude and name in exclude:
            return False
        field = model._meta.get_field(name)
        if field.generated:
            return UNSUPPORTED
        value = getattr(instance, field.attname)
        if value is None:
            return False  # NULL never equals NULL: no row collides
        lookup[field.name] = value
    if exclude and constraint._expression_refs_exclude(model, constraint.condition, exclude):
        return False
    inside = evaluate(model, constraint.condition, instance)
    if inside is UNSUPPORTED:
        return UNSUPPORTED
    if inside is False:
        return False
    # TRUE or UNKNOWN: Django's statement reports the violation in both cases when another row exists.
    queryset = model._default_manager.using(using).filter(**lookup).filter(constraint.condition)
    if not instance._state.adding and instance._is_pk_set(model._meta):
        queryset = queryset.exclude(pk=instance._get_pk_val(model._meta))
    return queryset.exists()


def check_violations(constraints: list[Any], model: Any, instance: Any, exclude: Any, using: str) -> list[bool] | None:
    """Which of these check constraints the values in memory violate, asked in one statement.

    The statement is the one ``CheckConstraint.validate`` runs, with one column per constraint
    instead of one statement (and one savepoint) per constraint. ``None`` when the database cannot
    answer them together: the caller then validates one by one, as Django does.
    """
    connection = connections[using]
    features = connection.features
    if not (features.supports_comparing_boolean_expr and features.supports_boolean_expr_in_select_clause):
        return None
    try:
        query = Query(None)
        for name, value in instance._get_field_expression_map(meta=model._meta, exclude=exclude).items():
            if not hasattr(value, "resolve_expression"):
                value = Value(value)
            query.add_annotation(value, name, select=False)
        for index, constraint in enumerate(constraints):
            # A check constraint does not fail when it evaluates to UNKNOWN.
            holds = Coalesce(constraint.condition, True, output_field=BooleanField())
            query.add_annotation(holds, f"_sk_check_{index}")
        compiler = query.get_compiler(using=using)
        with transaction.atomic(using=using) if connection.in_atomic_block else nullcontext():
            row = compiler.execute_sql(SINGLE)
    except (DatabaseError, FieldError):
        return None
    if row is None or len(row) != len(constraints):
        return None
    return [not value for value in row]
