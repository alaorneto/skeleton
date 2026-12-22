"""Inbound webhooks registered by apps in code (#1203); the manifest declares, the code verifies.

``register_inbound_webhook("<app_label>.<code>", verifier, "<job code>")`` binds a webhook the
manifest declares in ``runtime.inbound_webhooks`` to the object that checks the provider's
signature (``verify``) and answers its GET challenge (``challenge``), and to the app's job that
processes each accepted delivery. ``skeleton.E067`` checks both directions at startup.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from skeleton.system.packaging.limits import INTEGRATION_NAME

DEFAULT_MAX_BODY = 256 * 1024
MAX_BODY_CEILING = 10 * 1024 * 1024


@dataclass(frozen=True)
class InboundRegistration:
    app_label: str
    code: str
    verifier: Any
    handler_job: str
    max_body_bytes: int = DEFAULT_MAX_BODY


_registrations: dict[tuple[str, str], InboundRegistration] = {}


def split_code(qualified: Any) -> tuple[str, str]:
    """``("<app_label>", "<code>")`` of ``"<app_label>.<code>"``; ValueError otherwise."""
    if not isinstance(qualified, str) or qualified.count(".") != 1:
        raise ValueError("Inbound webhooks are registered as '<app_label>.<code>'.")
    app_label, code = qualified.split(".")
    if not app_label or not INTEGRATION_NAME.fullmatch(code):
        raise ValueError("Inbound webhooks are registered as '<app_label>.<code>'.")
    return app_label, code


def register(qualified: str, verifier: Any, handler_job: str, max_body_bytes: int = DEFAULT_MAX_BODY) -> None:
    app_label, code = split_code(qualified)
    if not callable(getattr(verifier, "verify", None)):
        raise TypeError("An inbound webhook verifier has a verify(request) method.")
    if not isinstance(handler_job, str) or not handler_job:
        raise TypeError("An inbound webhook names the code of the job that processes it.")
    if type(max_body_bytes) is not int or not 1 <= max_body_bytes <= MAX_BODY_CEILING:
        raise ValueError(f"The body limit of an inbound webhook is 1 to {MAX_BODY_CEILING} bytes.")
    key = (app_label, code)
    made = InboundRegistration(app_label, code, verifier, handler_job, max_body_bytes)
    existing = _registrations.get(key)
    if existing is not None and (
        existing.verifier is not verifier
        or existing.handler_job != handler_job
        or existing.max_body_bytes != max_body_bytes
    ):
        raise ValueError(f"Inbound webhook {qualified} is already registered.")
    _registrations[key] = made


def get_registration(app_label: str, code: str) -> InboundRegistration | None:
    return _registrations.get((app_label, code))


def all_registrations() -> tuple[InboundRegistration, ...]:
    return tuple(_registrations.values())


def unregister(qualified: str) -> None:
    """For tests: forget one registration."""
    _registrations.pop(split_code(qualified), None)
