"""Checks E071 and E072 (#1278): the help articles apps declare and the help center of the instance."""

from django.core.checks import Error, register


@register()
def help_checks(app_configs=None, **kwargs):
    from skeleton.system.help import help_center_problems, help_problems

    errors = [
        Error(
            f"A app {label} declara artigos de ajuda inválidos: {reason}",
            hint="Rode package doctor na raiz da app e corrija runtime.help; veja docs/extending.md (artigos de ajuda).",
            obj=label,
            id="skeleton.E071",
        )
        for label, reason in sorted(help_problems().items())
    ]
    errors.extend(
        Error(
            problem,
            hint="Corrija o register_help_center da app (docs/extending.md, central de Ajuda).",
            id="skeleton.E072",
        )
        for problem in help_center_problems()
    )
    return errors
