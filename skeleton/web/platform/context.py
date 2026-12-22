"""Template context of the platform pages: the lazy update notice (#501), the apps' screens (#1058) and the search (#1276)."""

from django.utils.functional import SimpleLazyObject

from skeleton.accounts.platform import UPDATES_OPERATE, has_platform_capability


def platform_update_notice(request):
    """Lazy update notice for /platform/ pages; empty elsewhere and for users without updates.operate."""
    user = getattr(request, "user", None)
    if (
        not getattr(request, "path", "").startswith("/platform/")
        or not getattr(user, "is_authenticated", False)
        or not has_platform_capability(user, UPDATES_OPERATE)
    ):
        return {}
    from skeleton.system.releases import update_notice

    return {"platform_update_notice": SimpleLazyObject(lambda: update_notice() or {})}


def platform_notifications(request):
    """Lazy unread count of the platform's inbox (#787): read only when a template shows it."""
    user = getattr(request, "user", None)
    if not getattr(user, "is_authenticated", False):
        return {}

    memo: dict[str, int] = {}

    def count():
        if "n" not in memo:
            # Counted with the header's counters when the shell drew them (#1168).
            counted = getattr(request, "_skeleton_platform_unread", None)
            if counted is None:
                from skeleton.notifications.platform import unread_count

                counted = unread_count(user)
            memo["n"] = counted
        return memo["n"]

    # The rail shows the number (#1483); the other places only test whether there is something (#815).
    return {"platform_unread": SimpleLazyObject(count)}


def platform_app_screens(request):
    """The platform screens of the installed apps, for the platform menu (#1058); empty elsewhere.

    Only for the platform administrator, the only one ``app_screen`` lets in; a link grants
    nothing: the screen keeps the platform guard (and the recent authentication when sensitive).
    The screen of the support channel (#1283) comes apart, with how many tickets wait for the platform.
    """
    from skeleton.accounts.platform import is_platform_admin

    user = getattr(request, "user", None)
    path = getattr(request, "path", "")
    if not path.startswith("/platform/") or not getattr(user, "is_authenticated", False) or not is_platform_admin(user):
        return {}
    from django.urls import reverse

    from skeleton.support.channel import support_channel
    from skeleton.system.administration import platform_screens
    from skeleton.system.app_icons import EntryIcon, entry_icon, icons_shared_between_apps

    channel = support_channel()
    support = None
    screens = platform_screens()
    shared = icons_shared_between_apps() if screens else None
    entries = []
    for manifest, screen in screens:
        url = reverse("platform:app-screen", kwargs={"app_label": manifest.app_label, "screen_id": screen.id})
        icon = entry_icon(manifest, manifest.navigation[0], shared=shared) if manifest.navigation else EntryIcon()
        entry = {
            "label": screen.label,
            "icon": icon.concept,
            "icon_svg": icon.markup,
            "url": url,
            "current": path.startswith(url),
        }
        if channel is not None and (manifest.app_label, screen.id) == (channel.owner_app, channel.screen_id):
            support = {**entry, "count_label": SimpleLazyObject(lambda: _tickets_waiting(user, channel.owner_app))}
        else:
            entries.append(entry)
    return {"platform_app_screens": entries, "platform_support_screen": support}


def _tickets_waiting(user, app_label):
    """How many open tickets wait for the platform, as the rail writes it; empty without any."""
    from skeleton.notifications.inbox import counter_label
    from skeleton.support.models import AWAITING_PLATFORM
    from skeleton.support.services import queue

    waiting = queue(user=user, app_label=app_label, awaiting=AWAITING_PLATFORM).count()
    return counter_label(waiting) if waiting else ""


def platform_search(request):
    """The header's search box and the Ctrl K palette on /platform/ (#1276), for whoever holds a platform role.

    The organization's own processor fills the same names inside ``/o/<org>/``; here they point to the
    platform's search, which answers each group by the guard of the screen it links to.
    """
    from skeleton.accounts.platform import platform_capabilities

    user = getattr(request, "user", None)
    if (
        not getattr(request, "path", "").startswith("/platform/")
        or not getattr(user, "is_authenticated", False)
        or not platform_capabilities(user)
    ):
        return {}
    from django.urls import reverse

    return {
        "global_search_url": reverse("platform:search"),
        "global_search_palette_url": reverse("platform:search-palette"),
        "global_search_scope": "platform",
    }
