"""Check E073 (#1283): the support channel of the platform."""

from django.core.checks import Error, register


@register()
def support_channel_checks(app_configs=None, **kwargs):
    from .channel import channel_problems

    return [
        Error(
            problem,
            hint="Corrija o register_support_channel da app (docs/extending.md, canal de suporte da plataforma).",
            id="skeleton.E073",
        )
        for problem in channel_problems()
    ]
