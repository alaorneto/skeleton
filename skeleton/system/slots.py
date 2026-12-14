"""Interface slots: places an app reserves on its own screens for other apps to fill (#1050, #1051).

An app declares a ``Slot`` (``declare_slot``) in ``AppConfig.ready()``; any app registers a
``SlotContribution`` (``contribute``) to it **by the slot's name only**, without importing the owner
app. A contribution to a slot that no installed app declares is kept and stays inert: it shows up
the day the owner app is installed and effective. Names are ``"<owner_app>.<slug>"``, like the
dashboard widgets; registering the same object again is accepted (a second ``ready()``), another
object under the same name is refused with ``ImproperlyConfigured``.

``visible_contributions(slot_name, *, user, subject)`` returns, for the person of the current
context, the contributions they may see: both apps effective in the organization, the optional
gate passed (``skeleton.system.gates``, read once per request) and the contribution's own
``visible`` callable true. It never runs ``context``: the rendering does (``skeleton/web``).
The gate and ``visible`` only hide; each contribution authorizes through its own app's service
API when its ``context`` runs. Nothing here opens ``system_context``, queries a model of an app
or imports the owner app; ``subject`` carries only ``UUID`` values, never personal data.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.core.exceptions import ImproperlyConfigured, PermissionDenied

__all__ = [
    "AUDIENCES",
    "CORE_OWNER",
    "HIGHLIGHT_LIMIT",
    "KINDS_WITH_CONTEXT",
    "KINDS_WITH_TEMPLATE",
    "KINDS_WITH_URL",
    "MAX_SLOT_LIMIT",
    "METHODS",
    "SLOT_KINDS",
    "TONES",
    "Highlight",
    "Notice",
    "Slot",
    "SlotContribution",
    "SlotItem",
    "contribute",
    "contributions",
    "declare_slot",
    "declared_slots",
    "get_contribution",
    "get_slot",
    "kind_mismatch",
    "slot_contributions",
    "subject_values",
    "uncontribute",
    "unregister_slot",
    "visible_among",
    "visible_contributions",
]

SLOT_KINDS = ("highlight", "notice", "panel", "action", "tab")
AUDIENCES = ("member", "external")
TONES = ("neutral", "info", "success", "warning", "danger")
METHODS = ("get", "post")
# Which kinds take which part of a contribution (checked by visible_contributions and the checks).
KINDS_WITH_TEMPLATE = ("panel",)
KINDS_WITH_URL = ("action", "tab")
KINDS_WITH_CONTEXT = ("highlight", "notice", "panel")
MAX_SLOT_LIMIT = 50
HIGHLIGHT_LIMIT = 3  # A highlight contribution returns one Highlight or a tuple of up to three.
# The owner of the slots and contributions the core itself declares ("skeleton.<slug>"): always effective.
CORE_OWNER = "skeleton"

_NAME = re.compile(r"(?P<owner>[a-z][a-z0-9_]*)\.(?P<slug>[a-z0-9_]{1,40})")
_FAILED_VISIBLE_EVENT = "slots.visible_failed"
_MISMATCH_EVENT = "slots.incompatible_contribution"


@dataclass(frozen=True)
class Slot:
    """A place on a screen of ``owner_app`` that other apps fill; ``name`` is ``"<owner_app>.<slug>"``.

    ``subject`` names the parameters the screen passes, all ``sysid`` values (``("customer_id",)``).
    ``label`` documents the slot (introspection); ``limit`` is the most contributions drawn (1..50).
    ``audience`` is ``"member"`` (organization screens) or ``"external"`` (portal screens).
    """

    name: str
    owner_app: str
    kind: str
    subject: tuple[str, ...]
    label: Any
    audience: str = "member"
    limit: int = 12
    description: Any = ""


@dataclass(frozen=True)
class SlotContribution:
    """What one app adds to a slot of another; ``name`` is ``"<owner_app>.<slug>"`` of the contributor.

    ``slot`` is the slot's name as text: the slot need not exist. ``context(*, request, actor,
    **subject)`` returns the data of the kind (``Highlight``, ``Notice``, a mapping for a panel) and
    authorizes through the contributor's service API. ``visible(*, actor, **subject)`` may only
    hide. ``template`` is for panels; ``url_name`` (with ``method``) for actions and tabs, resolved
    with the organization and the subject's ``sysid`` values only. The optional gate works like a
    menu entry: ``(table_key, action)`` or ``capability``. ``deferred`` (#1166, member panels only)
    draws a placeholder on the page and runs ``context`` in a request of its own, after the page.
    ``icon`` (a concept of ``skeleton.common.icons.CONCEPT_ICONS``) and ``icon_svg`` (the path,
    inside the app package, of a 24×24 stroke icon, #842) give the icon of a shortcut (#1289),
    never both together; slots that do not draw icons ignore them.
    """

    slot: str
    name: str
    owner_app: str
    label: Any
    order: int = 100
    context: Callable[..., Any] | None = None
    visible: Callable[..., bool] | None = None
    template: str = ""
    url_name: str = ""
    method: str = "get"
    table_key: str = ""
    action: str = "read"
    capability: str = ""
    deferred: bool = False
    icon: str = ""
    icon_svg: str = ""


@dataclass(frozen=True)
class Highlight:
    """What ``context`` returns in a ``highlight`` slot (one, or a tuple of up to three).

    ``href_name`` is a route of the contributor's own app; its arguments are only the subject's
    values named in ``href_args``.
    """

    label: Any
    value: Any
    unit: str = ""
    tone: str = "neutral"
    detail: Any = ""
    href_name: str = ""
    href_args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check_tone(self.tone)
        _check_href_args(self.href_args)


@dataclass(frozen=True)
class Notice:
    """What ``context`` returns in a ``notice`` slot; ``tone`` is always shown with text."""

    tone: str
    title: Any
    text: Any = ""
    href_name: str = ""
    href_args: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check_tone(self.tone)
        _check_href_args(self.href_args)


@dataclass(frozen=True)
class SlotItem:
    """What the rendering hands to the screen: the contribution and the data its ``context`` returned.

    ``data`` by kind (#1052): a tuple of one to three ``Highlight`` (a single one is wrapped), a
    ``Notice``, the panel's mapping, or for an action or a tab ``None``/``True`` (enabled) and
    ``False`` (shown disabled). ``urls`` are the links already resolved by ``skeleton.web.slots``
    with the organization and the subject's ``sysid`` values only: one per highlight (``""``
    without ``href_name``), the notice's link, the action's or the tab's route.
    """

    contribution: SlotContribution
    data: Any
    urls: tuple[str, ...] = ()
    # A deferred panel (#1166): ``data`` is ``None`` and this route loads it after the page.
    deferred_url: str = ""

    @property
    def url(self) -> str:
        """The first link: the one of a notice, an action or a tab (``""`` when there is none)."""
        return self.urls[0] if self.urls else ""

    @property
    def enabled(self) -> bool:
        """For an action or a tab: ``False`` only when ``context`` returned ``False``."""
        return self.data is not False


def _check_tone(tone: str) -> None:
    if tone not in TONES:
        raise ValueError(f"tone must be one of {', '.join(TONES)}; got {tone!r}.")


def _check_href_args(href_args: Any) -> None:
    if not isinstance(href_args, tuple) or not all(isinstance(name, str) for name in href_args):
        raise ValueError("href_args must be a tuple of subject parameter names.")


_slots: dict[str, Slot] = {}
_contributions: dict[str, SlotContribution] = {}
_warned: set[str] = set()


def _check_name(what: str, name: str, owner_app: str) -> None:
    match = _NAME.fullmatch(name or "") if isinstance(name, str) else None
    if match is None:
        raise ImproperlyConfigured(f"{what} name {name!r} must be '<owner_app>.<slug>' with slug [a-z0-9_]{{1,40}}.")
    if match["owner"] != owner_app:
        raise ImproperlyConfigured(f"{what} {name!r} must start with its owner_app {owner_app!r}.")


def declare_slot(slot: Slot) -> Slot:
    """Declare in ``AppConfig.ready()`` of the owner app; a conflicting or misnamed slot is refused.

    Kind, audience, subject and limit are validated by the system checks, which report every
    problem at once.
    """
    _check_name("Slot", slot.name, slot.owner_app)
    existing = _slots.get(slot.name)
    if existing is not None:
        if existing == slot:
            return existing  # The same declaration loaded again (a second ready()); nothing changes.
        raise ImproperlyConfigured(f"Slot {slot.name!r} is already declared.")
    _slots[slot.name] = slot
    return slot


def contribute(contribution: SlotContribution) -> SlotContribution:
    """Register in ``AppConfig.ready()`` of the contributing app, by the slot's name only.

    The slot need not be declared (the contribution stays inert until it is). Refused with
    ``ImproperlyConfigured``: a misnamed contribution or slot, a name outside ``owner_app``, another
    object under a registered name, ``method`` other than get/post, a non-integer ``order``, a
    non-callable ``context`` or ``visible`` and a ``template`` that is not ``.html``.
    """
    name = contribution.name
    _check_name("Slot contribution", name, contribution.owner_app)
    if not isinstance(contribution.slot, str) or _NAME.fullmatch(contribution.slot) is None:
        raise ImproperlyConfigured(f"Slot contribution {name!r}: slot {contribution.slot!r} is not a slot name.")
    if contribution.method not in METHODS:
        raise ImproperlyConfigured(f"Slot contribution {name!r}: method must be 'get' or 'post'.")
    if isinstance(contribution.order, bool) or not isinstance(contribution.order, int):
        raise ImproperlyConfigured(f"Slot contribution {name!r}: order must be an integer.")
    if not isinstance(contribution.deferred, bool):
        raise ImproperlyConfigured(f"Slot contribution {name!r}: deferred must be True or False.")
    for field in ("context", "visible"):
        value = getattr(contribution, field)
        if value is not None and not callable(value):
            raise ImproperlyConfigured(f"Slot contribution {name!r}: {field} must be callable or None.")
    if contribution.template and not contribution.template.endswith(".html"):
        raise ImproperlyConfigured(f"Slot contribution {name!r}: template must be an .html template.")
    for field in ("icon", "icon_svg"):
        if not isinstance(getattr(contribution, field), str):
            raise ImproperlyConfigured(f"Slot contribution {name!r}: {field} must be text.")
    if contribution.icon and contribution.icon_svg:
        raise ImproperlyConfigured(f"Slot contribution {name!r}: declare icon or icon_svg, not both.")
    existing = _contributions.get(name)
    if existing is not None:
        if existing == contribution:
            return existing
        raise ImproperlyConfigured(f"Slot contribution {name!r} is already registered.")
    _contributions[name] = contribution
    return contribution


def unregister_slot(name: str) -> None:
    """Tests only: remove a declaration (restore the registry at the end of the test)."""
    _slots.pop(name, None)


def uncontribute(name: str) -> None:
    """Tests only: remove a contribution (restore the registry at the end of the test)."""
    _contributions.pop(name, None)


def declared_slots() -> tuple[Slot, ...]:
    """Every declared slot, by name."""
    return tuple(_slots[name] for name in sorted(_slots))


def get_slot(name: str) -> Slot | None:
    return _slots.get(name)


def contributions() -> tuple[SlotContribution, ...]:
    """Every registered contribution by name, including the inert ones (slot not declared)."""
    return tuple(_contributions[name] for name in sorted(_contributions))


def get_contribution(name: str) -> SlotContribution | None:
    return _contributions.get(name)


def slot_contributions(slot_name: str) -> tuple[SlotContribution, ...]:
    """Every contribution registered to ``slot_name``, unfiltered, by ``order`` then ``name``."""
    return tuple(
        sorted(
            (item for item in _contributions.values() if item.slot == slot_name),
            key=lambda item: (item.order, item.name),
        )
    )


def kind_mismatch(slot: Slot, contribution: SlotContribution) -> str | None:
    """Why ``contribution`` does not fit the kind of ``slot``, or ``None`` when it does."""
    kind = slot.kind
    if contribution.template and kind not in KINDS_WITH_TEMPLATE:
        return f"template is only for a panel slot, and {slot.name} is a {kind} slot"
    if kind in KINDS_WITH_TEMPLATE and not contribution.template:
        return f"a contribution to the panel slot {slot.name} needs a template"
    if contribution.url_name and kind not in KINDS_WITH_URL:
        return f"url_name is only for an action or tab slot, and {slot.name} is a {kind} slot"
    if kind in KINDS_WITH_URL and not contribution.url_name:
        return f"a contribution to the {kind} slot {slot.name} needs a url_name"
    if contribution.method != "get" and kind != "action":
        return f"method {contribution.method!r} is only for an action slot, and {slot.name} is a {kind} slot"
    if kind in KINDS_WITH_CONTEXT and contribution.context is None:
        return f"a contribution to the {kind} slot {slot.name} needs a context"
    if contribution.deferred and (kind != "panel" or slot.audience != "member"):
        return f"deferred is only for a member panel slot, and {slot.name} is a {slot.audience} {kind} slot"
    return None


def subject_values(slot: Slot, subject: Mapping[str, Any]) -> dict[str, UUID]:
    """The subject of ``slot`` as given by the owner screen; ``ValueError`` when it does not fit.

    Exactly the names of ``Slot.subject``, every value a ``UUID``: a missing, extra or non-UUID
    value is a programming error of the owner screen, never something a client chooses.
    """
    names = tuple(subject)
    missing = [name for name in slot.subject if name not in subject]
    extra = [name for name in names if name not in slot.subject]
    if missing or extra:
        raise ValueError(f"Slot {slot.name!r} takes the subject {slot.subject}; missing {missing}, extra {extra}.")
    wrong = [name for name in names if not isinstance(subject[name], UUID)]
    if wrong:
        raise ValueError(f"Slot {slot.name!r}: the subject values {wrong} must be UUID sysid values.")
    return {name: subject[name] for name in slot.subject}


def _effective(gates: Any, app_label: str) -> bool:
    return app_label == CORE_OWNER or gates.effective(app_label)


def _warn_mismatch(contribution: SlotContribution) -> None:
    from skeleton.common.logging import security_event

    if contribution.name in _warned:
        return
    _warned.add(contribution.name)
    security_event(_MISMATCH_EVENT, level=logging.WARNING, source="system:slots", reason_code=contribution.name)


class SharedSavepointFailed(Exception):
    """A contribution failed inside the savepoint its slot shares (#1333): the slot runs again, one savepoint each."""


def transaction_broken() -> bool:
    """True when the page's transaction can no longer run a query, without asking the database.

    Django marks ``needs_rollback`` when an error leaves an atomic block; a database error that
    the app caught outside one leaves only the connection's own status, which psycopg keeps.
    """
    from django.db import connection
    from psycopg import pq

    if connection.needs_rollback:
        return True
    info = getattr(connection.connection, "info", None)
    return info is not None and info.transaction_status == pq.TransactionStatus.INERROR


def in_shared_savepoint[T](work: Callable[[bool], T], *, size: int) -> T:
    """``work(shared)`` for ``size`` contributions of one slot, in one savepoint when it holds (#1333).

    A savepoint per contribution costs two statements each (``SAVEPOINT`` and ``RELEASE``) on
    every page. With two or more, ``work(True)`` runs them all in one savepoint and raises
    ``SharedSavepointFailed`` at the first unexpected error or broken transaction, without
    logging it: the savepoint is rolled back, with whatever the contributions before it wrote,
    and ``work(False)`` runs them again, one savepoint each, where the failure is logged and
    hidden as it always was. A refusal is not a failure and keeps the shared savepoint.
    ``request_memo`` keeps nothing after a record write, so no read survives the rollback.
    """
    from django.db import transaction

    if size < 2:
        return work(False)
    try:
        with transaction.atomic():  # One for the slot: a failed query of the app never breaks the page.
            return work(True)
    except SharedSavepointFailed:
        return work(False)


def _shown(contribution: SlotContribution, *, user: Any, subject: Mapping[str, UUID], shared: bool = False) -> bool:
    """Run the contribution's ``visible`` in a savepoint; a refusal hides it, any other error is logged.

    ``shared``: the slot's savepoint is already open (``in_shared_savepoint``), and an error
    raises ``SharedSavepointFailed`` instead of being logged.
    """
    from contextlib import nullcontext

    from django.db import transaction

    from skeleton.common.exceptions import ApplicationUnavailable, ServiceRefusal
    from skeleton.common.logging import log_internal_error

    if contribution.visible is None:
        return True
    try:
        # A failed query of the app never breaks the page's transaction.
        with nullcontext() if shared else transaction.atomic():
            shown = bool(contribution.visible(actor=user, **subject))
    except (PermissionDenied, ServiceRefusal, ApplicationUnavailable):
        shown = False
    except Exception as error:  # noqa: BLE001 - a contribution never takes the owner screen down
        if shared:
            raise SharedSavepointFailed from error
        log_internal_error(_FAILED_VISIBLE_EVENT, error, source="system:slots", reason_code=contribution.name)
        return False
    if shared and transaction_broken():
        raise SharedSavepointFailed
    return shown


def visible_contributions(slot_name: str, *, user: Any, subject: Mapping[str, UUID]) -> tuple[SlotContribution, ...]:
    """The contributions to ``slot_name`` that ``user`` may see, in a fixed number of queries.

    Empty when the slot is not declared, its owner app is not effective, its audience does not
    match the context (a member slot outside the portal, an external slot inside it) or ``user`` is
    not the actor of the context. Otherwise the contributions of effective apps whose gate the
    person passes (permissions and capabilities read once per request), whose kind fits the slot
    (a mismatch is skipped and logged once) and whose ``visible`` holds; by ``order`` then
    ``name``, cut at ``Slot.limit``. ``context`` does not run here. Requires the tenant (or
    external) context; ``ValueError`` when ``subject`` does not fit the slot.
    """
    slot = _slots.get(slot_name)
    if slot is None:
        return ()
    return visible_among(slot, slot_contributions(slot_name), user=user, subject=subject)


def visible_among(
    slot: Slot,
    candidates: tuple[SlotContribution, ...] | list[SlotContribution],
    *,
    user: Any,
    subject: Mapping[str, UUID],
) -> tuple[SlotContribution, ...]:
    """The filter of ``visible_contributions`` applied to ``candidates`` of ``slot`` (#1055).

    For a core slot whose contributions come from another registry of the core, such as the
    dashboard widgets (``skeleton.system.dashboard_widgets``): the same rules, in the same fixed
    number of queries, without reading the registry of contributions.
    """
    from skeleton.tenancy.context import current_context

    from .gates import Gates

    values = subject_values(slot, subject)
    context = current_context()
    if context.external != (slot.audience == "external"):
        return ()
    if context.actor is None or str(context.actor) != str(getattr(user, "pk", None)):
        return ()
    if not candidates:
        return ()
    gates = Gates(user, memo=True)
    if not _effective(gates, slot.owner_app):
        return ()
    candidates = sorted(
        (item for item in candidates if _effective(gates, item.owner_app)), key=lambda item: (item.order, item.name)
    )
    if not candidates:
        return ()
    gates.prime(candidates)
    eligible = []
    for contribution in candidates:
        if not gates.passes(contribution):
            continue
        if kind_mismatch(slot, contribution) is not None:
            _warn_mismatch(contribution)
            continue
        eligible.append(contribution)

    def shown(shared: bool) -> tuple[SlotContribution, ...]:
        result = []
        for contribution in eligible:
            if len(result) >= slot.limit:
                break
            if _shown(contribution, user=user, subject=values, shared=shared):
                result.append(contribution)
        return tuple(result)

    with_visible = sum(1 for item in eligible if item.visible is not None)
    return in_shared_savepoint(shown, size=with_visible)
