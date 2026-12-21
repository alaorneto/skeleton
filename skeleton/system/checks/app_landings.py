"""E078 (#1471): a landing page an app ships is invalid.

The page is read at check time (format, references, markers, core range and the
``<app_id>.landing.<slug>`` id rule) by ``skeleton.appearance.landings``; the app itself loads
normally and an invalid page simply is not offered. The message names the app, the page and the
problem, never a path of the server.
"""

from django.core.checks import Error, register


@register()
def app_landing_checks(app_configs=None, **kwargs):
    from skeleton.appearance.landings import declared_landing_problems

    from ..app_registry import all_apps

    return [
        Error(
            f"A app {manifest.app_label} declara a landing page {slug} inválida: {message}",
            hint="Rode manage.py appearance landing-check no diretório dela e corrija; veja docs/landing-pages.md.",
            obj=manifest.app_label,
            id="skeleton.E078",
        )
        for manifest in all_apps()
        for slug, message in declared_landing_problems(manifest)
    ]
