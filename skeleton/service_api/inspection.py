"""The inspector of check E018, registered in ``skeleton.system`` (#976), and the slots of each app (#1053).

``skeleton.system`` cannot import the service API (rule R2), so the check receives from here how
to resolve a declaration (``registry.resolve_classes``) and how to inspect a class
(``contract.structural_problems``). ``skeleton.jobs`` calls ``register_inspector`` in ``ready()``:
it is the first core app above the domain packages and is always installed.

``app_slots`` lists, next to the service classes of an app, the interface slots it declares and
the contributions it registers (``skeleton.system.slots``): the other half of what an app offers
to the others and consumes from them, read from the registry only.
"""

from __future__ import annotations

from dataclasses import dataclass

from skeleton.system.checks.service_api import ServiceAPIInspector, register_service_api_inspector
from skeleton.system.slots import Slot, SlotContribution, contributions, declared_slots

from .contract import structural_problems
from .registry import DeclaredService, ServiceDeclarationError, resolve_classes


def resolve(app_label: str, app_id: str, module: str, classes: tuple[str, ...]) -> dict[str, object]:
    return resolve_classes(DeclaredService(app_label, app_id, module, classes))


INSPECTOR = ServiceAPIInspector(
    resolve=resolve, problems=structural_problems, declaration_error=ServiceDeclarationError
)


def register_inspector() -> None:
    register_service_api_inspector(INSPECTOR)


@dataclass(frozen=True)
class AppSlots:
    """The slots an app declares and the contributions it registers (to any slot, declared or not)."""

    slots: tuple[Slot, ...] = ()
    contributions: tuple[SlotContribution, ...] = ()


def app_slots() -> dict[str, AppSlots]:
    """``app_label → AppSlots`` for every app that declares a slot or registers a contribution, by name."""
    declared: dict[str, list[Slot]] = {}
    contributed: dict[str, list[SlotContribution]] = {}
    for slot in declared_slots():
        declared.setdefault(slot.owner_app, []).append(slot)
    for item in contributions():
        contributed.setdefault(item.owner_app, []).append(item)
    return {
        label: AppSlots(slots=tuple(declared.get(label, ())), contributions=tuple(contributed.get(label, ())))
        for label in sorted(set(declared) | set(contributed))
    }
