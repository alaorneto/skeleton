"""The validation of a record after #1220 answers what Django's own validation answers, with fewer statements.

Three proofs, on PostgreSQL with the runtime role:

- a condition computed on the values in memory has the value the database computes for it;
- the errors of ``full_clean()`` (field, code and message) are the ones of Django's field
  validators, uniqueness and constraint validation, for new and for loaded records;
- the database still refuses, by itself, everything the validation no longer asks about.
"""

import datetime
import itertools
import threading
from uuid import UUID

import pytest
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import DatabaseError, connection, connections, models, transaction
from django.db.models import BooleanField, ExpressionWrapper, F, Q, Value
from django.db.models.sql import Query
from django.db.models.sql.constants import SINGLE
from django.test.utils import CaptureQueriesContext

from skeleton.access.models import AccessGroup, GroupMember
from skeleton.common import validation
from tools.security_fixtures import actor_tenant, build_security_fixture

pytestmark = pytest.mark.needs_example_app

NOW = datetime.datetime(2026, 12, 12, 12, 0, tzinfo=datetime.UTC)
FIRST, SECOND = UUID(int=1), UUID(int=2)
MISSING = UUID(int=3)  # a key no row has


@pytest.fixture
def records(skeleton_db):
    assert connection.vendor == "postgresql", "The validation contract runs on PostgreSQL with the runtime role."
    return build_security_fixture()


def _database_value(model, condition, instance):
    """TRUE, FALSE or NULL: the condition as the statement of ``Q.check`` computes it for these values."""
    query = Query(None)
    for name, value in instance._get_field_expression_map(meta=model._meta).items():
        if not hasattr(value, "resolve_expression"):
            value = Value(value)
        query.add_annotation(value, name, select=False)
    query.add_annotation(ExpressionWrapper(condition, output_field=BooleanField()), "_value")
    value = query.get_compiler(using="default").execute_sql(SINGLE)[0]
    # Django writes a condition it already knows to be false as the literal 0.
    return None if value is None else bool(value)


def _notes():
    """Notes in memory over every combination the inherited conditions distinguish."""
    from examples.notes.models import Note

    for revision, deleted_by, deleted_at, visibility, group, code in itertools.product(
        (0, 1, 7),
        (None, FIRST),
        (None, NOW),
        ("private", "group", "organization", "other"),
        (None, SECOND),
        ("", "a"),
    ):
        yield Note(
            organization_id=FIRST,
            owner_id=FIRST,
            code=code,
            title="Title",
            revision=revision,
            deleted_by=deleted_by,
            deleted_at=deleted_at,
            visibility=visibility,
            owning_group_id=group,
        )


def test_the_inherited_conditions_computed_in_memory_are_what_the_database_computes(skeleton_db):
    from examples.notes.models import Note

    conditions = [
        constraint.condition for constraint in Note._meta.constraints if isinstance(constraint, models.CheckConstraint)
    ]
    assert len(conditions) == 3, "revision, deletion actor and visibility: the conditions every secured record inherits"
    compared = 0
    for note in _notes():
        for condition in conditions:
            computed = validation.evaluate(Note, condition, note)
            assert computed is not validation.UNSUPPORTED, condition
            assert computed is _database_value(Note, condition, note), (condition, note.__dict__)
            compared += 1
    assert compared == 3 * 192


def test_every_supported_comparison_computed_in_memory_is_what_the_database_computes(skeleton_db, subtests):
    from examples.notes.models import Note

    conditions = [
        Q(code=""),
        ~Q(code=""),
        Q(code__in=("a", "b")),
        ~Q(code__in=["a", "b"]),
        Q(body=""),
        Q(revision__gt=1),
        Q(revision__gte=1),
        Q(revision__lt=7),
        Q(revision__lte=0),
        Q(revision=1) | Q(revision__in=(0, 7)),
        Q(deleted_by=None),
        Q(deleted_by__isnull=False),
        Q(deleted_by=FIRST),
        ~Q(deleted_by=FIRST),  # NOT over a nullable column that is NULL stays UNKNOWN
        Q(deleted_by__in=[FIRST, SECOND]),
        ~Q(deleted_by__in=[SECOND]),
        Q(owning_group__isnull=True),
        Q(owning_group=None),
        Q(owning_group_id__isnull=False),
        Q(deleted_at__isnull=True) & ~Q(code=""),
        ~Q(visibility="group") | Q(owning_group__isnull=False),
        ~(Q(code="a") & Q(deleted_by=FIRST)),
        ~(Q(code="a") | Q(deleted_by=FIRST)),
        ~(~Q(deleted_by=FIRST) & Q(visibility__in=("private", "group"))),
        Q(deleted_by=FIRST, code="a", revision__gte=1),
    ]
    notes = list(_notes())[::3]  # a third of the combinations still holds every value of every column
    for condition in conditions:
        with subtests.test(str(condition)):
            for note in notes:
                computed = validation.evaluate(Note, condition, note)
                assert computed is not validation.UNSUPPORTED
                assert computed is _database_value(Note, condition, note), note.__dict__


def test_a_condition_beyond_simple_comparisons_is_left_to_the_database(skeleton_db, subtests):
    from examples.notes.models import Note

    note = next(_notes())
    for condition in (
        Q(code__regex="^a"),
        Q(code__startswith="a"),
        Q(code=F("title")),
        Q(revision__gte=1.5),  # the database rounds what it compares with an integer column
        Q(revision=True),
        Q(code__in=()),
        Q(deleted_at__gt=NOW),  # time zones are the database's to compare
        Q(deleted_by=str(FIRST)),
        Q(owning_group=SECOND),
        Q(owner__email="a@example.test"),
        Q(code="a") ^ Q(title="b"),
        ExpressionWrapper(Q(code="a"), output_field=BooleanField()),
    ):
        with subtests.test(str(condition)):
            assert validation.evaluate(Note, condition, note) is validation.UNSUPPORTED


def _normalized(errors):
    return {
        name: [(item.code, str(item.message % item.params if item.params else item.message)) for item in items]
        for name, items in errors.items()
    }


def _ours(instance):
    try:
        instance.full_clean()
    except ValidationError as error:
        return _normalized(error.error_dict)
    return {}


def _django(instance):
    """``Model.full_clean`` step by step with Django's own field validators, uniqueness and constraints."""
    errors: dict = {}
    steps = (
        lambda exclude: models.Model.clean_fields(instance, exclude=exclude),
        lambda exclude: instance.clean(),
        lambda exclude: models.Model.validate_unique(instance, exclude=exclude),
        lambda exclude: models.Model.validate_constraints(instance, exclude=exclude),
    )
    for step in steps:
        try:
            step({name for name in errors if name != NON_FIELD_ERRORS})
        except ValidationError as error:
            errors = error.update_error_dict(errors)
    return _normalized(errors)


def test_a_new_record_gets_the_errors_django_reports(records, subtests):
    from examples.notes.models import Note

    with actor_tenant(records.admin, records.a):
        removed = AccessGroup(organization=records.a, code="removed", name="Removed")
        removed.save()
        removed.delete()
        gone = Note.objects.get(pk=records.shared.pk)
        gone.delete()

        def note(**values):
            values = {"owner_id": records.alice.pk, "code": "fresh", "title": "Fresh", **values}
            return Note(organization=records.a, **values)

        cases = {
            "a valid note": lambda: note(),
            "an owner that does not exist": lambda: note(owner_id=MISSING),
            "a group that does not exist": lambda: note(visibility="group", owning_group_id=MISSING),
            "a group of another organization": lambda: note(
                visibility="group", owning_group_id=records.foreign_group.pk
            ),
            "a deleted group": lambda: note(visibility="group", owning_group_id=removed.pk),
            "a missing owner and a field that is too long": lambda: note(owner_id=MISSING, title="x" * 201),
            "no owner": lambda: note(owner_id=None),
            "a key that is not a UUID": lambda: note(visibility="group", owning_group_id="not-a-uuid"),
            "the code of a live note": lambda: note(code="private"),
            "the code of a deleted note": lambda: note(code="shared"),
            "group visibility without a group": lambda: note(visibility="group"),
            "a group without group visibility": lambda: note(owning_group_id=records.group.pk),
            "a deletion actor without a deletion": lambda: note(deleted_by=records.alice.pk),
            "a revision below one": lambda: note(revision=0),
            "two broken conditions": lambda: note(revision=0, visibility="group"),
        }
        expected_codes = {
            "an owner that does not exist": ("owner", "invalid"),
            "a group that does not exist": ("owning_group", "invalid"),
            "a group of another organization": ("owning_group", "invalid"),
            "a missing owner and a field that is too long": ("title", "max_length"),
            "no owner": ("owner", "null"),
            "the code of a live note": (NON_FIELD_ERRORS, "unique"),
        }
        for name, make in cases.items():
            with subtests.test(name):
                ours, django = _ours(make()), _django(make())
                assert ours == django
                if name in expected_codes:
                    field, code = expected_codes[name]
                    assert code in [item[0] for item in ours[field]], ours
                elif name in ("a valid note", "the code of a deleted note"):
                    assert ours == {}
                else:
                    assert ours, "the case must fail validation"


def test_a_loaded_record_gets_the_errors_django_reports(records, subtests):
    from examples.notes.models import Note

    def changed(**values):
        note = Note.objects.get(pk=records.grouped.pk)
        for name, value in values.items():
            setattr(note, name, value)
        return note

    cases = {
        "nothing changed": {},
        "a new title": {"title": "Another title"},
        "the code of another live note": {"code": "private"},
        "an owner that does not exist": {"owner_id": MISSING},
        "an owner without membership": {"owner_id": records.outsider.pk},
        "no group under group visibility": {"owning_group": None},
        "a group of another organization": {"owning_group_id": records.foreign_group.pk},
        "private with the group kept": {"visibility": "private"},
        "a deletion actor without a deletion": {"deleted_by": records.alice.pk},
    }
    with actor_tenant(records.admin, records.a):
        for name, values in cases.items():
            with subtests.test(name):
                ours, django = _ours(changed(**values)), _django(changed(**values))
                assert ours == django
                assert bool(ours) is (name not in ("nothing changed", "a new title")), ours


def test_an_edit_validates_what_it_changes_and_a_restoration_validates_everything(records, subtests):
    from examples.notes.models import Note

    with actor_tenant(records.admin, records.a):
        with subtests.test("an edit that takes the code of a live note is refused"):
            note = Note.objects.get(pk=records.private.pk)
            note.code = "shared"
            with pytest.raises(ValidationError) as refused:
                note.save()
            assert [item.code for item in refused.value.error_dict[NON_FIELD_ERRORS]] == ["unique"]

        with subtests.test("a restoration into a taken code is refused by the validation"):
            original = Note.objects.get(pk=records.private.pk)
            original.delete()
            Note(organization=records.a, owner=records.alice, code="private", title="Replacement").save()
            tombstone = Note.objects.with_deleted().get(pk=original.pk)
            with pytest.raises(ValidationError) as refused:
                tombstone.restore()
            assert [item.code for item in refused.value.error_dict[NON_FIELD_ERRORS]] == ["unique"]

        with subtests.test("a restoration under a deleted parent is refused"):
            group = AccessGroup(organization=records.a, code="temporary", name="Temporary")
            group.save()
            link = GroupMember(organization=records.a, group=group, membership=records.alice_membership)
            link.save()
            link.delete()
            group.delete()
            tombstone = GroupMember.objects.with_deleted().get(pk=link.pk)
            with pytest.raises(ValidationError) as refused:
                tombstone.restore()
            assert list(refused.value.error_dict) == ["group"]
            assert GroupMember.objects.with_deleted().get(pk=link.pk).deleted_at is not None

        with subtests.test("a restoration reads every parent again"):
            note = Note.objects.get(pk=records.grouped.pk)
            note.delete()
            with CaptureQueriesContext(connection) as captured:
                note.restore()
            read = [query["sql"] for query in captured if query["sql"].startswith("SELECT")]
            for parent in (AccessGroup, type(records.alice), type(records.a)):
                assert any(f'FROM "{parent._meta.db_table}"' in sql for sql in read), read


def test_a_stale_instance_still_loses_to_the_revision(records):
    """Skipping what did not change trusts the loaded values; the revision refuses a row that moved on."""
    from examples.notes.models import Note
    from skeleton.common.exceptions import ConcurrentUpdate

    with actor_tenant(records.admin, records.a):
        stale = Note.objects.get(pk=records.private.pk)
        Note.objects.filter(pk=records.private.pk).update(code="moved")
        stale.title = "Written over a stale row"
        with pytest.raises(ConcurrentUpdate):
            stale.save()
        assert Note.objects.get(pk=records.private.pk).title == "Private"


def test_an_edit_that_keeps_its_parent_never_ends_under_a_deleted_parent(records):
    """The edit no longer locks the parent it keeps; the parent's deletion looks for live rows, and finds this one."""
    from examples.notes.models import Note
    from skeleton.common.exceptions import LiveReferencesExist

    for round_index in range(10):
        with actor_tenant(records.admin, records.a):
            group = AccessGroup(organization=records.a, code=f"race-{round_index}", name="Race")
            group.save()
            note = Note(
                organization=records.a,
                owner=records.alice,
                code=f"race-{round_index}",
                title="Before",
                visibility="group",
                owning_group=group,
            )
            note.save()
        barrier = threading.Barrier(2)
        results: dict[str, str] = {}

        def edit(note_id=note.pk, sync=barrier, out=results) -> None:
            try:
                sync.wait(timeout=5)
                with actor_tenant(records.admin, records.a):
                    row = Note.objects.get(pk=note_id)
                    row.title = "After"
                    row.save()
                out["edit"] = "saved"
            except Exception as error:  # noqa: BLE001 - the assertion below shows what was raised
                out["edit"] = type(error).__name__
            finally:
                connections.close_all()

        def delete(group_id=group.pk, sync=barrier, out=results) -> None:
            try:
                sync.wait(timeout=5)
                with actor_tenant(records.admin, records.a):
                    AccessGroup.objects.get(pk=group_id).delete()
                out["delete"] = "deleted"
            except LiveReferencesExist:
                out["delete"] = "blocked"
            finally:
                connections.close_all()

        threads = [threading.Thread(target=edit), threading.Thread(target=delete)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        assert results == {"edit": "saved", "delete": "blocked"}, results
        with actor_tenant(records.admin, records.a):
            assert AccessGroup.objects.filter(pk=group.pk).exists()
            assert Note.objects.get(pk=note.pk).title == "After"


def test_the_database_still_refuses_what_the_validation_no_longer_asks(records, subtests):
    from examples.notes.models import Note

    table = connection.ops.quote_name(Note._meta.db_table)
    private = records.private.pk.hex
    attempts = {
        "group visibility without a group": (
            f"UPDATE {table} SET visibility=%s, revision=revision+1 WHERE sysid=%s",
            ["group", private],
        ),
        "a deletion actor without a deletion": (
            f"UPDATE {table} SET deleted_by=%s, revision=revision+1 WHERE sysid=%s",
            [records.alice.pk.hex, private],
        ),
        "a revision below one": (f"UPDATE {table} SET revision=0 WHERE sysid=%s", [private]),
        "the code of another live note": (
            f"UPDATE {table} SET code=%s, revision=revision+1 WHERE sysid=%s",
            ["shared", private],
        ),
        "an owner that does not exist": (
            f"UPDATE {table} SET owner_id=%s, revision=revision+1 WHERE sysid=%s",
            [MISSING.hex, private],
        ),
        "a group of another organization": (
            f"UPDATE {table} SET owning_group_id=%s, visibility=%s, revision=revision+1 WHERE sysid=%s",
            [records.foreign_group.pk.hex, "group", private],
        ),
        "the key of another note": (
            f"UPDATE {table} SET sysid=%s, revision=revision+1 WHERE sysid=%s",
            [records.shared.pk.hex, private],
        ),
    }
    with actor_tenant(records.alice, records.a):
        for name, (statement, params) in attempts.items():
            with subtests.test(name), pytest.raises(DatabaseError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(statement, params)
                    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # foreign keys are checked at commit
        stored = Note.objects.get(pk=records.private.pk)
        assert (stored.revision, stored.code, stored.visibility) == (1, "private", "private")


def test_a_key_that_already_exists_is_refused_by_the_table(records):
    """The validation no longer asks whether a new key exists: the primary key refuses it."""
    from examples.notes.models import Note

    with actor_tenant(records.alice, records.a):
        collision = Note(
            sysid=records.private.pk, organization=records.a, owner=records.alice, code="other", title="No overwrite"
        )
        with pytest.raises(DatabaseError), transaction.atomic():
            collision.save()
        assert Note.objects.get(pk=records.private.pk).title == "Private"


def test_conditions_left_to_the_database_go_in_one_statement(skeleton_db, subtests, monkeypatch):
    """Three conditions with a regular expression: one statement instead of three, and Django's errors."""
    from skeleton.system.native_clients.models import NativeClientRelease

    def release(**values):
        values = {"client_id": "desk", "channel": "stable", "os": "windows", **values}
        return NativeClientRelease(
            version="1.0.0",
            tag="v1.0.0",
            feed_sha256="0" * 64,
            envelope_sha256="1" * 64,
            signed_at=NOW,
            expires_at=NOW,
            **values,
        )

    def errors(validate, record):
        try:
            validate(record)
        except ValidationError as error:
            return _normalized(error.error_dict)
        return {}

    cases = {
        "valid": {},
        "one broken": {"channel": "Stable!"},
        "two broken": {"client_id": "D", "os": "Windows 11"},
    }
    with transaction.atomic():
        for name, values in cases.items():
            with subtests.test(name):
                with CaptureQueriesContext(connection) as captured:
                    ours = errors(lambda record: record.validate_constraints(), release(**values))
                selects = [query["sql"] for query in captured if query["sql"].startswith("SELECT")]
                assert len(selects) == 2, selects  # the three conditions together and the uniqueness
                assert ours == errors(models.Model.validate_constraints, release(**values))
                assert len(ours.get(NON_FIELD_ERRORS, [])) == len(values)
        with subtests.test("refused together, they are asked one by one"):
            monkeypatch.setattr(validation, "check_violations", lambda *args, **kwargs: None)
            broken = release(channel="Stable!")
            assert errors(lambda record: record.validate_constraints(), broken) == errors(
                models.Model.validate_constraints, release(channel="Stable!")
            )
