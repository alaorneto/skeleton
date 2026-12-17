"""Contract test kit for service APIs (docs/service-api.md, "Testes obrigatórios").

The helpers are plain functions that raise ``AssertionError``: they work with pytest or unittest
and in PostgreSQL with the runtime role, because they only call public services.

- ``assert_service_contract(ServiceClass)``: keyword-only signatures, DTO/``Page``/primitive
  return annotations and docstrings with Autorização, Erros and Efeitos.
- ``build_service_scenario(Model)``: organizations A/B, an actor allowed in both, an actor denied
  in A, an outsider, records created in each organization and the app disabled on demand.
- ``assert_tenant_isolated``, ``assert_denied_as_not_found``, ``assert_unavailable_when_disabled``,
  ``assert_cas_conflict`` and ``assert_rejects_other_actor`` prove the security properties.

Identities, organizations, roles and memberships come from the public identity and provisioning
services, through the helpers of ``skeleton.testing.people`` (#572). Table permissions, app activation and the example records are written as
fixtures in ``system_context``: they set the precondition an operator would create, and no
service under test runs with that context (#321). Use the scenario inside the project's
isolated test database fixture, never against a shared database.
"""

import dataclasses
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from skeleton.service_api.contract import contract_problems
from skeleton.service_api.errors import Conflict, Forbidden, NotFound, ServiceError, Unavailable

from .people import FIXTURE_PASSWORD, add_member, make_organization, make_person, make_role

__all__ = [
    "ServiceScenario",
    "assert_cas_conflict",
    "assert_denied_as_not_found",
    "assert_rejects_other_actor",
    "assert_service_contract",
    "assert_tenant_isolated",
    "assert_unavailable_when_disabled",
    "build_service_scenario",
]

_MAX_DEPTH = 16


def assert_service_contract(service_class: object) -> None:
    """Fail with every contract problem of a service class at once."""
    problems = contract_problems(service_class)
    if problems:
        name = getattr(service_class, "__qualname__", repr(service_class))
        raise AssertionError(f"{name} violates the service API contract:\n- " + "\n- ".join(problems))


def _expect(error: type[ServiceError], call: Callable[[], object], what: str) -> ServiceError:
    try:
        result = call()
    except error as exc:
        return exc
    except ServiceError as exc:
        raise AssertionError(f"{what}: expected {error.__name__}, got {type(exc).__name__} ({exc.code}).") from exc
    raise AssertionError(f"{what}: expected {error.__name__}, the call returned {result!r}.")


def assert_denied_as_not_found(call: Callable[[], object], *, missing: Callable[[], object] | None = None) -> None:
    """The denied call raises NotFound, indistinguishable from a missing target when given."""
    denied = _expect(NotFound, call, "denied call")
    if missing is not None:
        absent = _expect(NotFound, missing, "missing target")
        if (denied.code, denied.detail) != (absent.code, absent.detail):
            raise AssertionError("A denied target answers differently from a missing one, revealing it exists.")


def assert_unavailable_when_disabled(call: Callable[[], object], *, disabled: Callable[[], Any]) -> None:
    """Inside ``disabled()`` (a context manager such as ``scenario.application_disabled``) the call is Unavailable.

    ``call`` opens its own context (``scenario.caller``): the app is disabled by an administrator first.
    The call runs once before, as a control: with the app enabled it must not be ``Unavailable``,
    or an ``Unavailable`` for any other reason would pass (#321). Another service error in the
    control (a repeated command answering ``Conflict``, say) still proves that the call got past
    the availability check.
    """
    try:
        call()
    except Unavailable as exc:
        raise AssertionError("The call is already Unavailable before disabling the app.") from exc
    except ServiceError:
        pass
    with disabled():
        _expect(Unavailable, call, "call with the provider app disabled")


def assert_rejects_other_actor(call: Callable[[], object]) -> None:
    """A call whose ``actor`` differs from the context actor (or is missing) is Forbidden(code="actor_mismatch").

    Any other ``Forbidden`` (lack of permission) does not prove the check: use a fully
    authorized person as the other actor (#321).
    """
    error = _expect(Forbidden, call, "call with an actor other than the context")
    if error.code != "actor_mismatch":
        raise AssertionError("Forbidden for another reason: use a fully authorized person as the other actor.")


def assert_cas_conflict(
    first: Callable[[], object], second: Callable[[], object], *, reread: Callable[[], object] | None = None
) -> object:
    """Two writes with the same expected revision: the first wins, the second is Conflict(stale_revision).

    With ``reread``, the record read after the first write must equal the one read after the
    conflict: the losing write changed nothing (#321).
    """
    result = first()
    before = reread() if reread is not None else None
    conflict = _expect(Conflict, second, "second write with the same revision")
    if conflict.code != "stale_revision":
        raise AssertionError(f"Expected Conflict(code='stale_revision'), got code {conflict.code!r}.")
    if reread is not None and reread() != before:
        raise AssertionError("The conflicting write changed the record.")
    return result


def _markers(foreign: Iterable[object]) -> tuple[set[UUID], set[str]]:
    identifiers: set[UUID] = set()
    texts: set[str] = set()
    for item in foreign:
        value = getattr(item, "pk", item)
        if isinstance(value, UUID):
            identifiers.add(value)
            texts.add(str(value))
        elif isinstance(value, str) and value:
            texts.add(value)
        else:
            raise TypeError("foreign markers are UUIDs, records or nonempty strings.")
    return identifiers, texts


def _leaks(value: object, identifiers: set[UUID], texts: set[str], depth: int = 0) -> str | None:
    if depth > _MAX_DEPTH:
        return None
    if isinstance(value, UUID):
        return str(value) if value in identifiers else None
    if isinstance(value, str):
        return next((text for text in texts if text in value), None)
    if isinstance(value, tuple | frozenset | list | set):
        return next((leak for item in value if (leak := _leaks(item, identifiers, texts, depth + 1))), None)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        for field in dataclasses.fields(value):
            leak = _leaks(getattr(value, field.name), identifiers, texts, depth + 1)
            if leak:
                return leak
    return None


def assert_tenant_isolated(
    call: Callable[[], object],
    *,
    foreign: Iterable[object],
    allowed_errors: tuple[type[ServiceError], ...] = (NotFound,),
    expected_count: int | None = None,
) -> object:
    """Nothing of the other organization appears in the result, page or error.

    ``foreign`` lists records, UUIDs or distinctive strings (codes, titles) created in the other
    organization; at least one is required. An error is accepted only when it is one of
    ``allowed_errors`` (``NotFound`` by default) and reveals none of them. A count says nothing by
    itself: pass ``expected_count`` to check an ``int`` result (#321).
    """
    identifiers, texts = _markers(foreign)
    if not identifiers and not texts:
        raise TypeError("foreign must list at least one marker of the other organization.")
    try:
        result = call()
    except ServiceError as exc:
        if not isinstance(exc, allowed_errors):
            names = ", ".join(error.__name__ for error in allowed_errors)
            raise AssertionError(f"Expected a result or {names}, got {type(exc).__name__} ({exc.code}).") from exc
        messages = [exc.detail, exc.code, *getattr(exc, "errors", {}).keys()]
        messages += [message for values in getattr(exc, "errors", {}).values() for message in values]
        leak = _leaks(tuple(str(item) for item in messages), identifiers, texts)
        if leak:
            raise AssertionError(f"The error reveals data of another organization: {leak!r}.") from exc
        return exc
    leak = _leaks(result, identifiers, texts)
    if leak:
        raise AssertionError(f"The result leaks data of another organization: {leak!r}.")
    if expected_count is not None and isinstance(result, int) and result != expected_count:
        raise AssertionError(f"Expected count {expected_count}, got {result}: another organization may be counted.")
    return result


@contextmanager
def acting_as(user: Any, organization: Any, *, source: str = "test:service-api") -> Iterator[Any]:
    """Open the request and tenant context of user in organization and yield the actor."""
    from skeleton.tenancy.context import request_context, tenant_context

    with request_context(actor=user, request_id=uuid4(), source=source):
        with tenant_context(organization_id=organization.pk, actor=user, source=source):
            yield user


@dataclass
class ServiceScenario:
    """Organizations A/B and actors for one SecuredRecord model of the app under test.

    - ``member``: member of A and B with TablePermission on every action of the table in both.
    - ``denied``: member of A with no TablePermission on the table (default deny).
    - ``outsider``: active identity without membership.
    - ``admin_a``/``admin_b``: organization owners, used to configure the app.

    For a derived table (``TableSpec.access_parent``, #566) ``model`` is the derived table and
    ``anchor_model`` the exposed table that decides its access: the permissions are granted on the
    anchor table and ``create`` makes anchor records. For an exposed table both are the same.
    """

    model: Any
    app_label: str
    a: Any
    b: Any
    admin_a: Any
    admin_b: Any
    member: Any
    denied: Any
    outsider: Any
    password: str = ""  # The identities' password, for tests that log in (#321).
    anchor_model: Any = None  # The table whose permissions decide (#566); ``model`` when None.

    def __post_init__(self) -> None:
        if self.anchor_model is None:
            self.anchor_model = self.model

    def acting(self, user: Any, organization: Any | None = None) -> Any:
        return acting_as(user, organization or self.a)

    def as_member(self, organization: Any | None = None) -> Any:
        return acting_as(self.member, organization or self.a)

    def as_denied(self) -> Any:
        return acting_as(self.denied, self.a)

    def create(
        self, organization: Any, *, owner: Any | None = None, visibility: str = "organization", **values: Any
    ) -> Any:
        """Persist one record of the anchor table in organization (system context of fixtures, never of the service)."""
        from skeleton.tenancy.context import system_context

        with system_context(reason="fixture:service-api-record", organization_id=organization.pk):
            record = self.anchor_model(
                organization=organization, owner=owner or self.member, visibility=visibility, **values
            )
            record.save()
        return record

    def caller(
        self, function: Callable[[Any], object], *, user: Any | None = None, organization: Any | None = None
    ) -> Callable[[], object]:
        """A zero-argument call of function(actor) inside its own context (member in A by default).

        Contexts cannot nest or switch actors, so every assertion helper receives such callables.
        """

        def call() -> object:
            with acting_as(user or self.member, organization or self.a) as actor:
                return function(actor)

        return call

    @contextmanager
    def application_disabled(self, organization: Any | None = None) -> Iterator[None]:
        """Disable the app (and its dependents) in organization, A by default, and enable it again after."""
        organization = organization or self.a
        admin = self.admin_a if organization.pk == self.a.pk else self.admin_b
        with acting_as(admin, organization):
            _set_enabled(self.app_label, admin, enabled=False)
        try:
            yield
        finally:
            with acting_as(admin, organization):
                _set_enabled(self.app_label, admin, enabled=True)


def _set_enabled(app_label: str, admin: Any, *, enabled: bool) -> None:
    from skeleton.system.app_registry import dependent_app_labels, is_library, required_app_labels

    if is_library(app_label):
        # A library follows its dependents (#792): the test consumer of library_consumer() plays one.
        from .applications import consumer_of

        app_label = consumer_of(app_label)
    if _set_suite_enabled(app_label, admin, enabled=enabled):
        return
    if enabled:
        order = [*required_app_labels(app_label), app_label]
    else:
        order = [*_dependents_first(dependent_app_labels(app_label)), app_label]
    for label in order:
        _switch_app(label, admin, enabled=enabled)


def _switch_app(app_label: str, admin: Any, *, enabled: bool) -> None:
    from skeleton.system.applications import application_state, configure_application

    state = application_state(app_label)
    if state["enabled"] != enabled:
        configure_application(
            app_label, user=admin, enabled=enabled, configuration=state["configuration"], revision=state["revision"]
        )


def _dependents_first(labels: Iterable[str]) -> list[str]:
    """``labels`` in an order that switches them off: an app before every app of ``labels`` it requires."""
    from skeleton.system.app_registry import dependent_app_labels

    remaining, order = set(labels), []
    while remaining:
        ready = sorted(label for label in remaining if not set(dependent_app_labels(label)) & remaining)
        order.extend(ready or sorted(remaining))  # A cycle is refused by validate_dependencies; never loop.
        remaining -= set(ready or remaining)
    return order


def _outside_dependents(app_label: str) -> list[str]:
    """For a required member of a suite, the apps outside the suite that depend on any member (#1402).

    Switching the member off switches the whole suite off, and the core refuses that while one of
    these is on: they go off first, the dependents of a dependent before it. Empty otherwise.
    """
    from skeleton.system.app_registry import dependent_app_labels, suite_member_labels, suite_of
    from skeleton.system.suites import is_required_member

    suite = suite_of(app_label)
    if suite is None or not is_required_member(app_label):
        return []
    members = set(suite_member_labels(suite).values())
    found = {dependent for member in members for dependent in dependent_app_labels(member)} - members
    return _dependents_first(found)


def _switched_off_with(app_label: str) -> list[str]:
    """``app_label`` and every app that switching it off switches off too, each after what it requires.

    Its dependents; for a required member of a suite, also the other members and the apps outside
    the suite that depend on one (#1402). The slot kit switches back on the ones that were on.
    """
    from skeleton.system.app_registry import dependent_app_labels, suite_member_labels, suite_of
    from skeleton.system.suites import is_required_member

    labels = [app_label]
    suite = suite_of(app_label)
    outside: list[str] = []
    if suite is not None and is_required_member(app_label):
        labels.extend(suite_member_labels(suite).values())  # They come back on with app_label.
        outside = _outside_dependents(app_label)
    labels.extend(dependent_app_labels(app_label))
    labels.extend(reversed(outside))
    return list(dict.fromkeys(labels))


def _set_suite_enabled(app_label: str, admin: Any, *, enabled: bool) -> bool:
    """A required member of a suite is switched with its suite (#1150); True when it was."""
    from skeleton.system.app_registry import suite_of
    from skeleton.system.suites import configure_suite, is_required_member, suite_state

    suite = suite_of(app_label)
    if suite is None:
        return False
    state = suite_state(suite.suite_id)
    if is_required_member(app_label):
        if state["enabled"] != enabled:
            if not enabled:
                # The core refuses a suite off while an app outside it depends on a member (#1402).
                for label in _outside_dependents(app_label):
                    _switch_app(label, admin, enabled=False)
            configure_suite(suite.suite_id, user=admin, enabled=enabled, revision=state["revision"])
        return True
    if enabled and not state["enabled"]:
        configure_suite(suite.suite_id, user=admin, enabled=True, revision=state["revision"])
    return False


def build_service_scenario(model: Any, *, slug: str = "service-contract") -> ServiceScenario:
    """Create identities, organizations A/B, grants and enable the app of model in both.

    A derived table (#566) receives its permissions on its anchor table, never on itself.
    """
    from skeleton.access.derivation import access_route
    from skeleton.access.models import Action, TablePermission
    from skeleton.system.models import TableDefinition
    from skeleton.system.synchronization import sync_table_catalog
    from skeleton.tenancy.context import system_context

    users = {
        name: make_person(email=f"{name}@{slug}.example.test", password=FIXTURE_PASSWORD)
        for name in ("admin-a", "admin-b", "member", "denied", "outsider")
    }
    a = make_organization(owner=users["admin-a"], slug=f"{slug}-a", name="Service contract A")
    b = make_organization(owner=users["admin-b"], slug=f"{slug}-b", name="Service contract B")
    route = access_route(model)
    anchor: Any = route.anchor if route is not None else model
    sync_table_catalog()
    table = TableDefinition.objects.get(model_label=anchor._meta.label_lower)
    for organization in (a, b):
        contract = make_role(organization=organization, code="service-contract", name="Service contract")
        with system_context(reason="fixture:service-api-grants", organization_id=organization.pk):
            for action in Action.values:
                TablePermission(organization=organization, role=contract, table=table, action=action).save()
        add_member(organization=organization, user=users["member"])
        add_member(organization=organization, user=users["member"], role_code="service-contract")
        if organization.pk == a.pk:
            add_member(organization=organization, user=users["denied"])
    for organization, admin in ((a, users["admin-a"]), (b, users["admin-b"])):
        with acting_as(admin, organization):
            _set_enabled(model._meta.app_label, admin, enabled=True)
    return ServiceScenario(
        model=model,
        app_label=model._meta.app_label,
        a=a,
        b=b,
        admin_a=users["admin-a"],
        admin_b=users["admin-b"],
        member=users["member"],
        denied=users["denied"],
        outsider=users["outsider"],
        password=FIXTURE_PASSWORD,
        anchor_model=anchor,
    )
