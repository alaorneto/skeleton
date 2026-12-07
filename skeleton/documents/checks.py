"""E064 (#1189): a document template an app ships is invalid.

The template is read at check time by ``skeleton.documents.app_templates`` (package format, page
fields and placeholders by the core's rules); the app itself loads normally and an invalid
template simply stays out of the models offered. The message names the app, the template and the
problem, never a path of the server.
"""

from django.core.checks import Error, register


@register()
def app_document_template_checks(app_configs=None, **kwargs):
    from skeleton.system.app_registry import all_apps

    from .app_templates import declared_template_problems

    errors = []
    for manifest in all_apps():
        for slug, message in declared_template_problems(manifest):
            errors.append(
                Error(
                    f"A app {manifest.app_label} declara o template de documento {slug} inválido: {message}",
                    hint="Rode package doctor na raiz da app e corrija o document-template.json; veja docs/documents.md.",
                    obj=manifest.app_label,
                    id="skeleton.E064",
                )
            )
    return errors
