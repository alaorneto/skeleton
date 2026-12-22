"""The Ajuda of each person (#1328): which apps' articles she reads, from every organization she is in.

The help catalog (:mod:`skeleton.system.help`) is one per person, the same wherever the button is
opened. Its rule needs facts of every organization of the person:

- ``member`` articles of an app: the app is effective in an organization of the person where the
  help center is effective too;
- ``organization_admin`` articles: the same, in an organization she administers (``apps.manage``
  or ``members.manage``);
- ``platform`` articles: she holds a platform role (who sees "Administrar plataforma");
- who is in no organization reads the ``member`` articles of the help center itself (#1491): how to
  accept an invitation, ask to join and change the password.

A request selects one tenant only, and another organization's apps are behind its RLS. So those
facts are copied, outside the request, into :class:`~skeleton.system.models.HelpScope`: one row per
active member of an organization with the labels of the apps effective there and whether the
member administers it. The person reads her own rows of every organization (self-discovery by
``user``), as the cross-organization inbox reads ``NotificationRecipient``. A row holds app labels
and a flag only: nothing that names or describes the organization.

The rows of an organization are rewritten by :func:`refresh_here`, in that organization's system
context and transaction:

- by the consumer of ``membership.created``, ``membership.deactivated``, ``app.enabled`` and
  ``app.disabled`` (one delivery per event, after the commit);
- by the periodic job ``system.help_scope``, hourly per organization, which also follows role
  changes (they publish no event).

The organization of the request is always read live (its app states and the person's
capabilities), so a change there shows on the next page; only the other organizations wait for
the refresh. Removing the rows of someone who is no longer a member is the retention of this
operational table, declared here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

logger = logging.getLogger("skeleton.system.help_scope")

JOB = "system.help_scope"
CONSUMER = "system.help_scope"
EVENTS = ("membership.created", "membership.deactivated", "app.enabled", "app.disabled")
ADMIN_CAPABILITIES = frozenset({"apps.manage", "members.manage"})
_MEMO = "skeleton.system.help_scope"


@dataclass(frozen=True)
class PersonHelpScope:
    """App labels whose articles one person reads, by audience; ``platform`` for platform articles."""

    member_apps: frozenset[str] = frozenset()
    admin_apps: frozenset[str] = frozenset()
    platform: bool = False

    @property
    def empty(self) -> bool:
        return not (self.member_apps or self.admin_apps or self.platform)


def _effective_apps() -> list[str]:
    """Labels of the apps (never libraries) effective in the organization of the context, sorted."""
    from .applications import application_states

    return sorted(
        label for label, state in application_states().items() if state.get("effective") and not state.get("library")
    )


def refresh_here() -> int:
    """Rewrite the rows of the organization of the context; returns how many rows changed.

    Runs in the organization's system context (jobs and consumers). One row per active member;
    rows of people who left are removed. Without a registered help center it writes nothing.
    """
    from django.utils import timezone

    from skeleton.access.capabilities import memberships_holding
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.models import Membership

    from .help import help_center
    from .models import HelpScope

    organization_id = current_context().organization_id
    if organization_id is None or help_center() is None:
        return 0  # Without a center nobody reads the copy.
    apps = _effective_apps()
    admins = memberships_holding(ADMIN_CAPABILITIES)
    wanted = {
        user_id: membership_id in admins
        for membership_id, user_id in Membership.objects.filter(is_active=True, deleted_at__isnull=True).values_list(
            "pk", "user_id"
        )
    }
    existing = {row.user_id: row for row in HelpScope.objects.all()}
    now = timezone.now()
    changed = 0
    new = [
        HelpScope(organization_id=organization_id, user_id=user_id, apps=apps, admin=admin)
        for user_id, admin in wanted.items()
        if user_id not in existing
    ]
    if new:
        HelpScope.objects.bulk_create(new)
        changed += len(new)
    for admin in (True, False):
        stale = [
            row.pk
            for user_id, row in existing.items()
            if wanted.get(user_id) is admin and (row.apps != apps or row.admin is not admin)
        ]
        if stale:
            changed += HelpScope.objects.filter(pk__in=stale).update(apps=apps, admin=admin, updated_at=now)
    gone = [row.pk for user_id, row in existing.items() if user_id not in wanted]
    if gone:
        # The retention of this operational table: the copy of a former member.
        changed += HelpScope.objects.filter(pk__in=gone).delete()[0]
    return changed


def refresh_job(**payload: Any) -> int:
    """``system.help_scope``: one organization, in its system context and transaction."""
    return refresh_here()


def on_event(envelope: Any) -> None:
    """Consumer of the membership and activation events (system context of the event's organization)."""
    refresh_here()


def register_help_scope() -> None:
    """Called from ``SystemConfig.ready()``: the job and its hourly schedule.

    The event consumers come with the help center (``register_help_center``): without one nobody
    reads the copy, and a membership or an activation enqueues nothing more.
    """
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(JobType(JOB, refresh_job, {}, run_as="system", max_attempts=3, owner_app="sk_system"))
    register_periodic(JOB, JOB, every=timedelta(hours=1))


def register_help_scope_consumers() -> None:
    """Refresh the copy right after the membership and activation events; called by ``register_help_center``."""
    from skeleton.events.registry import register_consumer

    for code in EVENTS:
        register_consumer(code, f"{CONSUMER}.{code}", on_event, owner_app="sk_system")


def unregister_help_scope_consumers() -> None:
    """Undo :func:`register_help_scope_consumers` (``unregister_help_center``, in tests)."""
    from skeleton.events.registry import unregister_consumer

    for code in EVENTS:
        unregister_consumer(f"{CONSUMER}.{code}")


# --- Read side: the person's scope in a request ------------------------------------------------


def person_help_scope(user: Any, *, organization_ids: Any = None) -> PersonHelpScope:
    """The scope of ``user`` (the actor of the context), memoized for the request.

    ``organization_ids`` are the person's active memberships when the caller already read them
    (the shell does); otherwise they are read here. The organization of the context is read live.
    """
    from skeleton.tenancy.context import current_context, request_cache

    from .help import help_center

    center = help_center()
    if center is None or not getattr(user, "is_authenticated", False):
        return PersonHelpScope()
    context = current_context()
    if context.external:
        return PersonHelpScope()
    cache = request_cache()
    key = (_MEMO, context.using, user.pk, context.organization_id)
    if cache is not None and key in cache:
        return cache[key]
    scope = _load(user, center.owner_app, organization_ids)
    if cache is not None:
        cache[key] = scope
    return scope


def _load(user: Any, center_app: str, organization_ids: Any) -> PersonHelpScope:
    from skeleton.accounts.platform import is_platform_admin, platform_capabilities
    from skeleton.tenancy.context import current_context, memberships_for_user, own_rows

    from .models import HelpScope

    platform = is_platform_admin(user) or bool(platform_capabilities(user))
    if organization_ids is None:
        organization_ids = [item["organization_id"] for item in memberships_for_user(user)]
    organization_ids = set(organization_ids)
    current = current_context().organization_id
    # Who is in no organization yet reads only the help center's own articles: how to get in (#1491).
    member: set[str] = set() if organization_ids else {center_app}
    admin: set[str] = set()
    others = organization_ids - {current}
    if others:
        rows = own_rows(HelpScope, user).filter(organization_id__in=others).values_list("apps", "admin")
        for apps, is_admin in rows:
            labels = set(apps) if isinstance(apps, list) else set()
            if center_app not in labels:
                continue
            member |= labels
            if is_admin:
                admin |= labels
    if current is not None and current in organization_ids:
        live = set(_effective_apps())
        if center_app in live:
            from skeleton.access.capabilities import capabilities_for

            member |= live
            if capabilities_for(user) & ADMIN_CAPABILITIES:
                admin |= live
    return PersonHelpScope(frozenset(member), frozenset(admin), platform)
