"""Checks E055, E056 and W056 (#1053): interface slots and the contributions of other apps.

``skeleton.system.slots`` only refuses what would break the registry itself (names, owners,
duplicates); everything else a wrong declaration does would only show at run time, hidden by the
isolation of the rendering. These checks report it before a release:

- ``E055``: a declared slot whose owner app is not installed or whose kind, audience, subject or
  limit is invalid;
- ``E056``: a contribution to a slot declared in this installation that cannot be drawn there:
  owner app not installed, a part that does not fit the slot's kind, a template that does not
  exist, a ``url_name`` that does not resolve with the organization and the subject, an unknown
  table or table action;
- ``E056`` also asks for ``compatibility.skeleton`` from 0.21.0 on in an app that declares a
  deferred panel (#1166): an older core refuses the field when the app starts;
- ``W056``: only with ``SKELETON_SLOTS_STRICT = True``, a contribution to a slot no installed app
  declares. Off by default: contributing to the slot of an app that is not installed is legitimate
  (the contribution stays inert).

The dashboard widgets are contributions to the core's slot ``skeleton.dashboard`` (#1055): check
``skeleton.E045`` keeps validating them, so ``E056`` skips them and only reports a contribution
made to that slot with ``contribute`` instead of ``register_dashboard_widget``.

Diagnosis only: nothing here reads organization data or runs ``context`` or ``visible``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from django.core.checks import Error, Warning, register

from skeleton.system.app_icons import icons_shared_between_apps, resolve_icon
from skeleton.system.app_registry import is_library
from skeleton.system.dashboard_widgets import DASHBOARD_SLOT, WidgetContext
from skeleton.system.shell_slots import HEADER_SLOT, SHELL_SLOTS_CORE_MINIMUM, is_shell_slot
from skeleton.system.slots import (
    AUDIENCES,
    CORE_OWNER,
    MAX_SLOT_LIMIT,
    SLOT_KINDS,
    Slot,
    SlotContribution,
    contributions,
    declared_slots,
    get_slot,
    kind_mismatch,
)

STRICT_SETTING = "SKELETON_SLOTS_STRICT"
# Stand-ins for the organization and the subject when a url_name is resolved: never real records.
_TEST_ORGANIZATION = uuid.UUID("00000000-0000-4000-8000-000000000001")
_TEST_SUBJECT = uuid.UUID("00000000-0000-4000-8000-000000000002")


def _installed() -> set[str]:
    from django.apps import apps

    return {config.label for config in apps.get_app_configs()} | {CORE_OWNER}


def _subject_problems(subject: object) -> Iterator[tuple[str, str]]:
    if not isinstance(subject, tuple) or not subject:
        yield (
            f"subject {subject!r} must be a non-empty tuple of parameter names",
            "Declare em subject a tupla dos sysid que a tela passa, como ('customer_id',).",
        )
        return
    seen = set()
    for name in subject:
        if not isinstance(name, str) or not name.isidentifier() or not name.endswith("_id"):
            yield (
                f"subject name {name!r} must be an identifier ending in _id",
                "Use nomes de parâmetro terminados em _id, cada um o sysid (UUID) de um registro.",
            )
        elif name in seen:
            yield (f"subject name {name!r} is repeated", "Liste cada parâmetro do subject uma vez.")
        seen.add(name)


def slot_problems(slot: Slot, installed: set[str] | None = None) -> list[tuple[str, str]]:
    """What check E055 reports about one declared slot, as ``(message, hint)`` pairs."""
    installed = _installed() if installed is None else installed
    problems = []
    if slot.owner_app not in installed:
        problems.append(
            (
                f"owner_app {slot.owner_app!r} is not an installed app",
                "Declare o encaixe no ready() da própria app instalada e use o app_label dela em owner_app.",
            )
        )
    elif is_library(slot.owner_app):
        problems.append(
            (
                f"owner_app {slot.owner_app!r} is a first-party library",
                "Biblioteca não tem telas de membro (#1113): declare o encaixe na tela da app construída sobre ela.",
            )
        )
    if slot.kind not in SLOT_KINDS:
        problems.append(
            (
                f"kind {slot.kind!r} is not one of {', '.join(SLOT_KINDS)}",
                f"Use em kind um de: {', '.join(SLOT_KINDS)}.",
            )
        )
    if slot.audience not in AUDIENCES:
        problems.append(
            (
                f"audience {slot.audience!r} is not one of {', '.join(AUDIENCES)}",
                "Use 'member' para telas da organização e 'external' para telas do portal.",
            )
        )
    problems.extend(_subject_problems(slot.subject))
    if isinstance(slot.limit, bool) or not isinstance(slot.limit, int) or not 1 <= slot.limit <= MAX_SLOT_LIMIT:
        problems.append(
            (
                f"limit {slot.limit!r} must be an integer from 1 to {MAX_SLOT_LIMIT}",
                f"Use em limit um inteiro de 1 a {MAX_SLOT_LIMIT}.",
            )
        )
    return problems


def _url_resolves(slot: Slot, url_name: str) -> bool:
    from django.urls import NoReverseMatch, reverse

    subject = slot.subject if isinstance(slot.subject, tuple) else ()
    kwargs = {name: _TEST_SUBJECT for name in subject if isinstance(name, str)}
    kwargs["organization_id"] = _TEST_ORGANIZATION
    try:
        reverse(url_name, kwargs=kwargs)
    except NoReverseMatch:
        return False
    return True


def contribution_problems(
    contribution: SlotContribution, slot: Slot, installed: set[str] | None = None
) -> list[tuple[str, str]]:
    """What check E056 reports about one contribution to the declared ``slot``, as ``(message, hint)``."""
    from django.template import TemplateDoesNotExist
    from django.template.loader import get_template

    from skeleton.access.policies import ACTIONS

    from ..registry import get_spec

    installed = _installed() if installed is None else installed
    problems = []
    if contribution.owner_app not in installed:
        problems.append(
            (
                f"owner_app {contribution.owner_app!r} is not an installed app",
                "Registre a contribuição no ready() da própria app instalada e use o app_label dela em owner_app.",
            )
        )
    elif is_library(contribution.owner_app):
        problems.append(
            (
                f"owner_app {contribution.owner_app!r} is a first-party library",
                "Biblioteca não contribui com telas (#1113): a contribuição pertence à app construída sobre ela.",
            )
        )
    if slot.kind in SLOT_KINDS:
        mismatch = kind_mismatch(slot, contribution)
        if mismatch is not None:
            problems.append(
                (
                    mismatch,
                    "panel exige template e context; action e tab exigem url_name; highlight e notice exigem "
                    "context; method 'post' só em action.",
                )
            )
    if contribution.template:
        try:
            get_template(contribution.template)
        except TemplateDoesNotExist:
            problems.append(
                (
                    f"template {contribution.template!r} does not exist",
                    "Crie o template no diretório de templates da app que contribui ou corrija o nome.",
                )
            )
    if contribution.url_name and not _url_resolves(slot, contribution.url_name):
        names = ", ".join(
            dict.fromkeys(("organization_id", *(slot.subject if isinstance(slot.subject, tuple) else ())))
        )
        problems.append(
            (
                f"url_name {contribution.url_name!r} does not resolve with {names}",
                "Use o nome completo da rota (namespace:nome) de uma rota da app que recebe exatamente a "
                "organização e os parâmetros do subject do encaixe.",
            )
        )
    if contribution.table_key:
        try:
            get_spec(contribution.table_key)
        except (KeyError, LookupError):
            problems.append(
                (
                    f"table_key {contribution.table_key!r} has no registered TableSpec",
                    "Aponte table_key para uma tabela com TableSpec registrado ou deixe-o vazio.",
                )
            )
    if contribution.action not in ACTIONS:
        problems.append(
            (
                f"action {contribution.action!r} is not a table action",
                f"Use em action uma das ações de tabela: {', '.join(sorted(ACTIONS))}.",
            )
        )
    if contribution.deferred is True and (floor := deferred_floor_problem(contribution.owner_app)):
        problems.append(floor)
    if is_shell_slot(slot.name):
        problems.extend(_shell_slot_problems(contribution, slot))
    return problems


def _shell_slot_problems(contribution: SlotContribution, slot: Slot) -> list[tuple[str, str]]:
    """Extra E056 checks for contributions to ``skeleton.header`` and ``skeleton.user_menu`` (#1289)."""
    problems: list[tuple[str, str]] = []
    if contribution.method != "get":
        problems.append(
            (
                f"method {contribution.method!r} is not allowed in shell shortcut slot {slot.name}",
                "Atalhos no cabeçalho e no menu da conta são apenas navegação: use method='get'.",
            )
        )
    if slot.name == HEADER_SLOT.name and not contribution.icon and not contribution.icon_svg:
        problems.append(
            (
                "o atalho do cabeçalho é só ícone: informe icon ou icon_svg",
                "Declare icon (conceito do núcleo) ou icon_svg (ícone de traço da app) na contribuição.",
            )
        )
    if contribution.icon and contribution.icon_svg:
        problems.append(
            (
                "declare icon ou icon_svg, não os dois",
                "Escolha um conceito do núcleo em icon ou um ícone de traço da app em icon_svg.",
            )
        )
    elif contribution.icon or contribution.icon_svg:
        resolved = resolve_icon(contribution.owner_app, contribution.icon, contribution.icon_svg)
        if resolved.problem:
            problems.append(
                (
                    resolved.problem,
                    "Use em icon um conceito de skeleton.common.icons.CONCEPT_ICONS ou em icon_svg um "
                    "SVG de traço 24×24 próprio da app (docs/extending.md).",
                )
            )
        elif resolved.markup:
            shared = icons_shared_between_apps()
            if str(resolved.markup) in shared:
                others = ", ".join(sorted(shared[str(resolved.markup)] - {contribution.owner_app}))
                problems.append(
                    (
                        f"o SVG é o mesmo ícone da app {others}",
                        "Cada app usa ícones próprios: troque o SVG para não repetir o de outra app.",
                    )
                )
    if floor := shell_slot_floor_problem(contribution.owner_app):
        problems.append(floor)
    return problems


def _core_floor_problem(app_label: str, *, feature: str, minimum: str, advice: str) -> tuple[str, str] | None:
    """Why an app using ``feature`` may start on a core below ``minimum``, or ``None``.

    Only an app with a canonical manifest declares the range of cores it runs on; a project-local
    app without one runs on this core only.
    """
    from ..app_registry import get_app
    from ..packaging.primitives import _core_floor_at_least

    try:
        manifest = get_app(app_label)
    except (KeyError, LookupError):
        return None
    canonical = getattr(manifest, "canonical", None) or {}
    specifier = (canonical.get("compatibility") or {}).get("skeleton") if isinstance(canonical, dict) else None
    if not isinstance(specifier, str) or _core_floor_at_least(specifier, minimum):
        return None
    return (
        f"{feature} needs compatibility.skeleton from {minimum} on, and {app_label} declares {specifier!r}",
        f"Declare em compatibility.skeleton '>={minimum}' {advice}",
    )


def deferred_floor_problem(app_label: str) -> tuple[str, str] | None:
    """Why an app that sets ``deferred`` (#1166) may start on a core without it, or ``None``."""
    from ..packaging.limits import DEFERRED_PANELS_CORE_MINIMUM

    return _core_floor_problem(
        app_label,
        feature="deferred",
        minimum=DEFERRED_PANELS_CORE_MINIMUM,
        advice="ou não use deferred: um núcleo anterior recusa o campo quando a app sobe.",
    )


def shell_slot_floor_problem(app_label: str) -> tuple[str, str] | None:
    """Why an app contributing to a shell shortcut slot (#1289) may start on an older core, or ``None``."""
    return _core_floor_problem(
        app_label,
        feature="shell shortcuts",
        minimum=SHELL_SLOTS_CORE_MINIMUM,
        advice="para contribuir a skeleton.header ou skeleton.user_menu: um núcleo anterior não conhece os encaixes nem os campos de ícone.",
    )


def inert_contributions() -> tuple[SlotContribution, ...]:
    """The contributions to a slot that no installed app declares, by name."""
    return tuple(item for item in contributions() if get_slot(item.slot) is None)


@register()
def slot_checks(app_configs=None, **kwargs):
    from django.conf import settings

    installed = _installed()
    errors: list[Error | Warning] = []
    for slot in declared_slots():
        for message, hint in slot_problems(slot, installed):
            errors.append(Error(f"Slot {slot.name}: {message}.", hint=hint, id="skeleton.E055"))
    for contribution in contributions():
        slot = get_slot(contribution.slot)
        if slot is None:
            continue  # Inert: the slot belongs to an app not installed here (W056 in strict mode).
        if slot.name == DASHBOARD_SLOT.name:
            if not isinstance(contribution.context, WidgetContext):
                errors.append(
                    Error(
                        f"Slot contribution {contribution.name}: the slot {slot.name} only takes dashboard widgets.",
                        hint="Registre o quadro com register_dashboard_widget (docs/extending.md, quadros do painel).",
                        id="skeleton.E056",
                    )
                )
            continue  # A dashboard widget: check E045 validates it.
        for message, hint in contribution_problems(contribution, slot, installed):
            errors.append(Error(f"Slot contribution {contribution.name}: {message}.", hint=hint, id="skeleton.E056"))
    if getattr(settings, STRICT_SETTING, False):
        for contribution in inert_contributions():
            errors.append(
                Warning(
                    f"Slot contribution {contribution.name}: slot {contribution.slot!r} is not declared by any "
                    "installed app, so the contribution is inert.",
                    hint="Corrija o nome do encaixe em slot, instale a app dona ou desligue SKELETON_SLOTS_STRICT.",
                    id="skeleton.W056",
                )
            )
    return errors
