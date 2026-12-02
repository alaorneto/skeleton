"""Organization setup wizard contributed by apps (#1106): ordered, required steps.

Apps declare required initial configuration steps in ``AppConfig.ready()`` via
``register_setup_step(SetupStep(...))``. Steps are filtered by the apps effective in the current
organization, sorted by ``(order, code)`` and evaluated in sequence: only done steps and the first
pending step are unlocked; every subsequent step redirects back to the first pending one. Once
every effective step is done, the organization is marked ``ready=True``.

Pure registration and evaluation in ``skeleton.system``: never imports ``web`` or ``service_api``
and never opens ``system_context``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction

__all__ = [
    "SetupProgress",
    "SetupStep",
    "SetupStepState",
    "all_setup_steps",
    "effective_setup_steps",
    "register_setup_step",
    "setup_progress",
    "unregister_setup_steps",
]

logger = logging.getLogger(__name__)
_CODE = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_-]*\Z")
_URL_NAME = re.compile(r"[a-z][a-z0-9_]*(?::[a-zA-Z_][a-zA-Z0-9_-]*)+\Z")


@dataclass(frozen=True, slots=True)
class SetupStep:
    """One ordered, required step of the organization setup wizard (#1106)."""

    code: str
    label: Any
    order: int
    url_name: str
    is_done: Callable[[Any], bool]
    owner_app: str
    description: Any = ""
    capability: str = ""
    table_key: str = ""
    action: str = "read"


@dataclass(frozen=True, slots=True)
class SetupStepState:
    """Evaluated state of one step for the current organization."""

    code: str
    label: str
    description: str
    order: int
    number: int
    url_name: str
    owner_app: str
    done: bool
    current: bool
    unlocked: bool


@dataclass(frozen=True, slots=True)
class SetupProgress:
    """Progress across all effective steps of the current organization."""

    steps: tuple[SetupStepState, ...]
    total: int
    completed: int
    current_number: int
    current_code: str | None
    ready: bool

    def step(self, code: str) -> SetupStepState | None:
        return next((item for item in self.steps if item.code == code), None)

    @property
    def first_pending(self) -> SetupStepState | None:
        if self.current_code is None:
            return None
        return self.step(self.current_code)


_steps: dict[str, SetupStep] = {}


def register_setup_step(step: SetupStep) -> SetupStep:
    """Register one setup step of an app; idempotent for an identical declaration."""
    if not isinstance(step, SetupStep):
        raise ValidationError("Expected a SetupStep instance.")
    if not isinstance(step.owner_app, str) or not step.owner_app:
        raise ValidationError("SetupStep.owner_app is required.")
    if (
        not isinstance(step.code, str)
        or not _CODE.fullmatch(step.code)
        or not step.code.startswith(step.owner_app + ".")
    ):
        raise ValidationError("SetupStep.code must be '<owner_app>.<slug>'.")
    if not step.label or not str(step.label).strip():
        raise ValidationError("SetupStep.label is required.")
    if type(step.order) is not int:
        raise ValidationError("SetupStep.order must be an integer.")
    if (
        not isinstance(step.url_name, str)
        or not _URL_NAME.fullmatch(step.url_name)
        or not step.url_name.startswith(step.owner_app + ":")
    ):
        raise ValidationError("SetupStep.url_name must use the owning application's namespace.")
    if not callable(step.is_done):
        raise ValidationError("SetupStep.is_done must be callable.")
    existing = _steps.get(step.code)
    if existing is not None and existing != step:
        raise ValidationError(f"Duplicate setup step code: {step.code}.")
    _steps[step.code] = step
    return step


def unregister_setup_steps(app_label: str) -> None:
    """Remove every step registered by ``app_label`` (used when unloading an app in tests)."""
    for code in tuple(_steps):
        if _steps[code].owner_app == app_label:
            del _steps[code]


def all_setup_steps() -> tuple[SetupStep, ...]:
    """All registered setup steps, in deterministic ``(order, code)`` order."""
    return tuple(sorted(_steps.values(), key=lambda step: (step.order, step.code)))


def effective_setup_steps() -> tuple[SetupStep, ...]:
    """Steps belonging to apps that are effective in the current organization."""
    from .applications import application_states

    states = application_states()
    return tuple(step for step in all_setup_steps() if states.get(step.owner_app, {}).get("effective"))


def _evaluate_done(step: SetupStep, actor: Any) -> bool:
    """Run ``step.is_done(actor)`` in a savepoint; any unexpected failure fails closed to False."""
    try:
        with transaction.atomic():
            return bool(step.is_done(actor))
    except Exception as exc:  # noqa: BLE001 - isolate failing app check so the wizard stays usable
        logger.warning(
            "setup_wizard_step_check_failed",
            extra={"operation": "setup_wizard", "reason_code": step.code, "error_class": type(exc).__name__},
        )
        return False


def setup_progress(actor: Any) -> SetupProgress:
    """Evaluate all effective setup steps in sequence for the current organization.

    Steps before the first pending step are done and unlocked; the first pending step is current
    and unlocked; steps after a pending step remain locked until earlier steps are completed.
    """
    steps = effective_setup_steps()
    if not steps:
        return SetupProgress(steps=(), total=0, completed=0, current_number=0, current_code=None, ready=True)

    done_flags = [_evaluate_done(step, actor) for step in steps]
    first_pending_index = next((idx for idx, done in enumerate(done_flags) if not done), None)
    ready = first_pending_index is None

    evaluated: list[SetupStepState] = []
    for idx, step in enumerate(steps):
        if first_pending_index is None:
            done, current, unlocked = True, False, True
        else:
            done = idx < first_pending_index
            current = idx == first_pending_index
            unlocked = idx <= first_pending_index
        evaluated.append(
            SetupStepState(
                code=step.code,
                label=str(step.label),
                description=str(step.description) if step.description else "",
                order=step.order,
                number=idx + 1,
                url_name=step.url_name,
                owner_app=step.owner_app,
                done=done,
                current=current,
                unlocked=unlocked,
            )
        )
    completed = sum(1 for item in evaluated if item.done)
    total = len(evaluated)
    current_number = total if ready else (first_pending_index + 1)
    current_code = None if ready else evaluated[first_pending_index].code
    return SetupProgress(
        steps=tuple(evaluated),
        total=total,
        completed=completed,
        current_number=current_number,
        current_code=current_code,
        ready=ready,
    )
