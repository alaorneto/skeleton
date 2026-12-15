"""``request_memo`` (#1222): a read kept for one request, one context and one generation of writes."""

from dataclasses import dataclass, replace
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from skeleton.common import context as common
from skeleton.service_api import REQUEST_MEMO_CORE_MINIMUM, request_memo
from skeleton.system.import_boundary import classify_import

ACTOR, ORGANIZATION = uuid4(), uuid4()


@dataclass(frozen=True, slots=True)
class Summary:
    sysid: UUID
    title: str
    tags: tuple[str, ...] = ()


@dataclass
class Mutable:
    title: str


class Loader:
    """A loader that counts its calls and answers the next value of ``values``."""

    def __init__(self, *values):
        self.values, self.calls = list(values), 0

    def __call__(self):
        self.calls += 1
        return self.values[min(self.calls, len(self.values)) - 1]


@pytest.fixture
def request_scope():
    """A request of ``ACTOR`` in ``ORGANIZATION`` with its memo, opened without a database."""
    active = common.Context(actor=ACTOR, organization_id=ORGANIZATION, source="test:memo")
    context_token, cache_token = common._context.set(active), common._request_cache.set({})
    try:
        yield active
    finally:
        common._request_cache.reset(cache_token)
        common._context.reset(context_token)


def test_the_same_key_in_the_same_context_loads_once(request_scope):
    loader = Loader(Summary(uuid4(), "first"), Summary(uuid4(), "second"))
    first = request_memo("notes.summary", "a", loader)
    assert request_memo("notes.summary", "a", loader) is first and loader.calls == 1


def test_another_key_and_another_namespace_load_again(request_scope):
    loader = Loader(1, 2, 3)
    assert request_memo("notes.count", ("open", 1), loader) == 1
    assert request_memo("notes.count", ("open", 2), loader) == 2
    assert request_memo("notes.total", ("open", 1), loader) == 3
    assert request_memo("notes.count", ("open", 1), loader) == 1 and loader.calls == 3


def test_a_falsy_value_is_kept_like_any_other(request_scope, subtests):
    for value in (None, 0, "", False, (), frozenset()):
        with subtests.test(repr(value)):
            loader = Loader(value, "again")
            assert request_memo("notes.falsy", repr(value), loader) == value
            assert request_memo("notes.falsy", repr(value), loader) == value and loader.calls == 1


@pytest.mark.parametrize(
    "change",
    [
        {"actor": uuid4()},
        {"actor": None},
        {"organization_id": uuid4()},
        {"organization_id": None},
        {"external": True},
        {"system": True},
        {"platform_admin": True},
        {"platform_auditor": True},
        {"credential_scopes": frozenset({"notes:read"})},
        {"using": "replica"},
    ],
    ids=lambda change: next(iter(change)) + "=" + type(next(iter(change.values()))).__name__,
)
def test_a_value_is_never_answered_to_another_context(request_scope, change):
    """The same memo of the request, read from another actor, organization or kind of context."""
    loader = Loader("of the member", "of the other")
    assert request_memo("notes.summary", "a", loader) == "of the member"
    token = common._context.set(replace(request_scope, **change))
    try:
        assert request_memo("notes.summary", "a", loader) == "of the other"
        assert request_memo("notes.summary", "a", loader) == "of the other"
    finally:
        common._context.reset(token)
    assert request_memo("notes.summary", "a", loader) == "of the member" and loader.calls == 2


def test_a_record_write_ends_the_memo_of_the_request(request_scope):
    """What was kept is dropped, and nothing is kept again: a later rollback could undo what a read saw."""
    loader, other = Loader("before", "after", "again"), Loader(1, 2)
    assert request_memo("notes.summary", "a", loader) == "before"
    assert not common.record_was_written()
    common.record_written()
    assert common.record_was_written()
    assert [request_memo("notes.summary", "a", loader) for _ in range(2)] == ["after", "again"]
    assert [request_memo("notes.count", "b", other) for _ in range(2)] == [1, 2]


def test_a_write_of_the_loader_itself_keeps_nothing(request_scope):
    calls = []

    def loader():
        calls.append(common.record_written())
        return len(calls)

    assert [request_memo("notes.count", "a", loader) for _ in range(2)] == [1, 2]


def test_outside_a_request_the_loader_runs_on_every_call():
    assert common._request_cache.get() is None
    loader = Loader(1, 2, 3)
    assert [request_memo("notes.count", "a", loader) for _ in range(3)] == [1, 2, 3]
    common.record_written()  # Nothing to mark: there is no request.
    assert not common.record_was_written()


def test_an_exception_of_the_loader_is_not_kept(request_scope):
    attempts = []

    def loader():
        attempts.append(1)
        if len(attempts) == 1:
            raise LookupError("not this time")
        return "found"

    with pytest.raises(LookupError):
        request_memo("notes.summary", "a", loader)
    assert request_memo("notes.summary", "a", loader) == "found" and len(attempts) == 2


def test_frozen_values_are_kept(request_scope, subtests):
    summary = Summary(uuid4(), "a", ("x", "y"))
    values = [
        summary,
        (summary, summary),
        frozenset({uuid4(), uuid4()}),
        "text",
        3,
        True,
        None,
        Decimal("1.50"),
        uuid4(),
    ]
    for index, value in enumerate(values):
        with subtests.test(type(value).__name__):
            assert request_memo("notes.value", index, lambda value=value: value) is value


def test_a_model_and_a_queryset_are_refused(request_scope, subtests):
    from skeleton.accounts.models import User

    refused = {
        "model": User(),
        "queryset": User.objects.none(),
        "values queryset": User.objects.none().values_list("pk", flat=True),
        "model inside a tuple": (1, User()),
        "model inside a DTO": Summary(uuid4(), User()),  # type: ignore[arg-type]
        "list": [1, 2],
        "dict": {"a": 1},
        "set": {1},
        "mutable dataclass": Mutable("a"),
        "generator": (item for item in (1, 2)),
        "float": 1.5,
        "bytearray": bytearray(b"a"),
        "DTO with a list inside": Summary(uuid4(), "a", ([1],)),  # type: ignore[arg-type]
        "frozenset of floats": frozenset({1.5}),
    }
    for name, value in refused.items():
        with subtests.test(name):
            with pytest.raises(TypeError, match="request_memo"):
                request_memo("notes.refused", name, lambda value=value: value)
            # Nothing was kept: the next call loads again.
            assert request_memo("notes.refused", name, lambda: "valid") == "valid"


def test_a_refused_value_is_refused_outside_a_request_too():
    with pytest.raises(TypeError, match="request_memo"):
        request_memo("notes.refused", "a", lambda: [1])


@pytest.mark.parametrize("namespace", ["", "notes", "Notes.summary", "notes.", ".summary", "notes summary", 7, None])
def test_the_namespace_is_the_app_label_and_a_name(request_scope, namespace):
    with pytest.raises(ValueError, match="namespace"):
        request_memo(namespace, "a", lambda: 1)


def test_the_key_must_be_hashable(request_scope):
    with pytest.raises(TypeError, match="hashable"):
        request_memo("notes.summary", ["a"], lambda: 1)


def test_the_memo_of_one_request_is_gone_in_the_next():
    """Also after a write: the next request keeps its reads again."""
    loader = Loader(1, 2, 3)
    for expected in (1, 2):
        token = common._request_cache.set({})
        try:
            assert request_memo("notes.count", "a", loader) == expected
            assert request_memo("notes.count", "a", loader) == expected
            if expected == 1:
                common.record_written()
        finally:
            common._request_cache.reset(token)


def test_an_app_imports_it_from_the_public_surface(subtests):
    for module, name in (
        ("skeleton.service_api", "request_memo"),
        ("skeleton.service_api.memo", "request_memo"),
        ("skeleton.service_api.memo", "REQUEST_MEMO_CORE_MINIMUM"),
    ):
        with subtests.test(f"{module}.{name}"):
            assert (
                classify_import(
                    module, f"{module}.{name}", own_packages=("applications.notes",), providers=[], dependencies=[]
                )
                is None
            )
    for module, name in (
        ("skeleton.common.context", "record_written"),
        ("skeleton.common.context", "record_was_written"),
        ("skeleton.tenancy.context", "request_cache"),
        ("skeleton.service_api.memo", "require_boundary_value"),
    ):
        with subtests.test(f"{module}.{name} stays private"):
            result = classify_import(
                module, f"{module}.{name}", own_packages=("applications.notes",), providers=[], dependencies=[]
            )
            assert result is not None and result[0] == "core_import"


def test_the_floor_is_a_published_version_number():
    from packaging.version import Version

    assert Version(REQUEST_MEMO_CORE_MINIMUM) >= Version("0.24.0")
