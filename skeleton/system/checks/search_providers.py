"""Checks E070 (#1245) and E075 (#1382): search providers and context signals registered by apps and the core."""

from django.core.checks import Error, register


@register()
def search_provider_checks(app_configs=None, **kwargs):
    from skeleton.system.search_providers import search_provider_problems, search_signal_problems

    errors = [
        Error(
            problem,
            hint="Corrija o register_search_provider da app (docs/extending.md, provedores de busca).",
            id="skeleton.E070",
        )
        for problem in search_provider_problems()
    ]
    errors.extend(
        Error(
            problem,
            hint="Corrija o register_search_signal da app (docs/extending.md, sinais de contexto).",
            id="skeleton.E075",
        )
        for problem in search_signal_problems()
    )
    return errors
