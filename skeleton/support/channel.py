"""The support channel of the platform (#1283): the one app through which organizations reach it.

The app registers itself with :func:`register_support_channel` in ``AppConfig.ready()``, naming
its platform screen (``administration.screens`` with ``scope: "platform"`` and ``kind: "custom"``):
the platform's queue and the target of the platform notice of a ticket. The core never imports
the channel: it knows only its label and the screen id. Registration never raises, so one app
never stops the instance; a second, different channel and a channel the instance cannot serve
are reported by check ``skeleton.E073``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SupportChannel:
    """The support channel app and its platform screen (the queue and each ticket, by query).

    ``new_url_name`` is the route of the organization's "new ticket" page (it receives only
    ``organization_id``); with it, screens of the core offer a ticket already written
    (``skeleton/support/drafts.py``, #1489).
    """

    owner_app: str
    screen_id: str
    new_url_name: str = ""


_channels: list[SupportChannel] = []
_rejected: list[str] = []


def register_support_channel(channel: SupportChannel) -> SupportChannel:
    """Register in ``AppConfig.ready()``; the same object again changes nothing."""
    if not isinstance(channel, SupportChannel):
        _reject(f"{channel!r}: register_support_channel takes a SupportChannel")
        return channel
    if _channels and _channels[0] != channel:
        _reject(f"{channel.owner_app}: the support channel of {_channels[0].owner_app} is already registered")
        return _channels[0]
    if not _channels:
        _channels.append(channel)
    return channel


def support_channel() -> SupportChannel | None:
    return _channels[0] if _channels else None


def channel_problems() -> list[str]:
    """Refused registrations and a channel the instance cannot serve (check E073)."""
    from skeleton.system.app_registry import get_app

    problems = list(_rejected)
    channel = support_channel()
    if channel is None:
        return problems
    try:
        manifest = get_app(channel.owner_app)
    except KeyError:
        return [*problems, f"{channel.owner_app}: the owner of the support channel is not an installed app"]
    if manifest.library:
        problems.append(f"{channel.owner_app}: a first-party library cannot be the support channel")
    screen = next((item for item in manifest.administration.screens if item.id == channel.screen_id), None)
    if screen is None or screen.scope != "platform" or screen.kind != "custom":
        problems.append(
            f"{channel.owner_app}: {channel.screen_id} is not a platform screen (scope platform, kind custom) of the app"
        )
    return problems


def ticket_url(organization_id: Any, ticket_id: Any) -> str | None:
    """The channel's platform screen for one ticket; ``None`` without a channel or its route."""
    from urllib.parse import urlencode

    from django.urls import NoReverseMatch, reverse

    channel = support_channel()
    if channel is None:
        return None
    try:
        base = reverse("platform:app-screen", kwargs={"app_label": channel.owner_app, "screen_id": channel.screen_id})
    except NoReverseMatch:
        return None
    return base + "?" + urlencode({"organization": str(organization_id), "ticket": str(ticket_id)})


def _reject(problem: str) -> None:
    if problem not in _rejected:
        _rejected.append(problem)


def unregister_support_channel() -> None:
    """Tests only: remove the registration (restore it at the end of the test)."""
    _channels.clear()
    _rejected.clear()
