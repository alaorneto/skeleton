"""Shell shortcut slots declared by the core (#1289): header and account menu.

Apps contribute shortcuts to ``skeleton.header`` (icon-only, to the left of Notifications) and
``skeleton.user_menu`` (icon and label, right after "Minha conta") through
``skeleton.system.slots.contribute``, with the same visibility gates and isolation rules as every
other slot. Declared in ``SystemConfig.ready()``; libraries remain refused by ``skeleton.E056``.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy

from .slots import CORE_OWNER, Slot

__all__ = [
    "HEADER_SLOT",
    "SHELL_SLOTS",
    "SHELL_SLOTS_CORE_MINIMUM",
    "USER_MENU_SLOT",
    "is_shell_slot",
]

# Floor in compatibility.skeleton for apps contributing to skeleton.header / skeleton.user_menu (#1289).
SHELL_SLOTS_CORE_MINIMUM = "0.25.0"

HEADER_SLOT = Slot(
    name=f"{CORE_OWNER}.header",
    owner_app=CORE_OWNER,
    kind="action",
    subject=("organization_id",),  # From the tenant context of the request, never from the client.
    label=gettext_lazy("Atalhos do cabeçalho"),
    limit=3,
    description=gettext_lazy("Ícones à esquerda de Notificações; só ícone."),
)

USER_MENU_SLOT = Slot(
    name=f"{CORE_OWNER}.user_menu",
    owner_app=CORE_OWNER,
    kind="action",
    subject=("organization_id",),  # From the tenant context of the request, never from the client.
    label=gettext_lazy("Atalhos do menu da conta"),
    limit=5,
)

SHELL_SLOTS = (HEADER_SLOT, USER_MENU_SLOT)
_SHELL_SLOT_NAMES = frozenset(slot.name for slot in SHELL_SLOTS)


def is_shell_slot(name: str) -> bool:
    return name in _SHELL_SLOT_NAMES
