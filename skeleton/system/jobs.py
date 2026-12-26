"""Jobs of the system app: scheduled package changes (#1032) and the update check without agent (#502).

``system.packages_due`` (global, hourly, always scheduled) applies the base package changes and
add-on removals the package policy scheduled for the end of a period: ``apply_due`` materializes
the organizations with something due and applies each one in its own system context and
transaction. With nothing scheduled it only reads and writes nothing.

Opt-in (``SKELETON_UPDATE_REPOSITORY``): one GET to the fixed GitHub API host, through
``skeleton.common.outbound_http`` only, with a generic User-Agent and no installation identifier.
Only ``tag_name`` is read and validated; the release URL shown is built here from the validated
repository and tag. Nothing is verified by signature and nothing is installed: the result is an
informative notice kept in the cache, never application data.
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from django.conf import settings

UPDATE_CHECK_JOB = "system.update_check"
UPDATE_NOTICE_JOB = "system.update_notice"
PACKAGES_DUE_JOB = "system.packages_due"
SUITE_COMPOSITION_JOB = "system.suite_composition"
NATIVE_CLIENTS_SYNC_JOB = "native_clients.sync"
GITHUB_NOTICE_KEY = "skeleton:update-notice:github"
TAG = re.compile(r"v?(\d+(?:\.\d+){1,2}(?:[a-z0-9.+-]*)?)\Z")
logger = logging.getLogger("skeleton.system.updates")


def _interval_hours():
    return max(1, int(getattr(settings, "SKELETON_UPDATE_CHECK_HOURS", 24) or 1))


def _installed_version():
    from skeleton.versioning import core_version

    return core_version()["version"]


def _headers():
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "django-skeleton",
    }
    path = getattr(settings, "SKELETON_UPDATE_GITHUB_TOKEN_FILE", None)
    if path:
        try:
            token = Path(path).read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            token = ""
        if not token or any(character.isspace() for character in token):
            logger.warning("update_token_unreadable", extra={"event": "update_token_unreadable"})
            return None
        headers["Authorization"] = f"Bearer {token}"
    return headers


def update_check(**payload):
    """Look up the latest release of the configured repository; keep the previous result on failure."""
    import json

    from django.core.cache import cache
    from packaging.version import InvalidVersion, Version

    from skeleton.common import outbound_http
    from skeleton.system.releases import GITHUB_REPOSITORY

    repository = getattr(settings, "SKELETON_UPDATE_REPOSITORY", "") or ""
    if getattr(settings, "SKELETON_AGENT_SOCKET", None) or not repository:
        return
    if not GITHUB_REPOSITORY.fullmatch(repository):
        logger.warning("update_repository_invalid", extra={"event": "update_repository_invalid"})
        return
    headers = _headers()
    if headers is None:
        return
    url = f"https://api.github.com/repos/{repository}/releases/latest"  # The host is fixed here.
    try:
        response = outbound_http.request("GET", url, headers=headers, max_response_bytes=1024 * 1024)
    except Exception:  # noqa: BLE001 - network failure: the next window tries again
        logger.warning("update_check_failed", extra={"event": "update_check_failed"})
        return
    try:
        if response.status != 200 or response.truncated:
            raise ValueError(response.status)
        body = json.loads(response.body)
        tag = body.get("tag_name") if isinstance(body, dict) else None
        match = TAG.fullmatch(tag) if isinstance(tag, str) else None
        if match is None:
            raise ValueError("tag")
        latest = Version(match.group(1))
        installed = _installed_version()
        newer = installed is None or latest > Version(installed)
    except (ValueError, TypeError, InvalidVersion):
        logger.warning(
            "update_check_failed",
            extra={"event": "update_check_failed", "status": getattr(response, "status", None)},
        )
        return
    notice = {
        "latest": str(latest),
        "newer": newer,
        "url": f"https://github.com/{repository}/releases/tag/{tag}",  # Built here; html_url is ignored.
        "checked_at": datetime.now(UTC).isoformat(),
    }
    try:
        cache.set(GITHUB_NOTICE_KEY, notice, int(timedelta(hours=3 * _interval_hours()).total_seconds()))
    except Exception:  # noqa: BLE001 - a cache outage only delays the notice
        logger.warning("update_check_failed", extra={"event": "update_check_failed"})


def packages_due(**payload):
    """Apply the package changes due now (#1032); one transaction per organization."""
    from .product_packages import apply_due

    return apply_due()


def default_apps(**payload):
    """Turn on the first-party default-on apps where never switched (#1327); one transaction per organization."""
    from .default_apps import apply_default_apps

    return apply_default_apps()


def suite_composition(*, suite_id, entering, leaving, **payload):
    """A suite's members changed with its new version (#1142); one transaction per organization."""
    from .product_packages import spread_suite_composition

    return spread_suite_composition(suite_id, set(entering.split()), set(leaving.split()))


def update_notice(**payload):
    """``system.update_notice`` (#1165): read the agent's update status and keep the menu notice.

    Pages only read the cache this job writes; with the agent down, the notice is dropped for a
    minute and the next run asks again. Nothing is downloaded and nothing goes to the database.
    """
    from .releases import refresh_update_notice

    refresh_update_notice()


def register_package_jobs():
    """``system.packages_due`` (#1032): global, hourly and always scheduled."""
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(
        JobType(
            PACKAGES_DUE_JOB,
            packages_due,
            {},
            run_as="system",
            max_attempts=3,
            scope="global",
            owner_app="sk_system",
            # apply_due opens one system context and transaction per organization.
            transactional=False,
        )
    )
    register_periodic(PACKAGES_DUE_JOB, PACKAGES_DUE_JOB, every=timedelta(hours=1), per_organization=False)
    from .default_apps import JOB as DEFAULT_APPS_JOB

    # First-party apps that come on by themselves (#1327): global, hourly and always scheduled.
    register_job_type(
        JobType(
            DEFAULT_APPS_JOB,
            default_apps,
            {},
            run_as="system",
            max_attempts=3,
            scope="global",
            owner_app="sk_system",
            # apply_default_apps opens one system context and transaction per organization.
            transactional=False,
        )
    )
    register_periodic(DEFAULT_APPS_JOB, DEFAULT_APPS_JOB, every=timedelta(hours=1), per_organization=False)
    # Enqueued by the inventory sync when a suite gains or loses members (#1142): app labels only.
    # "text", since every member enters at once when a suite is installed (#1549).
    register_job_type(
        JobType(
            SUITE_COMPOSITION_JOB,
            suite_composition,
            {"suite_id": "str", "entering": "text", "leaving": "text"},
            run_as="system",
            max_attempts=3,
            scope="global",
            owner_app="sk_system",
            transactional=False,
        )
    )


def register_system_jobs():
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(
        JobType(
            UPDATE_CHECK_JOB, update_check, {}, run_as="system", max_attempts=1, scope="global", owner_app="sk_system"
        )
    )
    # Releases of native clients (#606): only with the operator's configuration file.
    from .native_clients.sync import sync_all

    register_job_type(
        JobType(
            NATIVE_CLIENTS_SYNC_JOB,
            sync_all,
            {},
            run_as="system",
            max_attempts=1,
            scope="global",
            owner_app="sk_system",
            transactional=False,
        )
    )
    if getattr(settings, "SKELETON_NATIVE_CLIENTS_CONFIG", ""):
        register_periodic(
            NATIVE_CLIENTS_SYNC_JOB,
            NATIVE_CLIENTS_SYNC_JOB,
            every=timedelta(hours=max(1, int(getattr(settings, "SKELETON_NATIVE_CLIENTS_SYNC_HOURS", 1) or 1))),
            per_organization=False,
        )
    register_job_type(
        JobType(
            UPDATE_NOTICE_JOB,
            update_notice,
            {},
            run_as="system",
            max_attempts=1,
            scope="global",
            owner_app="sk_system",
            transactional=False,
        )
    )
    if getattr(settings, "SKELETON_AGENT_SOCKET", None):
        from .releases import NOTICE_INTERVAL

        register_periodic(UPDATE_NOTICE_JOB, UPDATE_NOTICE_JOB, every=NOTICE_INTERVAL, per_organization=False)
    repository = getattr(settings, "SKELETON_UPDATE_REPOSITORY", "") or ""
    if repository and not getattr(settings, "SKELETON_AGENT_SOCKET", None):
        register_periodic(
            UPDATE_CHECK_JOB,
            UPDATE_CHECK_JOB,
            every=timedelta(hours=_interval_hours()),
            per_organization=False,
        )
