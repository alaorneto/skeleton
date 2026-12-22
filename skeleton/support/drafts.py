"""Tickets the core already knows how to write (#1489): the person only checks and sends.

A screen that ends in a request to the platform links to the channel's own "new ticket" page with
the code of the draft and the ``sysid`` it is about, never with the text: the channel asks
:func:`ticket_draft` for it, in the tenant context of the request and for the signed-in person.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.utils.translation import gettext

SITE_CERTIFICATE = "site_certificate"


@dataclass(frozen=True)
class TicketDraft:
    """The subject and the text (Markdown) of a ticket nobody sent yet."""

    subject: str
    body: str


def _site_certificate(actor: Any, ref: Any) -> TicketDraft | None:
    """The certificate of a custom domain (#488): only for the administrator, who manages the domains."""
    from skeleton.access.policies import is_organization_admin
    from skeleton.tenancy.site_domains import custom_domains_enabled, site_domains

    if not custom_domains_enabled() or not is_organization_admin(actor):
        return None
    record = site_domains().filter(pk=ref).first()
    if record is None:
        return None
    return TicketDraft(
        subject=gettext("Certificado para %(domain)s") % {"domain": record.domain},
        body=gettext(
            "Cadastramos o domínio %(domain)s como endereço próprio da organização e o apontamos para a "
            "plataforma. Falta emitir o certificado (HTTPS) dele."
        )
        % {"domain": record.domain},
    )


_DRAFTS: dict[str, Callable[[Any, Any], TicketDraft | None]] = {SITE_CERTIFICATE: _site_certificate}


def ticket_draft(*, actor: Any, code: Any, ref: Any) -> TicketDraft | None:
    """The draft ``code`` about ``ref``; ``None`` when unknown, not theirs or not allowed to this person."""
    from uuid import UUID

    build = _DRAFTS.get(str(code))
    try:
        found = UUID(str(ref))
    except ValueError:
        return None
    return build(actor, found) if build is not None else None


def draft_url(actor: Any, organization_id: Any, code: str, ref: Any) -> str | None:
    """The channel's "new ticket" page with the draft; ``None`` where the channel is not effective."""
    from urllib.parse import urlencode

    from django.urls import NoReverseMatch, reverse

    from skeleton.system.gates import Gates

    from .channel import support_channel

    channel = support_channel()
    if channel is None or not channel.new_url_name or not Gates(actor).effective(channel.owner_app):
        return None
    try:
        base = reverse(channel.new_url_name, kwargs={"organization_id": organization_id})
    except NoReverseMatch:
        return None
    return base + "?" + urlencode({"draft": code, "ref": str(ref)})
