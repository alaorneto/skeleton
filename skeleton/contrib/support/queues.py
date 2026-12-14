"""Queues of tickets, declared in code (like flows, sequences and notification types).

A queue says who answers its tickets and how they are numbered:

- the **platform** queue (``skeleton_support.platform``) belongs to this app: the organization's
  administrators, and the members of the platform requesters profile (#1329), open tickets to the
  platform, which answers them through the core's support channel
  (``skeleton.service_api.platform_support``);
- an **organization** queue is registered by another app (an internal help desk, a service desk
  of a product) through ``SupportService.register_queue``: the organization's members with the
  requester profile open tickets and the members of the agents profile answer them.

Each queue numbers its tickets with a sequence of its own, ``<PREFIX>-<year>-<number:06d>``,
without gaps per organization and year (``skeleton.sequences``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

APP_LABEL = "skeleton_support"
PLATFORM_QUEUE = "skeleton_support.platform"
PLATFORM = "platform"
ORGANIZATION = "organization"
AUDIENCES = (PLATFORM, ORGANIZATION)
# Profiles of this app (manifest ``access_profiles``) that organization queues rely on.
REQUESTERS_PROFILE = "skeleton_support.requesters"
AGENTS_PROFILE = "skeleton_support.agents"
# Who, besides the administration, opens tickets to the platform (#1329): each reads only their own.
PLATFORM_REQUESTERS_PROFILE = "skeleton_support.platform_requesters"

_KEY = re.compile(r"[a-z][a-z0-9_]{0,49}\.[a-z][a-z0-9_]{0,48}")
_PREFIX = re.compile(r"[A-Z]{2,6}")
_CATEGORY = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
MAX_CATEGORIES = 20


@dataclass(frozen=True)
class QueueSpec:
    """A queue: ``key`` is ``<owner_app>.<name>``; ``categories`` are ``(id, label)`` pairs."""

    key: str
    owner_app: str
    label: Any
    prefix: str
    audience: str = ORGANIZATION
    categories: tuple[tuple[str, Any], ...] = ()
    description: Any = ""

    @property
    def sequence_key(self) -> str:
        return f"{APP_LABEL}.q.{self.key}"

    @property
    def is_platform(self) -> bool:
        return self.audience == PLATFORM

    def category_label(self, category: str) -> Any:
        return dict(self.categories).get(category, category)


_queues: dict[str, QueueSpec] = {}
_rejected: list[str] = []


def queue_problems(spec: Any) -> list[str]:
    """What is wrong with a declaration (an empty list for a valid one)."""
    if not isinstance(spec, QueueSpec):
        return ["a queue is a QueueSpec"]
    problems = []
    if not isinstance(spec.key, str) or not _KEY.fullmatch(spec.key):
        problems.append(f"{spec.key!r}: the key is <owner_app>.<name> in lowercase")
    elif spec.key.split(".", 1)[0] != spec.owner_app:
        problems.append(f"{spec.key}: the key starts with the owner app's label")
    if not isinstance(spec.prefix, str) or not _PREFIX.fullmatch(spec.prefix):
        problems.append(f"{spec.key}: the prefix has 2 to 6 capital letters")
    if spec.audience not in AUDIENCES:
        problems.append(f"{spec.key}: the audience is platform or organization")
    elif spec.audience == PLATFORM and spec.key != PLATFORM_QUEUE:
        problems.append(f"{spec.key}: only the support app's own queue goes to the platform")
    if not spec.label:
        problems.append(f"{spec.key}: a queue has a label")
    categories = tuple(spec.categories)
    if len(categories) > MAX_CATEGORIES or any(
        not isinstance(item, tuple)
        or len(item) != 2
        or not isinstance(item[0], str)
        or not _CATEGORY.fullmatch(item[0])
        for item in categories
    ):
        problems.append(f"{spec.key}: up to {MAX_CATEGORIES} categories as (id, label), id in [a-z0-9-]")
    elif len({item[0] for item in categories}) != len(categories):
        problems.append(f"{spec.key}: duplicate category")
    return problems


def register_queue(spec: QueueSpec) -> QueueSpec | None:
    """Register a queue and its numbering sequence; never raises.

    A refused declaration is kept for check ``skeleton_support.E001`` and returns ``None``; the same
    declaration twice is harmless, a different one with the same key is refused.
    """
    problems = queue_problems(spec)
    existing = _queues.get(str(getattr(spec, "key", "")))
    if not problems and existing is not None and existing != spec:
        problems = [f"{spec.key}: another queue already has this key"]
    if problems:
        _rejected.extend(problems)
        return None
    if existing is None:
        from skeleton.sequences.registry import SequenceSpec, register_sequence

        register_sequence(
            SequenceSpec(
                key=spec.sequence_key,
                period="year",
                template=spec.prefix + "-{year}-{number:06d}",
                owner_app=APP_LABEL,
            )
        )
        _queues[spec.key] = spec
    return spec


def get_queue(key: str) -> QueueSpec:
    return _queues[key]


def all_queues() -> tuple[QueueSpec, ...]:
    return tuple(_queues[key] for key in sorted(_queues))


def rejected_queues() -> tuple[str, ...]:
    return tuple(_rejected)


def unregister_queue(key: str) -> None:
    """Tests only: forget a queue (its sequence stays declared, as sequences have no removal)."""
    _queues.pop(key, None)


def register_platform_queue() -> None:
    from django.utils.translation import gettext_lazy

    register_queue(
        QueueSpec(
            key=PLATFORM_QUEUE,
            owner_app=APP_LABEL,
            label=gettext_lazy("Suporte da plataforma"),
            prefix="CH",
            audience=PLATFORM,
            categories=(
                ("duvida", gettext_lazy("Dúvida")),
                ("problema", gettext_lazy("Problema")),
                ("acesso", gettext_lazy("Acesso e contas")),
                ("cobranca", gettext_lazy("Cobrança")),
                ("sugestao", gettext_lazy("Sugestão")),
            ),
            description=gettext_lazy("Chamados da organização para a equipe da plataforma."),
        )
    )
