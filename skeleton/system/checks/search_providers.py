"""Check E070 (#1245): the search providers registered by apps and by the core."""

from django.core.checks import Error, register


@register()
def search_provider_checks(app_configs=None, **kwargs):
    from skeleton.system.search_providers import search_provider_problems

    return [
        Error(
            problem,
            hint="Corrija o register_search_provider da app (docs/extending.md, provedores de busca).",
            id="skeleton.E070",
        )
        for problem in search_provider_problems()
    ]
