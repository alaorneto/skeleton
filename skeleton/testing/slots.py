"""Contract test kit for contributions to interface slots (#1050, #1054; docs/testing.md).

An app that contributes to a slot of another app (``skeleton.system.slots.contribute``) proves
the minimum contract of its contribution with one call, on PostgreSQL with the runtime role:

```python
def test_loyalty_highlight(scenario):
    assert_slot_contract(
        "crm.loyalty",
        scenario=scenario,  # build_service_scenario(...): organizations A/B, admin_a, member, denied
        subject_factory=lambda organization: {"customer_id": make_customer(organization).pk},
        allowed_actor=scenario.member,
        denied_actor=scenario.denied,
    )
```

``assert_slot_contract`` runs the steps of ``SLOT_CONTRACT_STEPS`` in order and stops at the
first that fails, with a ``SlotContractError`` (an ``AssertionError``) naming the step. A deferred
panel (``deferred=True``, #1166) is looked at once loaded; step 6 proves that the page never runs
its ``context`` and that its route isolates the failure, and the step of ``DEFERRED_PANEL_STEPS``
that the route keeps the guard.
``isolated_slots()`` keeps what a test declares or contributes out of the next test;
``resolve_slot_for`` and ``render_slot_for`` resolve or draw a slot as a person in an
organization, in the context of the slot's audience (member or portal).

Only public services and the core's own drawing run: apps are switched off and on by the
administrator of A through ``configure_application``, the contexts are the ones a request
opens, and nothing here opens ``system_context``. Tests only; production never imports it.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from html.parser import HTMLParser
from types import ModuleType
from typing import Any, NoReturn
from urllib.parse import urlsplit
from uuid import UUID, uuid4

__all__ = [
    "DEFERRED_PANEL_STEPS",
    "SLOT_CONTRACT_STEPS",
    "ForcedSlotFailure",
    "SlotContractError",
    "assert_slot_contract",
    "isolated_slots",
    "render_slot_for",
    "resolve_slot_for",
]

SLOT_CONTRACT_STEPS = {
    0: "the slot and the contribution pass skeleton.E055 and skeleton.E056",
    1: "allowed_actor sees the contribution, with data of the slot's kind",
    2: "denied_actor does not see it",
    3: "the contributing app disabled hides it; enabled again shows it",
    4: "the owner app disabled leaves the slot empty",
    5: "in organization B, a subject of A shows nothing",
    6: "a context that raises never takes the page down",
    7: "links carry only the organization and the subject's sysid values",
}
# The step only a deferred panel runs (#1166), after the others: (*SLOT_CONTRACT_STEPS, *DEFERRED_PANEL_STEPS).
DEFERRED_PANEL_STEPS = {8: "a deferred panel loads only through its route, which keeps the guard"}
_STEPS = {**SLOT_CONTRACT_STEPS, **DEFERRED_PANEL_STEPS}
# The test page of step 6, mounted in front of the project's URLconf for one request.
PAGE_PATH = "slot-contract/"
_LINK_ATTRIBUTES = frozenset({"href", "src", "action", "formaction"})
_UUID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class SlotContractError(AssertionError):
    """A step of ``assert_slot_contract`` failed; ``step`` is its number in ``SLOT_CONTRACT_STEPS``."""

    def __init__(self, contribution: str, step: int, detail: str) -> None:
        self.contribution = contribution
        self.step = step
        super().__init__(f"Slot contract of {contribution}, step {step} ({_STEPS[step]}): {detail}")


class ForcedSlotFailure(RuntimeError):
    """What the ``context`` patched by step 6 raises: an error of the app, never a refusal."""


@contextmanager
def isolated_slots(*, keep_existing: bool = True) -> Iterator[None]:
    """Slots and contributions start as copies of the registered ones (empty without ``keep_existing``).

    What the test declares, contributes or removes is dropped when the block ends, even when the
    test fails, and the "logged once" memory of incompatible contributions starts empty.
    """
    from skeleton.system import slots

    originals = (slots._slots, slots._contributions, slots._warned)
    slots._slots = dict(originals[0]) if keep_existing else {}
    slots._contributions = dict(originals[1]) if keep_existing else {}
    slots._warned = set()
    try:
        yield
    finally:
        slots._slots, slots._contributions, slots._warned = originals


@contextmanager
def _acting(slot_name: str, actor: Any, organization: Any) -> Iterator[Any]:
    """The context a screen of the slot runs in: the portal for an external slot, the tenant otherwise."""
    from skeleton.system.slots import get_slot

    from .external import acting_external
    from .service_api import acting_as

    slot = get_slot(slot_name)
    if slot is not None and slot.audience == "external":
        with acting_external(actor, organization) as user:
            yield user
    else:
        with acting_as(actor, organization, source="test:slots") as user:
            yield user


def _request(actor: Any) -> Any:
    from django.test import RequestFactory

    request = RequestFactory().get("/")
    request.user = actor
    return request


def resolve_slot_for(slot_name: str, *, actor: Any, organization: Any, **subject: UUID) -> tuple[Any, ...]:
    """The ``SlotItem`` tuple ``actor`` sees in ``slot_name`` in ``organization``, as a screen would.

    Opens the context of the slot's audience (``acting_as`` or ``acting_external``) and a fresh
    request, so every call runs the contributions again. Call it outside any open context.
    """
    from skeleton.web.slots import resolve_slot

    with _acting(slot_name, actor, organization) as user:
        return resolve_slot(_request(user), slot_name, load_deferred=False, **subject)


def render_slot_for(slot_name: str, *, actor: Any, organization: Any, **subject: UUID) -> str:
    """The HTML ``{% render_slot %}`` draws for ``actor`` in ``organization`` (``""`` when nothing shows)."""
    from skeleton.web.slots import render_slot_html

    with _acting(slot_name, actor, organization) as user:
        return str(render_slot_html(_request(user), slot_name, load_deferred=False, **subject))


@dataclasses.dataclass(frozen=True)
class _Look:
    """What one person saw in one organization: this contribution's item, the slot's HTML, the failures logged."""

    item: Any
    items: tuple[Any, ...]
    html: str
    failures: tuple[logging.LogRecord, ...]


class _FailureHandler(logging.Handler):
    def __init__(self, name: str, events: frozenset[str]) -> None:
        super().__init__(logging.ERROR)
        self.name_ = name
        self.events = events
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "event", "") in self.events and getattr(record, "reason_code", "") == self.name_:
            self.records.append(record)


@contextmanager
def _failures(name: str) -> Iterator[list[logging.LogRecord]]:
    """The failures of contribution ``name`` logged by the slots (``context``, ``visible``, the panel)."""
    from skeleton.system.slots import _FAILED_VISIBLE_EVENT
    from skeleton.web.slots import FAILED_EVENT

    logger = logging.getLogger("skeleton.security")
    handler = _FailureHandler(name, frozenset({FAILED_EVENT, _FAILED_VISIBLE_EVENT}))
    level, disabled = logger.level, logger.disabled
    logger.addHandler(handler)
    logger.disabled = False
    if not logger.isEnabledFor(logging.ERROR):
        logger.setLevel(logging.ERROR)
    try:
        yield handler.records
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        logger.disabled = disabled


def _look(slot_name: str, name: str, *, actor: Any, organization: Any, subject: Mapping[str, UUID]) -> _Look:
    from skeleton.web.slots import render_slot_html, resolve_slot

    with _failures(name) as failures, _acting(slot_name, actor, organization) as user:
        request = _request(user)
        # A deferred panel is looked at as the person sees it once its region loaded (#1166).
        html = str(render_slot_html(request, slot_name, load_deferred=True, **subject))
        items = resolve_slot(request, slot_name, load_deferred=True, **subject)  # Kept: context ran once.
    item = next((found for found in items if found.contribution.name == name), None)
    return _Look(item, items, html, tuple(failures))


@contextmanager
def _alone(name: str, slot_name: str) -> Iterator[None]:
    """Set the other contributions to the slot aside: their links, failures and the slot's limit stay out."""
    from skeleton.system import slots

    original = slots._contributions
    slots._contributions = {key: value for key, value in original.items() if value.slot != slot_name or key == name}
    try:
        yield
    finally:
        slots._contributions = original


@contextmanager
def _context_raising(name: str) -> Iterator[None]:
    from skeleton.system import slots

    registry = slots._contributions
    original = registry[name]

    def forced(**kwargs: Any) -> NoReturn:
        raise ForcedSlotFailure("forced by assert_slot_contract")

    registry[name] = dataclasses.replace(original, context=forced)
    try:
        yield
    finally:
        registry[name] = original


def _switch_label(app_label: str) -> str:
    """The app whose activation switches ``app_label``: the test consumer for a first-party library."""
    from skeleton.system.app_registry import is_library

    from .applications import consumer_of

    return consumer_of(app_label) if is_library(app_label) else app_label


@contextmanager
def _app_disabled(scenario: Any, app_label: str) -> Iterator[None]:
    """Disable ``app_label`` (and its dependents) in A as A's administrator; enable again what was enabled.

    A required member of a suite goes off with its suite, after the apps outside the suite that
    depend on a member (#1402); they all come back on afterwards.
    """
    from skeleton.system.applications import application_state

    from .service_api import _set_enabled, _switched_off_with, acting_as

    label = _switch_label(app_label)
    labels = _switched_off_with(label)
    with acting_as(scenario.admin_a, scenario.a):
        enabled = [item for item in labels if application_state(item)["enabled"]]
    with acting_as(scenario.admin_a, scenario.a):
        _set_enabled(label, scenario.admin_a, enabled=False)
    try:
        yield
    finally:
        for item in enabled:
            with acting_as(scenario.admin_a, scenario.a):
                _set_enabled(item, scenario.admin_a, enabled=True)


def _hint(look: _Look, kind: str) -> str:
    if look.failures:
        classes = ", ".join(sorted({str(getattr(record, "error_class", "?")) for record in look.failures}))
        events = ", ".join(sorted({str(getattr(record, "event", "?")) for record in look.failures}))
        return (
            f"the rendering logged {events} ({classes}): context or visible raised, context returned data "
            f"that does not fit a {kind} slot, a link did not resolve or the panel template failed."
        )
    return (
        "it was filtered out without an error: check that both apps are active in the organization, that "
        "the gate (table_key/action or capability) lets the person through, that visible returns True and "
        "that context returns data (None hides a highlight, a notice or a panel) instead of a refusal."
    )


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.links.extend(value for key, value in attrs if key in _LINK_ATTRIBUTES and value)


def _link_problem(link: str, organization_id: UUID, subject: Mapping[str, UUID], *, generated: bool) -> str | None:
    """Why ``link`` carries more than the organization and the subject's sysid values, or ``None``."""
    from django.urls import Resolver404, resolve

    if link.startswith("#"):
        return None
    parts = urlsplit(link)
    if parts.query:
        return f"{link!r} carries a query string; a link carries only the route's sysid values"
    if parts.scheme or parts.netloc:
        known = {str(organization_id), *(str(value) for value in subject.values())}
        if parts.scheme in ("mailto", "tel") or known & set(_UUID_TEXT.findall(link)):
            return f"{link!r} sends data of the organization or the subject outside the instance"
        return None
    try:
        match = resolve(parts.path)
    except Resolver404:
        return f"{link!r} does not resolve to a route of the instance" if generated else None
    found = match.kwargs.get("organization_id")
    if found is not None and str(found) != str(organization_id):
        return f"{link!r} points to another organization"
    if generated:
        values = {str(value) for value in subject.values()}
        extra = [key for key, value in match.kwargs.items() if key != "organization_id" and str(value) not in values]
        if extra:
            return f"{link!r} carries {extra}, which are not the subject's sysid values"
    return None


def _links_problem(look: _Look, organization_id: UUID, subject: Mapping[str, UUID]) -> str | None:
    for url in look.item.urls:
        if url and (problem := _link_problem(url, organization_id, subject, generated=True)):
            return problem
    parser = _Links()
    parser.feed(look.html)
    for link in parser.links:
        if problem := _link_problem(link, organization_id, subject, generated=False):
            return problem
    return None


def _page_view(slot: Any, subject: Mapping[str, UUID], seen: list[tuple[Any, ...]]) -> Callable[..., Any]:
    """A screen of the owner app that draws only this slot, like a template with ``{% render_slot %}``."""
    from django.http import HttpResponse
    from django.template import engines

    from skeleton.web.slots import resolve_slot
    from skeleton.web.views import portal_page, tenant_page

    arguments = " ".join(f"{name}=subject.{name}" for name in slot.subject)
    base = "skeleton/portal/base.html" if slot.audience == "external" else "skeleton/web/base.html"
    source = (
        f'{{% extends "{base}" %}}{{% load skeleton_slots %}}{{% block title %}}Slot contract{{% endblock %}}'
        f"{{% block content %}}{{% render_slot slot_name {arguments} %}}{{% endblock %}}"
    )

    def view(request: Any, organization_id: UUID) -> Any:
        html = engines["django"].from_string(source).render({"slot_name": slot.name, "subject": subject}, request)
        seen.append(
            resolve_slot(request, slot.name, load_deferred=False, **subject)
        )  # Kept on the request: no second run.
        return HttpResponse(html)

    if slot.audience == "external":
        return portal_page(view)
    return tenant_page()(view)


@contextmanager
def _page_urlconf(view: Callable[..., Any], *, external: bool) -> Iterator[str]:
    """The project's URLconf with the test page in front of it, for the block; yields the page's route."""
    from importlib import import_module

    from django.conf import settings
    from django.test.utils import override_settings
    from django.urls import path

    from skeleton.tenancy.routing import ORG

    current = settings.ROOT_URLCONF
    original = import_module(current) if isinstance(current, str) else current
    route = f"portal/<uuid:organization_id>/{PAGE_PATH}" if external else f"{ORG}{PAGE_PATH}"
    name = f"skeleton_testing_slot_page_{uuid4().hex}"
    module = ModuleType(name)
    module.urlpatterns = [path(route, view), *original.urlpatterns]  # type: ignore[attr-defined]
    for handler in ("handler400", "handler403", "handler404", "handler500"):
        if hasattr(original, handler):
            setattr(module, handler, getattr(original, handler))
    sys.modules[name] = module
    try:
        with override_settings(ROOT_URLCONF=name):
            yield route
    finally:
        sys.modules.pop(name, None)


def _page(slot: Any, name: str, *, actor: Any, organization: Any, subject: Mapping[str, UUID]) -> tuple[int, str, Any]:
    """Request the test page with ``context`` raising; the status, the HTML and this contribution's item."""
    from django.test import Client

    seen: list[tuple[Any, ...]] = []
    external = slot.audience == "external"
    with _page_urlconf(_page_view(slot, subject, seen), external=external), _context_raising(name):
        client = Client()
        client.force_login(actor)
        prefix = f"/portal/{organization.pk}/" if external else f"/o/{organization.pk}/"
        response = client.get(prefix + PAGE_PATH)
    items = seen[0] if seen else ()
    item = next((found for found in items if found.contribution.name == name), None)
    return response.status_code, response.content.decode(), item


def _fragment(
    slot: Any, name: str, *, actor: Any, organization: Any, subject: Mapping[str, UUID], extra: str = ""
) -> tuple[int, str]:
    """Request the route of a deferred panel (#1166) as ``actor``; the status and the HTML."""
    from django.test import Client
    from django.urls import reverse
    from django.utils.http import urlencode

    url = reverse("web:slot-panel", kwargs={"organization_id": organization.pk, "slot": slot.name, "name": name})
    query = urlencode([(key, str(subject[key])) for key in slot.subject]) + extra
    client = Client()
    client.force_login(actor)
    response = client.get(f"{url}?{query}", headers={"X-Skeleton-Fragment": "1"})
    return response.status_code, response.content.decode()


def _deferred_page(contribution_name: str, slot: Any, *, actor: Any, organization: Any, subject: Any) -> None:
    """Step 6 of a deferred panel: the page draws its region without running ``context``; the route isolates it."""
    try:
        with _failures(contribution_name) as failures:
            status, _html, item = _page(
                slot, contribution_name, actor=actor, organization=organization, subject=subject
            )
    except Exception as error:
        raise SlotContractError(
            contribution_name, 6, f"the test page raised {type(error).__name__}: {error}"
        ) from error
    if status != 200:
        raise SlotContractError(contribution_name, 6, f"the test page answered {status}, not 200.")
    if item is None or not item.deferred_url or item.data is not None:
        raise SlotContractError(contribution_name, 6, "the deferred panel is not on the page as a region to load.")
    if failures:
        raise SlotContractError(contribution_name, 6, "the page ran the context of a deferred panel.")
    with _failures(contribution_name) as failures, _context_raising(contribution_name):
        status, html = _fragment(slot, contribution_name, actor=actor, organization=organization, subject=subject)
    if status != 200 or not html.strip():
        raise SlotContractError(
            contribution_name, 6, f"the route of the failed panel answered {status} without the neutral box."
        )
    if not failures:
        raise SlotContractError(
            contribution_name, 6, "the failure was not logged as slots.contribution_failed for this contribution."
        )


def _deferred_guard(contribution_name: str, slot: Any, scenario: Any, allowed: Any, denied: Any, subject: Any) -> None:
    """Step 8: the route answers the allowed person and nobody else, with nothing but the subject."""
    status, html = _fragment(slot, contribution_name, actor=allowed, organization=scenario.a, subject=subject)
    if status != 200 or not html.strip():
        raise SlotContractError(contribution_name, 8, f"the route answered {status} to allowed_actor.")
    status, _html = _fragment(slot, contribution_name, actor=denied, organization=scenario.a, subject=subject)
    if status != 404:
        raise SlotContractError(contribution_name, 8, f"the route answered {status} to denied_actor, not 404.")
    status, _html = _fragment(
        slot, contribution_name, actor=allowed, organization=scenario.a, subject=subject, extra="&next=%2F"
    )
    if status != 404:
        raise SlotContractError(contribution_name, 8, "the route accepted a parameter outside the subject.")
    status, html = _fragment(slot, contribution_name, actor=allowed, organization=scenario.b, subject=subject)
    if status == 200 and (html.strip() or str(scenario.a.pk) in html):
        raise SlotContractError(
            contribution_name, 8, "in organization B, the route shows the panel for a subject of A."
        )


def assert_slot_contract(
    contribution_name: str,
    *,
    scenario: Any,
    subject_factory: Callable[[Any], Mapping[str, UUID]],
    allowed_actor: Any,
    denied_actor: Any,
) -> tuple[int, ...]:
    """Prove the contract of one contribution, step by step (``SLOT_CONTRACT_STEPS``); return the steps run.

    ``scenario`` has organizations ``a`` and ``b`` and the administrator ``admin_a`` (``build_service_scenario``
    or ``external_scenario``); both apps are open and active in A and B. ``subject_factory(organization)``
    creates the subject of the slot in that organization and returns its ``sysid`` values by the
    slot's subject names. ``allowed_actor`` sees the contribution in A **and** in B (with a subject
    of B); ``denied_actor`` is a person of A whom the gate or the contributor's service API
    refuses. Steps 3 and 4 are skipped for the core's own app (always effective). A contribution
    with neither ``context`` nor ``visible`` (a bare action or tab) shows wherever its gate lets the
    person through: in step 5 its link must then be the one of organization B. The other
    contributions to the slot are set aside while the contract runs. Call it outside any open
    context; it raises ``SlotContractError`` at the first step that fails.
    """
    from skeleton.system.slots import CORE_OWNER, get_contribution, get_slot

    contribution = get_contribution(contribution_name)
    if contribution is None:
        raise SlotContractError(contribution_name, 0, "no contribution is registered under this name.")
    slot = get_slot(contribution.slot)
    if slot is None:
        raise SlotContractError(
            contribution_name,
            0,
            f"the slot {contribution.slot} is not declared: install the owner app in the test project "
            "(a contribution to a slot nobody declares stays inert).",
        )
    _check_declarations(contribution, slot)
    subject_a = _subject(contribution_name, slot, subject_factory, scenario.a)
    steps = [0]
    with _alone(contribution_name, slot.name):

        def look(step: int, actor: Any, organization: Any, subject: Mapping[str, UUID]) -> _Look:
            try:
                return _look(slot.name, contribution_name, actor=actor, organization=organization, subject=subject)
            except AssertionError:
                raise
            except Exception as error:
                raise SlotContractError(
                    contribution_name, step, f"resolving the slot raised {type(error).__name__}: {error}"
                ) from error

        # 1. The allowed person sees it, and nothing about it was logged as a failure.
        seen = look(1, allowed_actor, scenario.a, subject_a)
        if seen.item is None or seen.failures:
            raise SlotContractError(
                contribution_name, 1, f"allowed_actor does not see it in organization A: {_hint(seen, slot.kind)}"
            )
        steps.append(1)

        # 2. Default deny: the gate or the contributor's own service refuses the denied person.
        if look(2, denied_actor, scenario.a, subject_a).item is not None:
            raise SlotContractError(
                contribution_name,
                2,
                "denied_actor sees it: context (or visible) must authorize through the contributing app's "
                "service API, or the contribution must declare the gate (table_key/action or capability).",
            )
        steps.append(2)

        # 3. The contributing app disabled in A hides it; enabled again shows it.
        if contribution.owner_app != CORE_OWNER:
            with _app_disabled(scenario, contribution.owner_app):
                if look(3, allowed_actor, scenario.a, subject_a).item is not None:
                    raise SlotContractError(
                        contribution_name, 3, f"it is still visible with {contribution.owner_app} disabled in A."
                    )
            if look(3, allowed_actor, scenario.a, subject_a).item is None:
                raise SlotContractError(
                    contribution_name, 3, f"it does not come back with {contribution.owner_app} enabled again."
                )
            steps.append(3)

        # 4. The owner app disabled in A leaves the slot empty.
        if slot.owner_app != CORE_OWNER:
            with _app_disabled(scenario, slot.owner_app):
                found = look(4, allowed_actor, scenario.a, subject_a)
                if found.items or found.html:
                    raise SlotContractError(
                        contribution_name, 4, f"the slot still draws with {slot.owner_app} disabled in A."
                    )
            if look(4, allowed_actor, scenario.a, subject_a).item is None:
                raise SlotContractError(
                    contribution_name, 4, f"it does not come back with {slot.owner_app} enabled again."
                )
            steps.append(4)

        # 5. Organization B: seen with a subject of B (the control), nothing with a subject of A.
        subject_b = _subject(contribution_name, slot, subject_factory, scenario.b)
        if look(5, allowed_actor, scenario.b, subject_b).item is None:
            raise SlotContractError(
                contribution_name,
                5,
                "precondition: allowed_actor must see it in organization B with a subject of B (activate both "
                "apps in B and give the person the same access there); otherwise this step proves nothing.",
            )
        crossed = look(5, allowed_actor, scenario.b, subject_a)
        if str(scenario.a.pk) in crossed.html:
            raise SlotContractError(contribution_name, 5, "the slot drawn in B mentions organization A.")
        if crossed.item is not None:
            bare = contribution.context is None and contribution.visible is None
            problem = _links_problem(crossed, scenario.b.pk, subject_a) if bare else None
            if not bare or problem:
                raise SlotContractError(
                    contribution_name,
                    5,
                    problem
                    or "it shows in organization B for a subject of A: context (or visible) must read the subject "
                    "through the contributing app's service API, in the organization of the context.",
                )
        steps.append(5)

        # 6. A context that raises: the page answers 200 and the contribution is gone (a panel: the neutral box).
        deferred = contribution.deferred is True and slot.kind == "panel" and slot.audience == "member"
        if deferred:
            _deferred_page(contribution_name, slot, actor=allowed_actor, organization=scenario.a, subject=subject_a)
        else:
            try:
                with _failures(contribution_name) as failures:
                    status, html, item = _page(
                        slot, contribution_name, actor=allowed_actor, organization=scenario.a, subject=subject_a
                    )
            except Exception as error:
                raise SlotContractError(
                    contribution_name, 6, f"the test page raised {type(error).__name__}: {error}"
                ) from error
            if status != 200:
                raise SlotContractError(contribution_name, 6, f"the test page answered {status}, not 200.")
            if item is not None:
                raise SlotContractError(contribution_name, 6, "the contribution is still on the page.")
            if not failures:
                raise SlotContractError(
                    contribution_name,
                    6,
                    "the failure was not logged as slots.contribution_failed for this contribution.",
                )
            frame = "slot-" + contribution_name.replace(".", "-").replace("_", "-")
            if slot.kind == "panel" and f'id="{frame}"' not in html:
                raise SlotContractError(contribution_name, 6, "the failed panel does not show the neutral box.")
        steps.append(6)

        # 7. The links of step 1 carry only the organization and the subject's sysid values.
        problem = _links_problem(seen, scenario.a.pk, subject_a)
        if problem:
            raise SlotContractError(contribution_name, 7, problem)
        steps.append(7)

        # 8. A deferred panel: its route answers the allowed person only, with nothing but the subject.
        if deferred:
            _deferred_guard(contribution_name, slot, scenario, allowed_actor, denied_actor, subject_a)
            steps.append(8)
    return tuple(steps)


def _check_declarations(contribution: Any, slot: Any) -> None:
    """Step 0: what skeleton.E055 and skeleton.E056 would say, for this slot and this contribution."""
    from django.apps import apps

    from skeleton.system.app_registry import all_apps
    from skeleton.system.checks.slots import contribution_problems, slot_problems
    from skeleton.system.slots import CORE_OWNER

    installed = {config.label for config in apps.get_app_configs()} | {CORE_OWNER}
    installed |= {manifest.app_label for manifest in all_apps()}
    problems = [*slot_problems(slot, installed), *contribution_problems(contribution, slot, installed)]
    if problems:
        detail = "; ".join(message for message, _hint_text in problems)
        raise SlotContractError(contribution.name, 0, detail + ".")


def _subject(name: str, slot: Any, factory: Callable[[Any], Mapping[str, UUID]], organization: Any) -> dict[str, UUID]:
    from skeleton.system.slots import subject_values

    try:
        return subject_values(slot, dict(factory(organization)))
    except ValueError as error:
        raise SlotContractError(name, 0, f"subject_factory returned a subject that does not fit: {error}") from error
