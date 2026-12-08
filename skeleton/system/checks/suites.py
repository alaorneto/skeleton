"""E063/W063 (#1149): the installed suites and their members agree.

``E063``: a suite of the inventory misses a member it requires (or a chosen optional one), a
member is at another version than the suite, or a member's manifest names another suite.
``W063``: an app declares a suite in its manifest but that suite is not installed: a legacy
standalone install (format 3 index or manual upload) that the next suite installation adopts.

Under development (#1192) the suite of the ``SKELETON_DEV_APPS`` checkouts is read from the
``suite.json`` above them and checked the same way, except that a member left out of
``SKELETON_DEV_APPS`` is the developer's choice, not an error. A checkout that declares a suite
without that ``suite.json`` gets its own ``W063``. The messages name suites and apps only, never
a path of the server.
"""

from django.core.checks import Error, Warning, register


@register()
def suite_checks(app_configs=None, **kwargs):
    from skeleton.conf.dev_apps import registered_checkouts

    from ..app_registry import all_apps, all_suites

    checkouts = registered_checkouts()
    apps = {manifest.app_id or manifest.app_label: manifest for manifest in all_apps()}
    problems = []
    members = set()
    for suite in all_suites():
        for app_id in suite.members:
            members.add(app_id)
            manifest = apps.get(app_id)
            if manifest is None:
                if suite.origin == "development":
                    continue  # Not in SKELETON_DEV_APPS: the developer loaded part of the suite.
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
                        hint=(
                            "Mude a versão da suíte e das apps juntas com package suite-version."
                            if suite.origin == "development"
                            else "Atualize a suíte inteira pela área de atualizações; os membros têm a versão da suíte."
                        ),
                        obj=suite.suite_id,
                        id="skeleton.E063",
                    )
                )
    for app_id, manifest in sorted(apps.items()):
        declared = (manifest.canonical or {}).get("suite")
        if declared and app_id not in members and manifest.package_name in checkouts:
            problems.append(
                Warning(
                    f"A app {app_id} pertence à suíte {declared}, mas o diretório acima do checkout dela "
                    "não tem o suite.json dessa suíte.",
                    hint="Clone o repositório da suíte inteiro e aponte SKELETON_DEV_APPS para as apps dentro "
                    "dele; veja docs/extending.md.",
                    obj=manifest.app_label,
                    id="skeleton.W063",
                )
            )
        elif declared and app_id not in members:
            problems.append(
                Warning(
                    f"A app {app_id} pertence à suíte {declared}, que não está instalada: a app está avulsa.",
                    hint="Instale a suíte assinada pela área de atualizações para que ela adote a app.",
                    obj=manifest.app_label,
                    id="skeleton.W063",
                )
            )
    return problems
