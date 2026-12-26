"""E065-E068 (#1200): the external integrations an app declares agree with the instance and its code.

``E065``: a host of ``runtime.outbound_hosts`` names a port the instance does not allow
(``SKELETON_OUTBOUND_HTTP_PORTS``): every call to it would be refused.
``E066`` (``check --deploy``): an installed app declares secrets or inbound webhooks and
``APP_SECRET_ENCRYPTION_KEYS`` is empty: nothing could be stored.
``E067``: an inbound webhook is declared without a registration, registered without being
declared, or bound to a job that is not of the same app, of ``run_as="system"`` (transactional, so
it runs in ``system_context``) and of payload ``{"delivery_id": "uuid"}``.
``W081`` (``check --deploy``, #1546): a required ``runtime.requirements`` of an installed app is missing or
invalid in this instance. The deployment agent refuses that before an operation starts; here it is only a
warning, or an agent from before the field, which cannot refuse it in time, would undo an operation for it.
``W080`` (#1546): an app has an ``AppSecretField`` and its manifest does not say it needs the keyring, so
the agent cannot know before installing it.
``E068``: a public link scope is declared without a handler or registered without being declared.
The messages name apps, hosts, codes and jobs only, never a value.
"""

from django.conf import settings
from django.core.checks import Error, Warning, register


def _apps():
    from ..app_registry import all_apps

    return all_apps()


@register()
def outbound_port_checks(app_configs=None, **kwargs):
    from skeleton.common.outbound_http import DEFAULT_PORTS

    allowed = set(getattr(settings, "SKELETON_OUTBOUND_HTTP_PORTS", DEFAULT_PORTS))
    problems = []
    for manifest in _apps():
        for host, port in manifest.outbound_hosts:
            if port not in allowed:
                problems.append(
                    Error(
                        f"A app {manifest.app_label} declara {host}:{port}, mas a porta {port} não está em "
                        "SKELETON_OUTBOUND_HTTP_PORTS.",
                        hint="Inclua a porta em SKELETON_OUTBOUND_HTTP_PORTS ou use o host na porta 443.",
                        obj=manifest.app_label,
                        id="skeleton.E065",
                    )
                )
    return problems


@register(deploy=True)
def app_secret_keyring_checks(app_configs=None, **kwargs):
    if getattr(settings, "APP_SECRET_ENCRYPTION_KEYS", None):
        return []
    return [
        Error(
            f"A app {manifest.app_label} declara segredos ou webhooks recebidos, mas APP_SECRET_ENCRYPTION_KEYS "
            "está vazia.",
            hint="Em Configuração da instância, use Gerar chave em APP_SECRET_ENCRYPTION_KEYS e reinicie; no modo "
            "cluster ou com a variável no ambiente, defina uma chave Fernet lá.",
            obj=manifest.app_label,
            id="skeleton.E066",
        )
        for manifest in _apps()
        if manifest.secret_fields or manifest.inbound_webhooks
    ]


@register(deploy=True)
def instance_requirement_checks(app_configs=None, **kwargs):
    from skeleton.instance.resolve import instance_env
    from skeleton.system.packaging.requirements import APP_KEYRING, evaluate, unmet, uses_app_keyring

    environment = instance_env(settings.BASE_DIR).ENVIRON
    problems = []
    for manifest in _apps():
        if not manifest.requirements or manifest.canonical is None:
            continue
        for row in unmet(evaluate([manifest.canonical], environment.get, environment.get)):
            if row["setting"] == APP_KEYRING and uses_app_keyring(manifest.canonical["runtime"]):
                continue  # E066 says it.
            if row["kind"] == "setting" and row["state"] == "missing" and getattr(settings, row["setting"], None):
                continue  # The settings module of the project gives the value itself.
            state = "não está definida" if row["state"] == "missing" else "tem um valor inválido"
            problems.append(
                Warning(
                    f"A app {manifest.app_label} exige {row['setting']}, que {state}. {row['reason']}",
                    hint="Defina em Configuração da instância e reinicie."
                    if row["kind"] == "setting"
                    else "Defina a variável nos serviços da aplicação e do agente e recrie os containers.",
                    obj=manifest.app_label,
                    id="skeleton.W081",
                )
            )
    return problems


@register()
def undeclared_keyring_checks(app_configs=None, **kwargs):
    from skeleton.common.crypto import encrypted_fields
    from skeleton.system.packaging.requirements import APP_KEYRING

    users = {}
    for model, field in encrypted_fields(APP_KEYRING):
        users.setdefault(model._meta.app_label, f"{model._meta.label}.{field.name}")
    return [
        Warning(
            f"A app {manifest.app_label} cifra {users[manifest.app_label]} com {APP_KEYRING} e não declara isso em "
            "runtime.requirements: o agente não tem como conferir antes de instalar.",
            hint=f'Inclua {{"setting": "{APP_KEYRING}", "reason": "..."}} em runtime.requirements.',
            obj=manifest.app_label,
            id="skeleton.W080",
        )
        for manifest in _apps()
        if manifest.app_label in users and APP_KEYRING not in {item.name for item in manifest.requirements}
    ]


def _job_problem(registration):
    from skeleton.jobs.registry import get_job_type

    try:
        job_type = get_job_type(registration.handler_job)
    except KeyError:
        return "o job não está registrado"
    if job_type.owner_app != registration.app_label:
        return "o job não é da mesma app"
    if job_type.run_as != "system" or job_type.scope != "organization" or not job_type.transactional:
        return 'o job precisa de run_as="system" numa organização, em system_context (transactional)'
    if dict(job_type.payload_schema) != {"delivery_id": "uuid"}:
        return 'o payload do job precisa ser {"delivery_id": "uuid"}'
    return None


@register()
def inbound_webhook_checks(app_configs=None, **kwargs):
    from skeleton.integrations.inbound.registry import all_registrations

    manifests = {manifest.app_label: manifest for manifest in _apps()}
    registered = {(item.app_label, item.code): item for item in all_registrations()}
    problems = []
    for manifest in manifests.values():
        for webhook in manifest.inbound_webhooks:
            if (manifest.app_label, webhook.code) not in registered:
                problems.append(
                    Error(
                        f"O webhook {manifest.app_label}.{webhook.code} está em runtime.inbound_webhooks sem "
                        "register_inbound_webhook.",
                        hint="Registre o verificador e o job no ready() da app.",
                        obj=manifest.app_label,
                        id="skeleton.E067",
                    )
                )
    for (app_label, code), registration in registered.items():
        manifest = manifests.get(app_label)
        if manifest is None or code not in {item.code for item in manifest.inbound_webhooks}:
            problem = "não está declarado em runtime.inbound_webhooks"
        else:
            problem = _job_problem(registration)
        if problem:
            problems.append(
                Error(
                    f"O webhook {app_label}.{code}: {problem}.",
                    hint="Veja docs/webhooks.md#webhooks-recebidos-por-apps.",
                    obj=app_label,
                    id="skeleton.E067",
                )
            )
    return problems


@register()
def public_link_checks(app_configs=None, **kwargs):
    from skeleton.integrations.public_links.services import all_registrations

    manifests = {manifest.app_label: manifest for manifest in _apps()}
    registered = {(item.app_label, item.scope) for item in all_registrations()}
    problems = []
    for manifest in manifests.values():
        for scope in manifest.public_links:
            if (manifest.app_label, scope) not in registered:
                problems.append(
                    Error(
                        f"O escopo {manifest.app_label}.{scope} está em runtime.public_links sem register_public_link.",
                        hint="Registre o handler no ready() da app.",
                        obj=manifest.app_label,
                        id="skeleton.E068",
                    )
                )
    for app_label, scope in sorted(registered):
        manifest = manifests.get(app_label)
        if manifest is None or scope not in manifest.public_links:
            problems.append(
                Error(
                    f"O escopo {app_label}.{scope} foi registrado sem estar em runtime.public_links.",
                    hint="Declare o escopo no manifesto da app ou remova o registro.",
                    obj=app_label,
                    id="skeleton.E068",
                )
            )
    return problems
