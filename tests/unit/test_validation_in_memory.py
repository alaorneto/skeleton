"""What the validation of a record decides without the database (#1220).

The comparison with the database itself is in ``tests/integration/test_record_validation.py``.
"""

import datetime
from decimal import Decimal
from uuid import UUID

import pytest
from django.apps import apps
from django.db import models
from django.db.models import F, Q

from skeleton.access.models import AccessGroup, GroupMember, TablePermission
from skeleton.common import validation
from skeleton.common.models import OrganizationRecord, SecuredRecord, SystemRecord
from skeleton.common.validation import UNSUPPORTED, constraint_plan, evaluate, unchanged

KEY = UUID(int=7)


def _constraint(model, suffix):
    return next(constraint for constraint in model._meta.constraints if constraint.name.endswith(suffix))


def test_a_column_is_unchanged_only_when_its_value_cannot_change_in_place(subtests):
    today = datetime.date(2026, 12, 12)
    shared = {"a": 1}
    cases = [
        (1, 1, True),
        ("a", "a", True),
        (None, None, True),
        (KEY, UUID(int=7), True),
        (today, datetime.date(2026, 12, 12), True),
        (Decimal("1.50"), Decimal("1.5"), True),
        (1, 2, False),
        (None, "", False),
        (KEY, str(KEY), False),  # the same key in another type is validated again
        ([1], [1], False),
        (shared, shared, False),  # the loaded value and the current one are the same object
        (F("revision"), F("revision"), False),
    ]
    for loaded, current, expected in cases:
        with subtests.test(f"{loaded!r} -> {current!r}"):
            assert unchanged(loaded, current) is expected


def test_a_comparison_with_null_is_unknown_and_combines_as_in_sql(subtests):
    group = AccessGroup(code="readers", name="Readers", managed_by_app=None)
    cases = [
        (Q(managed_by_app="app"), None),
        (~Q(managed_by_app="app"), None),
        (Q(managed_by_app__in=("app", "other")), None),
        (Q(managed_by_app__isnull=True), True),
        (Q(managed_by_app=None), True),
        (~Q(managed_by_app__isnull=True), False),
        (Q(managed_by_app="app") | Q(code="readers"), True),
        (Q(managed_by_app="app") | Q(code="writers"), None),
        (Q(managed_by_app="app") & Q(code="writers"), False),
        (Q(managed_by_app="app") & Q(code="readers"), None),
        (~(Q(managed_by_app="app") & Q(code="writers")), True),
        (Q(code="readers", name="Readers", revision__gte=1), True),
        (Q(revision__gt=1) | Q(revision__lt=1), False),
    ]
    for condition, expected in cases:
        with subtests.test(str(condition)):
            assert evaluate(AccessGroup, condition, group) is expected


def test_a_value_the_database_would_convert_is_left_to_the_database(subtests):
    price = models.DecimalField(max_digits=5, decimal_places=2)
    count = models.IntegerField()
    text = models.CharField(max_length=10)
    cases = [
        (price, "decimal", Decimal("1.25"), True),
        (price, "decimal", 3, True),
        (price, "decimal", Decimal("1.255"), False),  # rounded when stored
        (price, "decimal", Decimal("12345.67"), False),  # more digits than the column holds
        (price, "decimal", Decimal("NaN"), False),
        (price, "decimal", 1.5, False),
        (count, "integer", 1, True),
        (count, "integer", True, False),
        (count, "integer", Decimal(1), False),
        (count, "integer", "1", False),
        (text, "text", "a", True),
        (text, "text", "a\x00", False),
        (text, "text", 1, False),
    ]
    for field, kind, value, expected in cases:
        with subtests.test(f"{kind}: {value!r}"):
            assert validation._stored(field, kind, value) is expected
    with subtests.test("a number in a text column"):
        assert evaluate(AccessGroup, Q(code="5"), AccessGroup(code=5, name="Five")) is UNSUPPORTED
    with subtests.test("a deferred column"):
        group = AccessGroup(code="readers", name="Readers")
        del group.__dict__["code"]
        assert evaluate(AccessGroup, Q(code="readers"), group) is UNSUPPORTED


def test_a_constraint_plan_names_the_columns_a_constraint_reads(subtests):
    class Unusual(models.CheckConstraint):
        """A constraint class of an app: nothing is assumed about how it validates."""

    cases = {
        "revision": (AccessGroup, "_revision_positive", "check", {"revision"}, False),
        "deletion actor": (AccessGroup, "_deleted_actor", "check", {"deleted_by", "deleted_at"}, False),
        "key with the organization": (AccessGroup, "_org_sysid", "unique", {"organization_id", "sysid"}, True),
        "uniqueness among live rows": (
            AccessGroup,
            "_live_code",
            "unique",
            {"organization_id", "code", "deleted_at"},
            False,
        ),
        "a condition of a table": (TablePermission, "_action", "check", {"action"}, False),
    }
    for name, (model, suffix, kind, columns, identity) in cases.items():
        with subtests.test(name):
            plan = constraint_plan(model, _constraint(model, suffix))
            assert (plan.kind, plan.columns, plan.identity) == (kind, frozenset(columns), identity)
    with subtests.test("a constraint class of an app is always validated by itself"):
        plan = validation._plan(AccessGroup, Unusual(condition=Q(revision__gte=1), name="unusual"))
        assert (plan.kind, plan.columns, plan.identity) == ("other", None, False)
    with subtests.test("a condition over something that is not a column is always validated"):
        plan = validation._plan(AccessGroup, models.CheckConstraint(condition=Q(missing=1), name="unknown"))
        assert (plan.kind, plan.columns) == ("check", None)


def test_only_a_plain_foreign_key_has_its_existence_answered_by_the_parent_read(subtests):
    with subtests.test("a foreign key to the key of another record"):
        assert validation.plain_reference(GroupMember._meta.get_field("group"))
    with subtests.test("limit_choices_to keeps Django's validator"):
        limited = models.ForeignKey(AccessGroup, on_delete=models.PROTECT, limit_choices_to={"code": "readers"})
        assert not validation.plain_reference(limited)
    with subtests.test("a validation of its own keeps it"):

        class Checked(models.ForeignKey):
            def validate(self, value, model_instance):
                super().validate(value, model_instance)

        assert not validation.plain_reference(Checked(AccessGroup, on_delete=models.PROTECT))
    with subtests.test("a column that is not a foreign key"):
        assert not validation.plain_reference(AccessGroup._meta.get_field("code"))


def test_every_record_computes_its_inherited_conditions_in_memory():
    """No model of the core and of the installed apps pays a statement for what the record bases declare."""
    checked = 0
    for model in apps.get_models():
        if not issubclass(model, SystemRecord):
            continue
        prefix = f"{model._meta.app_label}_{model._meta.model_name}"
        conditions = [f"{prefix}_revision_positive", f"{prefix}_deleted_actor"]
        if issubclass(model, SecuredRecord):
            conditions.append(f"{prefix}_visibility_group")
        constraints = {constraint.name: constraint for constraint in model._meta.constraints}
        record = model()
        for name in conditions:
            plan = constraint_plan(model, constraints[name])
            assert plan.kind == "check" and plan.columns, name
            assert evaluate(model, constraints[name].condition, record) is True, name
            checked += 1
        if issubclass(model, OrganizationRecord):
            assert constraint_plan(model, constraints[f"{prefix}_org_sysid"]).identity, prefix
            checked += 1
    assert checked > 100


@pytest.mark.parametrize("operator", ["regex", "startswith", "iexact", "contains", "range", "year"])
def test_an_operator_the_module_does_not_repeat_is_left_to_the_database(operator):
    group = AccessGroup(code="readers", name="Readers")
    assert evaluate(AccessGroup, Q(**{f"code__{operator}": "r"}), group) is UNSUPPORTED
