"""Automatic notices of the platform to its administrators (#788).

A global periodic job (``notifications.platform_watch``, every 15 minutes) reads only counts and
states and calls :func:`skeleton.notifications.platform.notify_platform`; the ``dedupe_key`` of
each notice holds its window, so a situation is told once per window. Each check runs on its own:
one that fails is logged and the others go on. Without a live worker no job runs: "no worker"
stays with the health probe and ``check``. The payloads carry numbers, codes and identifiers only,
never a name, an email, a secret or an error message.

A new erasure request is told at once, in the request that files it (``request_erasure``).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext_lazy

WATCH_JOB = "notifications.platform_watch"
JOBS_DEAD = "platform.jobs_dead"
QUEUE_LAGGING = "platform.queue_lagging"
UPDATE_AVAILABLE = "platform.update_available"
OPERATION_FAILED = "platform.operation_failed"
OPERATION_NODES_OUT = "platform.operation_nodes_out"
ERASURE_REQUESTED = "platform.erasure_requested"
ORGANIZATION_SUSPENDED = "platform.organization_suspended"
BILLING_PAYMENT_REFUNDED = "platform.billing_payment_refunded"
BILLING_PAYMENT_DUPLICATED = "platform.billing_payment_duplicated"
UPDATE_DIGEST_ACCEPTED = "platform.update_digest_accepted"
FAILED_OPERATION_STATES = ("failed", "interrupted", "restored")
DEAD_BANDS = (1000, 100, 10, 1)

logger = logging.getLogger("skeleton.notifications")


def _url(name: str, capability: str = "", **kwargs: Any):
    def open_url(user: Any, row: Any) -> str | None:
        from django.urls import NoReverseMatch, reverse

        from skeleton.accounts.platform import has_platform_capability, is_platform_admin

        if not (is_platform_admin(user) or (capability and has_platform_capability(user, capability))):
            return None
        values = {key: row.payload.get(field) for key, field in kwargs.items()}
        if any(value in (None, "") for value in values.values()):
            return None
        try:
            return reverse(name, kwargs=values)
        except NoReverseMatch:
            return None

    return open_url


def register_platform_alerts() -> None:
    from skeleton.notifications.registry import NotificationField, NotificationType, register_notification_type

    platform = {"context": "platform", "audience": "platform"}
    number = "number"
    register_notification_type(
        NotificationType(
            JOBS_DEAD,
            gettext_lazy("Jobs que falharam"),
            payload_fields=("count",),
            fields=(NotificationField("count", gettext_lazy("Quantidade"), kind=number),),
            default_channels=("in_app", "email"),
            owner_app="sk_jobs",
            description=gettext_lazy("Quando há jobs que esgotaram as tentativas"),
            title=gettext_lazy("Há {count} jobs que falharam"),
            body=gettext_lazy("Abra Jobs para reenviar ou descartar."),
            open_url=_url("platform:jobs"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            QUEUE_LAGGING,
            gettext_lazy("Fila de jobs atrasada"),
            payload_fields=("minutes", "due"),
            fields=(
                NotificationField("minutes", gettext_lazy("Minutos de atraso"), kind=number),
                NotificationField("due", gettext_lazy("Jobs na fila"), kind=number),
            ),
            default_channels=("in_app", "email"),
            owner_app="sk_jobs",
            description=gettext_lazy("Quando o job mais antigo da fila espera além do limite"),
            title=gettext_lazy("A fila de jobs está {minutes} min atrasada"),
            body=gettext_lazy("{due} jobs aguardam execução."),
            open_url=_url("platform:jobs"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            UPDATE_AVAILABLE,
            gettext_lazy("Atualizações disponíveis"),
            payload_fields=("core", "apps"),
            fields=(
                NotificationField("core", gettext_lazy("Versão do núcleo")),
                NotificationField("apps", gettext_lazy("Aplicativos"), kind=number),
            ),
            default_channels=("in_app",),
            owner_app="sk_system",
            platform_capability="updates.operate",
            description=gettext_lazy("Quando há versão nova do núcleo ou de aplicativos"),
            title=gettext_lazy("Atualizações disponíveis"),
            body=gettext_lazy("Núcleo: {core}. Aplicativos com atualização: {apps}."),
            open_url=_url("platform:updates", "updates.operate"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            OPERATION_FAILED,
            gettext_lazy("Atualização que não terminou"),
            payload_fields=("operation",),
            default_channels=("in_app", "email"),
            owner_app="sk_system",
            platform_capability="updates.operate",
            description=gettext_lazy("Quando uma operação de atualização falha, é interrompida ou revertida"),
            title=gettext_lazy("Uma operação de atualização não terminou"),
            body=gettext_lazy("Abra a operação para ver o que aconteceu."),
            open_url=_url("platform:updates-operation", "updates.operate", operation_id="operation"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            OPERATION_NODES_OUT,
            gettext_lazy("Atualização concluída com nós fora do pool"),
            payload_fields=("operation", "nodes"),
            fields=(NotificationField("nodes", gettext_lazy("Nós")),),
            default_channels=("in_app", "email"),
            owner_app="sk_system",
            platform_capability="updates.operate",
            description=gettext_lazy(
                "Quando uma atualização de cluster termina, mas um nó não trocou de versão e ficou fora do pool"
            ),
            title=gettext_lazy("Atualização concluída; nós fora do pool: {nodes}"),
            body=gettext_lazy(
                "Esses nós ficaram parados, fora do balanceador, e tentam se atualizar sozinhos a cada minuto. "
                "Veja o motivo em Nós."
            ),
            open_url=_url("platform:updates-operation", "updates.operate", operation_id="operation"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            UPDATE_DIGEST_ACCEPTED,
            gettext_lazy("Digest divergente aceito"),
            payload_fields=("component", "version"),
            fields=(
                NotificationField("component", gettext_lazy("Componente")),
                NotificationField("version", gettext_lazy("Versão")),
            ),
            default_channels=("in_app", "email"),
            owner_app="sk_system",
            platform_capability="updates.operate",
            description=gettext_lazy(
                "Quando um administrador aceita um pacote cujo digest difere do índice assinado da fonte"
            ),
            title=gettext_lazy("Digest divergente aceito para {component} {version}"),
            body=gettext_lazy("Confira em Atualizações quem aceitou e os dois digests."),
            open_url=_url("platform:updates", "updates.operate"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            ERASURE_REQUESTED,
            gettext_lazy("Pedido de eliminação de dados"),
            payload_fields=("request",),
            default_channels=("in_app", "email"),
            owner_app="sk_accounts",
            description=gettext_lazy("Quando uma pessoa pede a eliminação dos próprios dados"),
            title=gettext_lazy("Novo pedido de eliminação de dados"),
            body=gettext_lazy("Um pedido aguarda decisão em Pedidos de eliminação."),
            open_url=_url("platform:privacy"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            ORGANIZATION_SUSPENDED,
            gettext_lazy("Organização suspensa"),
            payload_fields=("organization",),
            default_channels=("in_app", "email"),
            owner_app="sk_billing",
            platform_capability="billing.operate",
            description=gettext_lazy("Quando a falta de pagamento suspende uma organização"),
            title=gettext_lazy("Uma organização foi suspensa por falta de pagamento"),
            open_url=_url("platform:organization-billing", "billing.operate", sysid="organization"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            BILLING_PAYMENT_REFUNDED,
            gettext_lazy("Pagamento estornado ou contestado"),
            payload_fields=("organization", "invoice_number", "partial"),
            fields=(NotificationField("invoice_number", gettext_lazy("Fatura")),),
            default_channels=("in_app", "email"),
            owner_app="sk_billing",
            platform_capability="billing.operate",
            description=gettext_lazy("Quando um pagamento de fatura recebe estorno ou chargeback"),
            title=gettext_lazy("Pagamento estornado na fatura {invoice_number}"),
            body=gettext_lazy("Abra a cobrança da organização para conferir a fatura e o acesso."),
            open_url=_url("platform:organization-billing", "billing.operate", sysid="organization"),
            **platform,
        )
    )
    register_notification_type(
        NotificationType(
            BILLING_PAYMENT_DUPLICATED,
            gettext_lazy("Pagamento duplicado"),
            payload_fields=("organization", "invoice_number"),
            fields=(NotificationField("invoice_number", gettext_lazy("Fatura")),),
            default_channels=("in_app", "email"),
            owner_app="sk_billing",
            platform_capability="billing.operate",
            description=gettext_lazy("Quando mais de um pagamento confirmado chega para a mesma fatura"),
            title=gettext_lazy("Pagamento duplicado na fatura {invoice_number}"),
            body=gettext_lazy("Abra a cobrança da organização para conferir e estornar se necessário."),
            open_url=_url("platform:organization-billing", "billing.operate", sysid="organization"),
            **platform,
        )
    )


def register_platform_watch() -> None:
    from skeleton.jobs.periodic import register_periodic
    from skeleton.jobs.registry import JobType, register_job_type

    register_job_type(
        JobType(
            WATCH_JOB, platform_watch, {}, run_as="system", scope="global", max_attempts=1, owner_app="sk_notifications"
        )
    )
    register_periodic(WATCH_JOB, WATCH_JOB, every=timedelta(minutes=15), per_organization=False)


# --------------------------------------------------------------------------- checks


def dead_band(count: int) -> int:
    """The largest of 1, 10, 100 and 1000 not above ``count`` (0 below 1)."""
    return next((band for band in DEAD_BANDS if count >= band), 0)


def check_dead_jobs(now: Any) -> None:
    from skeleton.jobs.models import Job

    from .platform import notify_platform

    count = Job.objects.filter(state=Job.State.DEAD).count()
    band = dead_band(count)
    if band:
        notify_platform(JOBS_DEAD, payload={"count": count}, dedupe_key=f"jobs-dead:{now:%Y%m%d}:{band}")


def check_queue(now: Any) -> None:
    from skeleton.jobs.operations import queue_health
    from skeleton.jobs.worker import maintenance_paused

    from .platform import notify_platform

    if maintenance_paused():
        return  # A queue paused by maintenance is late on purpose (#448).
    limit = int(getattr(settings, "SKELETON_PLATFORM_ALERT_QUEUE_LAG_S", 900) or 900)
    health = queue_health(now=now)
    if health.oldest_due_lag_s > limit:
        notify_platform(
            QUEUE_LAGGING,
            payload={"minutes": int(health.oldest_due_lag_s // 60), "due": health.due},
            dedupe_key=f"queue-lag:{now:%Y%m%d%H}",
        )


def check_updates(now: Any) -> None:
    from skeleton.system.releases import update_notice

    from .platform import notify_platform

    notice = update_notice()
    if not notice:
        return
    core = str(notice.get("core") or "—")[:40]
    apps = int(notice.get("apps") or 0)
    notify_platform(UPDATE_AVAILABLE, payload={"core": core, "apps": apps}, dedupe_key=f"update:{core}:{apps}")


def check_operations(now: Any) -> None:
    from django.db.models import Q

    from skeleton.system.models import DeploymentOperation

    from .platform import notify_platform

    since = now - timedelta(hours=24)
    # A cancelled operation that keeps its error went back by itself after a failure (#999).
    reverted = Q(state="cancelled") & ~Q(error_code="")
    rows = DeploymentOperation.objects.filter(Q(state__in=FAILED_OPERATION_STATES) | reverted, updated_at__gte=since)
    for operation_id in rows.values_list("pk", flat=True):
        notify_platform(
            OPERATION_FAILED, payload={"operation": str(operation_id)}, dedupe_key=f"operation:{operation_id}"
        )
    # A cluster update that succeeded with followers out of the pool (#1001): node ids only.
    for operation_id, result in DeploymentOperation.objects.filter(
        state="succeeded", updated_at__gte=since
    ).values_list("pk", "result"):
        out = (result or {}).get("out_of_pool") if isinstance(result, dict) else None
        nodes = sorted(
            item["node"]
            for item in out or ()
            if isinstance(item, dict) and isinstance(item.get("node"), str) and 0 < len(item["node"]) <= 40
        )
        if nodes:
            notify_platform(
                OPERATION_NODES_OUT,
                payload={"operation": str(operation_id), "nodes": ", ".join(nodes)},
                dedupe_key=f"operation-nodes-out:{operation_id}",
            )


def check_suspended(now: Any) -> None:
    from skeleton.insights.models import OrganizationSnapshot

    from .platform import notify_platform

    rows = OrganizationSnapshot.objects.filter(is_active=True, billing__access_state="suspended")
    for organization_id in rows.values_list("subject_organization_id", flat=True):
        notify_platform(
            ORGANIZATION_SUSPENDED,
            payload={"organization": str(organization_id)},
            dedupe_key=f"org-suspended:{organization_id}:{now:%Y%m%d}",
        )


CHECKS = (
    ("jobs_dead", check_dead_jobs),
    ("queue_lag", check_queue),
    ("updates", check_updates),
    ("operations", check_operations),
    ("suspended", check_suspended),
)


def platform_watch(*, now: Any = None) -> list[str]:
    """Job handler (global system context): every check in its own savepoint; returns the failed ones."""
    from django.db import transaction

    if not getattr(settings, "SKELETON_PLATFORM_ALERTS_ENABLED", True):
        return []
    now = now or timezone.now()
    failed = []
    for name, check in CHECKS:
        try:
            with transaction.atomic():
                check(now)
        except Exception:  # noqa: BLE001 - one broken check never stops the others
            failed.append(name)
            logger.warning("platform_watch.failed", extra={"event": "platform_watch.failed", "reason_code": name})
    return failed


def erasure_requested(request_id: Any) -> None:
    """Called by ``request_erasure`` in its transaction (global context)."""
    from .platform import NotAPlatformType, notify_platform

    if not getattr(settings, "SKELETON_PLATFORM_ALERTS_ENABLED", True):
        return
    try:
        notify_platform(ERASURE_REQUESTED, payload={"request": str(request_id)}, dedupe_key=f"erasure:{request_id}")
    except NotAPlatformType:
        return  # Not registered (a test with an isolated registry).


def update_digest_accepted(*, component: str, version: str, digest: str) -> None:
    """Alert update operators that a divergent catalogue digest was accepted (#1139)."""
    _schedule_platform_alert(
        UPDATE_DIGEST_ACCEPTED,
        payload={"component": component, "version": version},
        dedupe_key=f"digest-accepted:{digest}",
        reason="deployment:digest_accepted",
    )


def _schedule_platform_alert(
    type_code: str, *, payload: dict[str, Any], dedupe_key: str, reason: str = "billing:platform_alert"
) -> None:
    """Emit a platform alert after commit from a tenant transaction (#885)."""
    from django.db import transaction

    if not getattr(settings, "SKELETON_PLATFORM_ALERTS_ENABLED", True):
        return

    def _emit() -> None:
        from skeleton.tenancy.context import current_context, system_context

        from .platform import NotAPlatformType, notify_platform

        def _send() -> None:
            try:
                notify_platform(type_code, payload=payload, dedupe_key=dedupe_key)
            except NotAPlatformType:
                return

        context = current_context()
        if context.organization_id is None and context.system:
            _send()
        else:
            with system_context(reason=reason):
                _send()

    transaction.on_commit(_emit)


def billing_payment_refunded(*, organization_id: Any, invoice_number: str, payment_id: Any, partial: bool) -> None:
    """Alert billing operators when a payment is refunded or charged back (#885)."""
    kind = "partial" if partial else "full"
    _schedule_platform_alert(
        BILLING_PAYMENT_REFUNDED,
        payload={"organization": str(organization_id), "invoice_number": invoice_number, "partial": partial},
        dedupe_key=f"billing-refund:{payment_id}:{kind}",
    )


def billing_payment_duplicated(*, organization_id: Any, invoice_number: str, payment_id: Any) -> None:
    """Alert billing operators when a second succeeded payment arrives for an already paid invoice (#885)."""
    _schedule_platform_alert(
        BILLING_PAYMENT_DUPLICATED,
        payload={"organization": str(organization_id), "invoice_number": invoice_number},
        dedupe_key=f"billing-duplicate:{payment_id}",
    )
