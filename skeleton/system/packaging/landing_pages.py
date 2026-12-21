"""The landing pages an app ships (#1471), checked by package build and package doctor.

Each entry of ``runtime.landing_pages`` names a directory of the app with the landing page package
format. The reader (``skeleton.appearance.landing_format``) imports nothing from Django, so this
runs where ``package build`` runs, without settings.
"""

from pathlib import Path

from packaging.specifiers import SpecifierSet

LANDING_PAGES_CORE_MINIMUM = "0.40.0"
MAX_LANDING_PAGES = 4


def landing_id(app_id, slug):
    """The id the landing.json of an app's page must have: ``<app_id>.landing.<slug>``."""
    return f"{app_id}.landing.{slug}"


def landing_page_problems(root, manifest):
    """``[(slug, code, message, path, line)]`` of every declared page; ``[]`` when all are valid.

    ``code`` is a code of ``landing_format.ERROR_CODES``, or ``landing_id`` (the id is not
    ``<app_id>.landing.<slug>``) or ``landing_compatibility`` (the lowest core of the app is
    outside the range of the page).
    """
    from skeleton.appearance.landing_format import LandingError, read_landing_directory

    from .themes import _app_floor

    problems = []
    root = Path(root).resolve()
    for entry in manifest["runtime"].get("landing_pages", ()):
        slug, directory = entry["slug"], (root / entry["path"]).resolve()
        if not directory.is_relative_to(root):
            problems.append((slug, "archive", "The landing directory escapes the application root.", entry["path"], 0))
            continue
        try:
            source = read_landing_directory(directory)
        except LandingError as error:
            problems.append((slug, error.code, str(error), error.path, error.line))
            continue
        expected = landing_id(manifest["app_id"], slug)
        if source.id != expected:
            problems.append((slug, "landing_id", f"landing.json id must be {expected}.", "landing.json", 0))
        floor = _app_floor(manifest["compatibility"]["skeleton"])
        if floor is not None and not SpecifierSet(source.compatibility).contains(floor, prereleases=True):
            message = f"The lowest core of the app ({floor}) is outside the page range {source.compatibility}."
            problems.append((slug, "landing_compatibility", message, "landing.json", 0))
    return problems
