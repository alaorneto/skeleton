"""E055 (#1059): an access profile or contribution an app declares cannot be reconciled safely.

The profile ID is not ``<app_label>.<name>`` of the declaring app or repeats another app's, or a
table permission names a table outside the app, a table that does not take table permissions
(not an exposed ``SecuredRecord``) or an action that is not a table action. A profile never
carries a capability: the manifest has no field for one. A contribution to a profile no app
offers is not an error: it stays inert until that app is installed.
"""

import re

from django.core.checks import Error, register

_PROFILE_ID = re.compile(r"(?=.{3,64}\Z)[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\Z")


def _table_problem(app_label, table_key, actions):
    from skeleton.access.policies import ACTIONS
    from skeleton.common.models import SecuredRecord
    from skeleton.system.registry import get_spec

    try:
        spec = get_spec(table_key)
    except KeyError:
        return f"a tabela {table_key} não está registrada"
    if spec.model._meta.app_label != app_label:
        return f"a tabela {table_key} é de outra app"
    if not spec.expose_api or not issubclass(spec.model, SecuredRecord):
        return f"a tabela {table_key} não aceita permissões de tabela"
    unknown = sorted(set(actions) - ACTIONS)
    if unknown:
        return f"ações que não são de tabela: {', '.join(unknown)}"
    return None


def profile_problems(manifests=None):
    """``[(app_label, problem)]`` of the access profiles and contributions of the installed apps."""
    from ..app_registry import all_apps

    manifests = all_apps() if manifests is None else manifests
    problems, owners = [], {}
    for manifest in manifests:
        label = manifest.app_label
        for profile in manifest.access_profiles:
            if not _PROFILE_ID.fullmatch(profile.id) or profile.id.split(".", 1)[0] != label:
                problems.append((label, f"o perfil {profile.id} não usa o prefixo {label}"))
            if profile.id in owners:
                problems.append((label, f"o perfil {profile.id} já é oferecido por {owners[profile.id]}"))
            owners.setdefault(profile.id, label)
            for permission in profile.table_permissions:
                problem = _table_problem(label, permission.table_key, permission.actions)
                if problem:
                    problems.append((label, f"perfil {profile.id}: {problem}"))
        for contribution in manifest.access_profile_contributions:
            if not _PROFILE_ID.fullmatch(contribution.profile) or contribution.profile.split(".", 1)[0] == label:
                problems.append((label, f"a contribuição para {contribution.profile} não nomeia perfil de outra app"))
            for permission in contribution.table_permissions:
                problem = _table_problem(label, permission.table_key, permission.actions)
                if problem:
                    problems.append((label, f"contribuição para {contribution.profile}: {problem}"))
    return problems


@register()
def access_profile_checks(app_configs=None, **kwargs):
    return [
        Error(
            f"Perfil de acesso inválido na app {app_label}: {problem}.",
            hint="Um perfil dá só permissões de tabela sobre tabelas expostas da própria app; veja "
            "docs/access-control.md#perfis-de-acesso-das-apps.",
            obj=app_label,
            id="skeleton.E055",
        )
        for app_label, problem in profile_problems()
    ]
