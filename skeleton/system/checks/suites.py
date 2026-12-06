"""E063/W063 (#1149): the installed suites and their members agree.

``E063``: a suite of the inventory misses a member it requires (or a chosen optional one), a
member is at another version than the suite, or a member's manifest names another suite.
``W063``: an app declares a suite in its manifest but that suite is not installed: a legacy
standalone install (format 3 index or manual upload) that the next suite installation adopts.
The messages name suites and apps only, never a path of the server.
"""

from django.core.checks import Error, Warning, register


@register()
def suite_checks(app_configs=None, **kwargs):
    from ..app_registry import all_apps, all_suites

    apps = {manifest.app_id or manifest.app_label: manifest for manifest in all_apps()}
    problems = []
    members = set()
    for suite in all_suites():
        for app_id in suite.members:
            members.add(app_id)
            manifest = apps.get(app_id)
            if manifest is None:
                problems.append(
                    Error(
                        f"A suíte {suite.suite_id} {suite.version} exige a app {app_id}, que não está instalada.",
                        hint="Reinstale a suíte pela área de atualizações; veja docs/updates.md.",
                        obj=suite.suite_id,
                        id="skeleton.E063",
                    )
                )
                continue
            declared = (manifest.canonical or {}).get("suite")
            if declared != suite.suite_id:
                problems.append(
                    Error(
                        f"A app {app_id} está na suíte {suite.suite_id}, mas o manifesto dela não a declara.",
                        hint="Instale a versão da app publicada com a suíte; veja docs/updates.md.",
                        obj=suite.suite_id,
                        id="skeleton.E063",
                    )
                )
            if manifest.version != suite.version:
                problems.append(
                    Error(
                        f"A app {app_id} {manifest.version} diverge da suíte {suite.suite_id} {suite.version}.",
                        hint="Atualize a suíte inteira pela área de atualizações; os membros têm a versão da suíte.",
                        obj=suite.suite_id,
                        id="skeleton.E063",
                    )
                )
    for app_id, manifest in sorted(apps.items()):
        declared = (manifest.canonical or {}).get("suite")
        if declared and app_id not in members:
            problems.append(
                Warning(
                    f"A app {app_id} pertence à suíte {declared}, que não está instalada: a app está avulsa.",
                    hint="Instale a suíte assinada pela área de atualizações para que ela adote a app.",
                    obj=manifest.app_label,
                    id="skeleton.W063",
                )
            )
    return problems
