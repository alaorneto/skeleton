"""The slot where apps say what a person leaving the organization leaves pending (#1485).

The page that removes a person draws ``skeleton.member_leaving`` before the button: each app adds
one notice (appointments with the person, a calendar still open for booking...) with a link to its
own screen. The notice informs; it never stops the removal and grants nothing. Declared in
``SystemConfig.ready()``; a contribution made on an older core stays inert.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy

from .slots import CORE_OWNER, Slot

__all__ = ["MEMBER_LEAVING_SLOT"]

MEMBER_LEAVING_SLOT = Slot(
    name=f"{CORE_OWNER}.member_leaving",
    owner_app=CORE_OWNER,
    kind="notice",
    subject=("membership_id", "user_id"),  # The person the page removes, read by the server.
    label=gettext_lazy("O que fica pendente quando alguém sai"),
    limit=8,
    description=gettext_lazy("Na página que remove uma pessoa da organização, antes do botão."),
)
