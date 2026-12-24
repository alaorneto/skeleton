"""Display filters of the core templates: dates and times as DD/MM/AAAA HH:mm (#468).

``{{ value|moment }}`` renders ``<time datetime="ISO">15/11/2026 14:30</time>`` in the active
time zone (the person's, the organization's or the instance's, activated by the locale
middleware); ``|moment:"date"`` and ``|moment:"time"`` show only one part. Never print a date
raw in a template: the guard in ``tests/unit/test_template_dates.py`` refuses it.
"""

from __future__ import annotations

from datetime import date, datetime, time

from django import template
from django.utils import formats, timezone
from django.utils.html import format_html
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _

from skeleton.flows.labels import LABELS as FLOW_LABELS
from skeleton.web.vocabulary import app_markers, app_states

register = template.Library()
EMPTY = "—"


@register.filter(is_safe=True)
def moment(value, kind="datetime"):
    """<time> with DD/MM/AAAA HH:mm in the active time zone; "—" for empty values."""
    if value is None or value == "":
        return EMPTY
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value  # Not a date: autoescaped by the template like any text.
    if not isinstance(value, (date, time)):
        return value
    iso = value.isoformat()  # The instant as stored; the text below is in the active time zone.
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        if kind == "date":
            text = formats.date_format(value, "DATE_FORMAT")
        elif kind == "time":
            text = formats.time_format(value, "TIME_FORMAT")
        else:
            text = formats.date_format(value, "DATETIME_FORMAT")
    elif isinstance(value, date):
        text = formats.date_format(value, "DATE_FORMAT")
    else:
        text = formats.time_format(value, "TIME_FORMAT")
    return format_html('<time datetime="{}">{}</time>', iso, text)


@register.filter
def elapsed(value):
    """How long since ``value``, short and in one unit (#1491): "35 min", "3 h", "2 dias".

    Always the time already gone by: write the "há" (or "espera há") around it in the template. A
    moment in the future or less than a minute ago is "menos de 1 min"; anything else gives "—".
    """
    if isinstance(value, datetime):
        seconds = int((timezone.now() - value).total_seconds()) if timezone.is_aware(value) else None
    elif isinstance(value, date):
        seconds = (timezone.localdate() - value).days * 86400
    else:
        seconds = None
    if seconds is None:
        return EMPTY
    if seconds < 60:
        return gettext("menos de 1 min")
    if seconds < 3600:
        return gettext("%(n)d min") % {"n": seconds // 60}
    if seconds < 86400:
        return gettext("%(n)d h") % {"n": seconds // 3600}
    days = seconds // 86400
    return ngettext("%(n)d dia", "%(n)d dias", days) % {"n": days}


# State code -> (label, tone) for every *Status/*State TextChoices of the core (#469). Tone rule:
# done/active/paid/delivered -> success; running/queued/waiting -> brand; needs action/late/trial ->
# warning; failed/dead/refused/suspended -> danger; cancelled/expired/draft/archived -> neutral.
# The same code with another meaning in a domain has a "<domain>:<code>" entry; pass the domain
# (or an explicit label) as the filter argument: {{ task.status|status_badge:"tasks" }}.
STATUS = {
    "pending": (_("Pendente"), "warning"),
    "awaiting_verification": (_("Aguardando confirmação do email"), "warning"),
    "approved": (_("Aprovado"), "success"),
    "rejected": (_("Recusado"), "danger"),
    "withdrawn": (_("Retirado"), "neutral"),
    "expired": (_("Expirado"), "neutral"),
    "verified": (_("Verificado"), "success"),
    "failed": (_("Falhou"), "danger"),
    "queued": (_("Na fila"), "brand"),
    "running": (_("Em andamento"), "brand"),
    # A document being rendered into a PDF (#1186).
    "rendering": (_("Gerando"), "brand"),
    "succeeded": (_("Concluído"), "success"),
    "completed": (_("Concluído"), "success"),
    "dead": (_("Esgotado"), "danger"),
    "cancelled": (_("Cancelado"), "neutral"),
    "canceled": (_("Cancelado"), "neutral"),
    "retrying": (_("Nova tentativa agendada"), "warning"),
    "sent": (_("Enviada"), "success"),
    "skipped": (_("Ignorada"), "neutral"),
    "available": (_("Disponível"), "success"),
    "quarantined": (_("Em quarentena"), "danger"),
    "purged": (_("Expurgado"), "neutral"),
    "unauthorized": (_("Sem acesso ao registro"), "danger"),
    "ready": (_("Pronto"), "success"),
    "previewed": (_("Prévia pronta"), "brand"),
    "applying": (_("Aplicando"), "brand"),
    # A saved key of the instance the nodes do not use yet, and a node that waits for its turn (#1528).
    "unapplied": (_("Ainda não aplicada"), "warning"),
    "nodes:waiting": (_("À espera"), "neutral"),
    "missing": (_("Falta"), "warning"),
    "nodes:missing": (_("Falta"), "warning"),
    "applied": (_("Aplicado"), "success"),
    "suspended": (_("Suspensa"), "danger"),
    "active": (_("Ativo"), "success"),
    # A member who sees nothing yet, and one who is no longer here (#1485).
    "no_access": (_("Sem acesso ainda"), "warning"),
    "left": (_("Já saiu"), "neutral"),
    # What a change of roles and groups gives, takes and keeps, before it is saved (#1485).
    "gain": (_("Passa a poder"), "success"),
    "lose": (_("Deixa de poder"), "warning"),
    "same": (_("Não muda"), "neutral"),
    "off": (_("Desligado"), "neutral"),
    "failing": (_("Falhando"), "danger"),
    "waiting": (_("Aguardando ramos"), "brand"),
    "open": (_("Aberta"), "brand"),
    "past_due": (_("Em atraso"), "warning"),
    "restricted": (_("Somente leitura"), "warning"),
    "trialing": (_("Em avaliação"), "warning"),
    "incomplete": (_("Aguardando pagamento"), "warning"),
    "ended": (_("Encerrado"), "neutral"),
    "paid": (_("Paga"), "success"),
    "void": (_("Anulada"), "neutral"),
    "uncollectible": (_("Incobrável"), "danger"),
    "refunded": (_("Estornado"), "neutral"),
    "created": (_("Criada"), "neutral"),
    "received": (_("Recebido"), "brand"),
    "processed": (_("Processado"), "success"),
    "ignored": (_("Ignorado"), "neutral"),
    "confirmed": (_("Confirmado"), "success"),
    "tentative": (_("Provisório"), "warning"),
    "draft": (_("Rascunho"), "neutral"),
    "archived": (_("Arquivado"), "neutral"),
    "inactive": (_("Inativo"), "neutral"),
    "read": (_("Lida"), "neutral"),
    "unread": (_("Não lida"), "warning"),
    "export": (_("Exportação"), "brand"),
    "import": (_("Importação"), "brand"),
    # Audit operations (AuditEvent.Operation).
    "create": (_("Criação"), "success"),
    "update": (_("Alteração"), "brand"),
    "soft_delete": (_("Exclusão"), "danger"),
    "restore": (_("Restauração"), "warning"),
    "hard_delete": (_("Exclusão física"), "danger"),
    # Jobs.
    "jobs:running": (_("Executando"), "brand"),
    # Notification types turned on or off by the platform or the organization (#784, #785).
    "enabled": (_("Ligado"), "success"),
    "notifications:enabled": (_("Ligado"), "success"),
    "notifications:disabled": (_("Desligado"), "neutral"),
    # Announcements of the platform (#789): masculine in Portuguese.
    "announcement:sent": (_("Enviado"), "success"),
    # Notification and webhook deliveries.
    "webhooks:active": (_("Ativo"), "success"),
    "webhooks:off": (_("Desligado"), "neutral"),
    "webhooks:failing": (_("Falhando"), "danger"),
    "deliveries:pending": (_("Na fila"), "brand"),
    "deliveries:succeeded": (_("Entregue"), "success"),
    "deliveries:dead": (_("Falhou"), "danger"),
    # Attachments and verified domains.
    "files:pending": (_("Aguardando verificação"), "warning"),
    "files:rejected": (_("Rejeitado"), "danger"),
    "domains:pending": (_("Aguardando verificação"), "warning"),
    # Join and erasure requests.
    "requests:pending": (_("Aguardando aprovação"), "warning"),
    "requests:cancelled": (_("Retirado"), "neutral"),
    # Flow instances, steps and tasks (feminine in Portuguese).
    "flows:active": (_("Ativa"), "brand"),
    "flows:completed": (_("Concluída"), "success"),
    "flows:cancelled": (_("Cancelada"), "neutral"),
    "flows:failed": (_("Com falha"), "danger"),
    "flows:open": (_("Aberta"), "brand"),
    # What stops a process, in the operations list (#1487).
    "unassigned": (_("Sem responsável"), "warning"),
    "overdue": (_("Atrasada"), "danger"),
    "due_soon": (_("Vence em 24 horas"), "warning"),
    "working": (_("Funcionando"), "success"),
    "step_ok": (_("Certo"), "success"),
    "step_missing": (_("Falta completar"), "warning"),
    "scheduled": (_("Agendada"), "neutral"),
    "flows:unassigned": (_("Sem responsável"), "warning"),
    "flows:overdue": (_("Atrasada"), "danger"),
    "flows:due_soon": (_("Vence em 24 horas"), "warning"),
    # How a flow, a draft or a step of one is set up (#1487).
    "flow_setup:working": (_("Funcionando"), "success"),
    "flow_setup:unassigned": (_("Etapa sem responsável"), "warning"),
    "flow_setup:published": (_("Publicado"), "neutral"),
    "flow_setup:ready": (_("Pronto para publicar"), "success"),
    "flow_setup:step_ok": (_("Certo"), "success"),
    "flow_setup:step_missing": (_("Falta completar"), "warning"),
    "absence:current": (_("Em vigor"), "brand"),
    "absence:scheduled": (_("Agendada"), "neutral"),
    "absence:ended": (_("Encerrada"), "neutral"),
    "assigned": (_("Atribuída"), "warning"),
    "tasks:assigned": (_("Aberta"), "warning"),
    "tasks:queued": (_("Na fila"), "neutral"),
    # What the lists say of an open task before anything else (#1484).
    "mine": (_("Com você"), "brand"),
    "due_today": (_("Vence hoje"), "warning"),
    "due_tomorrow": (_("Vence amanhã"), "warning"),
    "tasks:mine": (_("Com você"), "brand"),
    "tasks:due_today": (_("Vence hoje"), "warning"),
    "tasks:due_tomorrow": (_("Vence amanhã"), "warning"),
    "tasks:completed": (_("Concluída"), "success"),
    "tasks:cancelled": (_("Cancelada"), "neutral"),
    # Billing.
    "billing:active": (_("Em dia"), "success"),
    "subscription:active": (_("Ativa"), "success"),
    "subscription:canceled": (_("Cancelada"), "neutral"),
    "invoice:open": (_("Em aberto"), "warning"),
    "invoice:overdue": (_("Vencida"), "warning"),
    "contracted": (_("Contratado"), "success"),
    "addon:available": (_("Disponível"), "neutral"),
    "payment:succeeded": (_("Confirmado"), "success"),
    "payment:failed": (_("Recusado"), "danger"),
    "item:pending": (_("Aguardando pagamento"), "warning"),
    "checkout:open": (_("Aberta"), "brand"),
    # Lifecycle of records and settings shown across the core screens (#767).
    "deleted": (_("Excluído"), "neutral"),
    "reversed": (_("Estornado"), "neutral"),
    "revoked": (_("Revogado"), "neutral"),
    "disabled": (_("Desativado"), "neutral"),
    "published": (_("Publicada"), "success"),
    "unpublished": (_("Não publicada"), "neutral"),
    "off_air": (_("Publicada, fora do ar"), "warning"),
    "on_air": (_("No ar"), "success"),
    "unavailable": (_("Indisponível"), "warning"),
    "over_limit": (_("Acima do limite"), "warning"),
    "alive": (_("Com sinal"), "success"),
    # The services of a node (#939): web, worker and scheduler as the launchers report them.
    "stopped": (_("Parado"), "neutral"),
    "services:running": (_("No ar"), "success"),
    "services:stopped": (_("Parado"), "neutral"),
    "services:waiting": (_("Aguardando"), "warning"),
    "services:failed": (_("Com falha"), "danger"),
    "no_signal": (_("Sem sinal"), "warning"),
    "done": (_("Feito"), "success"),
    "preview": (_("Prévia"), "brand"),
    "discarded": (_("Descartado"), "neutral"),
    "superseded": (_("Substituído"), "neutral"),
    "stale": (_("Vencido"), "neutral"),
    "interrupted": (_("Interrompido"), "danger"),
    "update_available": (_("Atualização disponível"), "brand"),
    "update_blocked": (_("Atualização bloqueada"), "warning"),
    "up_to_date": (_("Atualizado"), "success"),
    "current": (_("Atual"), "neutral"),
    "incompatible": (_("Incompatível"), "warning"),
    "restored": (_("Revertida"), "warning"),
    "submission_failed": (_("Envio falhou"), "danger"),
    "installed": (_("Instalado"), "success"),
    "bundled": (_("Incluído no núcleo"), "success"),
    "project-local": (_("Local"), "success"),
    "schema_retained": (_("Dados preservados"), "warning"),
    "not_contracted": (_("Não contratada"), "warning"),
    "all": (_("Todas"), "success"),
    "selected": (_("Selecionadas"), "brand"),
    "none": (_("Nenhuma"), "neutral"),
    # Apps of an organization.
    "apps:active": (_("Ativo"), "success"),
    "apps:disabled": (_("Desligado"), "neutral"),
    "apps:not_contracted": (_("Não contratado"), "warning"),
    "apps:unavailable": (_("Retirado pela plataforma"), "warning"),
    # Availability of an installed app to the organizations.
    "availability:all": (_("Todas as organizações"), "success"),
    "availability:selected": (_("Organizações selecionadas"), "brand"),
    "availability:none": (_("Indisponível"), "neutral"),
    # Setup steps.
    "setup:done": (_("Feito"), "success"),
    "setup:skipped": (_("Depois"), "warning"),
    "setup:pending": (_("Pendente"), "neutral"),
    # Deployment operations and installed components.
    # A plan awaiting approval asks for an action (#821); closed previews never run.
    "update_step:done": (_("Feito"), "success"),
    "update_step:running": (_("Em andamento"), "brand"),
    "update_step:failed": (_("Falhou"), "danger"),
    "update_step:waiting": (_("Falta"), "neutral"),
    "updates:preview": (_("Aguardando aprovação"), "warning"),
    "updates:discarded": (_("Descartada"), "neutral"),
    "updates:superseded": (_("Substituída"), "neutral"),
    "updates:stale": (_("Vencida"), "neutral"),
    "updates:approved": (_("Aprovada"), "brand"),
    "updates:queued": (_("Na fila"), "brand"),
    "updates:running": (_("Em andamento"), "brand"),
    "updates:interrupted": (_("Interrompida"), "danger"),
    "updates:cancelled": (_("Cancelada"), "neutral"),
    # The update situation of a component on the overview of an area (#822).
    "updates:update_available": (_("Atualização disponível"), "brand"),
    "updates:update_blocked": (_("Atualização bloqueada"), "warning"),
    "updates:up_to_date": (_("Atualizado"), "success"),
    "updates:submission_failed": (_("Envio falhou"), "danger"),
    "updates:succeeded": (_("Concluída"), "success"),
    "updates:completed": (_("Concluída"), "success"),
    "updates:restored": (_("Revertida"), "warning"),
    "updates:failed": (_("Falhou"), "danger"),
    "components:installed": (_("Instalado"), "success"),
    "components:project-local": (_("Local"), "success"),
    "components:bundled": (_("Incluído no núcleo"), "success"),
    "components:schema_retained": (_("Dados preservados"), "warning"),
    "releases:available": (_("Disponível"), "brand"),
    "releases:current": (_("Já instalada"), "neutral"),
    "releases:incompatible": (_("Incompatível"), "warning"),
    "releases:installed": (_("Instalada"), "success"),
    "sources:available": (_("Respondendo"), "success"),
    # The agent's checks of a node (#1233) and the outcome of a repair (#1234).
    "ok": (_("Sem problemas"), "success"),
    "warning": (_("Atenção"), "warning"),
    "error": (_("Problema"), "danger"),
    "diagnostics:ok": (_("Sem problemas"), "success"),
    "diagnostics:warning": (_("Atenção"), "warning"),
    "diagnostics:error": (_("Problema"), "danger"),
    "repairs:done": (_("Concluído"), "success"),
    "repairs:failed": (_("Recusado"), "danger"),
    # Rules of the platform for new organizations.
    "policy:ignored": (_("Configuração indisponível: ignorada"), "warning"),
}
DOMAINS = {key.split(":", 1)[0] for key in STATUS if ":" in key}

# Marker code -> (label, tone): a fixed property that changes behaviour or access (#767). A marker
# is a pill without the dot; a state (status_badge) keeps the dot. The argument replaces the label
# when the text depends on data: {{ "managed"|marker:label }}.
MARKERS = {
    "approval": (_("Aprovação"), "brand"),
    "mandatory": (_("Obrigatório"), "brand"),
    "read_only": (_("Somente leitura"), "warning"),
    "secret": (_("Segredo"), "neutral"),
    "platform_admin": (_("Administrador da plataforma"), "brand"),
    "partial_admin": (_("Acesso parcial"), "warning"),
    "default": (_("Padrão"), "neutral"),
    # A package without a price in the instance currency: it cannot be contracted (#1035).
    "no_price": (_("Sem preço"), "warning"),
    "managed": (_("Gerenciado por outra app"), "neutral"),
    # A role or group an app's access profile manages (#1059); the label names the app.
    "offered_by_app": (_("Oferecido por um aplicativo"), "neutral"),
    "resend": (_("Reenvio"), "neutral"),
    "returning": (_("Já foi membro: aprovar reativa o vínculo"), "warning"),
    "cancel_at_period_end": (_("Cancela no fim do período"), "warning"),
    "hidden_from_login": (_("Fora da tela de login"), "neutral"),
    "via_group": (_("Via grupo"), "neutral"),
    "fixed": (_("Fixo"), "neutral"),
    "locked": (_("Travada"), "warning"),
    # A record frozen by its seal (#1186): an issued document.
    "sealed": (_("Selado"), "neutral"),
    # A package installed with a digest the index did not declare, accepted by an administrator (#1139).
    "digest_override": (_("Digest divergente aceito"), "warning"),
    # An agent patch that fixes a security problem (#1145): optional, but recommended.
    "recommended": (_("Recomendada"), "warning"),
    "primary": (_("Primário"), "brand"),
    "private": (_("Privado"), "neutral"),
    "primary_key": (_("Chave primária"), "brand"),
    "nullable": (_("Aceita vazio"), "neutral"),
    "sensitive": (_("Sensível"), "warning"),
    "personal": (_("Pessoal"), "warning"),
    # The kind of an installed app (#807); a library has no availability of its own: it is
    # active while an app that depends on it is (#792).
    "app": (_("Aplicativo"), "neutral"),
    "library": (_("Biblioteca"), "neutral"),
    # A notification type the organization cannot change: the platform's or locked by it (#785).
    "platform_defined": (_("Definido pela plataforma"), "neutral"),
}

# Code -> translated text of a value or category shown as plain text (#767): never a pill.
CODE_LABELS = {
    "flow": FLOW_LABELS,
    "table_origin": {
        "core": _("Núcleo"),
        "application": _("Aplicativo"),
        "framework": _("Django"),
        "third_party": _("Biblioteca de terceiros"),
        "unclassified": _("Não classificada"),
    },
    "table_scope": {"organization": _("Organização"), "global": _("Global"), "technical": _("Técnica")},
    "audit_mode": {
        "append_only": _("Somente acréscimo"),
        "operational": _("Operacional"),
        "trigger": _("Por gatilho"),
        "library": _("Da biblioteca"),
        "none": _("Sem auditoria"),
    },
    "app_origin": {
        "bundled": _("Incluído no núcleo"),
        "project-local": _("Do projeto"),
        "installed": _("Instalado por pacote"),
    },
    "setting_origin": {"env": _("Ambiente"), "instance": _("Configuração da instância"), "default": _("Padrão")},
    # Stages of a deployment operation, as the agent reports them (#823).
    "update_stage": {
        "preview": _("Aguardando aprovação"),
        "discarded": _("Descartada pelo operador"),
        "superseded": _("Substituída por um plano mais novo"),
        "stale": _("Vencida: a instalação mudou"),
        "awaiting_agent": _("Enviando ao agente"),
        "awaiting_submission": _("Enviando ao agente"),
        "approved": _("Aprovada, na fila do agente"),
        "cluster_preparing": _("Preparando os nós"),
        "cluster_drain": _("Parando os nós"),
        "maintenance_entering": _("Entrando em manutenção"),
        "drained": _("Tráfego parado"),
        "backup_ready": _("Backup feito"),
        "migration_started": _("Aplicando as migrations"),
        "migrated": _("Migrations aplicadas"),
        "runtime_checked": _("Ambiente conferido"),
        "rolling_started": _("Trocando nó a nó"),
        "cutover_started": _("Trocando a versão"),
        "release_switched": _("Versão trocada"),
        "workers_started": _("Serviços iniciados"),
        "health_verified": _("Saúde conferida"),
        "committed": _("Concluída"),
        "traffic_release_started": _("Liberando o tráfego"),
        "ready": _("Concluída e no ar"),
        "failed": _("Falhou"),
    },
}


@register.filter(is_safe=True)
def status_badge(code, label=None):
    """A translated, coloured badge for a state code or ``HitBadge`` (#1382); unknown codes render neutral.

    The argument is a domain of the map (``"flows"``, ``"invoice"``...), a domain an app registered
    (``"med_scheduling.appointment"``, #833) or a label that replaces the one of the map
    (``{{ job.state|status_badge:job.get_state_display }}``). Never raises.
    """
    from skeleton.system.search_providers import HitBadge
    from skeleton.web.vocabulary import TONES

    if isinstance(code, HitBadge):
        tone = code.tone if code.tone in TONES else "neutral"
        return format_html('<span class="badge badge-{} badge-dot">{}</span>', tone, code.text)
    if code is None or code == "":
        return EMPTY
    key = str(code)
    states = app_states(str(label)) if label is not None else None
    if states is not None:  # An app's domain stands alone: an unknown code is neutral, never the core's.
        text, tone = states.get(key) or (key, "neutral")
        return format_html('<span class="badge badge-{} badge-dot">{}</span>', tone, text)
    domain = str(label) if label is not None and str(label) in DOMAINS else None
    text, tone = STATUS.get(f"{domain}:{key}") or STATUS.get(key) or (key, "neutral")
    if label is not None and domain is None:
        text = label
    return format_html('<span class="badge badge-{} badge-dot">{}</span>', tone, text)


@register.filter(is_safe=True)
def marker(code, label=None):
    """A pill without the dot for a fixed property (#767); unknown codes render neutral.

    The argument is a domain an app registered (``"med_scheduling.appointment"``, #833) or a label
    that replaces the one of the map (``{{ "managed"|marker:label }}``).
    """
    if code is None or code == "":
        return ""
    markers = app_markers(str(label)) if label is not None else None
    if markers is not None:
        text, tone = markers.get(str(code)) or (str(code), "neutral")
        return format_html('<span class="badge badge-{}">{}</span>', tone, text)
    text, tone = MARKERS.get(str(code)) or (str(code), "neutral")
    return format_html('<span class="badge badge-{}">{}</span>', tone, text if label is None else label)


@register.filter
def initials(name):
    """Up to two letters of a person's name for ``components/avatar.html`` (#1259).

    The first letter or digit of the first and of the last word, upper case: "Ana Maria Souza" → "AS",
    "ana" → "A". Empty, ``None`` or a name without letters gives "", and the avatar shows the icon.
    """
    words = [word for word in str(name or "").split() if any(char.isalnum() for char in word)]
    if not words:
        return ""
    picked = [words[0], words[-1]] if len(words) > 1 else words[:1]
    return "".join(next(char for char in word if char.isalnum()) for word in picked).upper()


@register.filter
def with_offsets(parts):
    """The parts of ``components/distribution.html`` with ``offset``: the sum of the previous percents.

    A part without a number counts as zero; the result never passes 100, so the bar never overflows.
    """
    rows, offset = [], 0.0
    for part in parts or ():
        try:
            percent = max(0.0, min(float(part.get("percent") or 0), 100.0 - offset))
        except (TypeError, ValueError):
            percent = 0.0
        rows.append({**part, "percent": round(percent, 3), "offset": round(offset, 3)})
        offset += percent
    return rows


@register.filter
def split_tabs(tabs, limit=6):
    """``{"visible": [...], "more": [...]}`` for ``components/link-tabs.html`` (#1258).

    Up to ``limit`` tabs stay in the row; with more, the row keeps ``limit - 1`` and the rest go to
    "Mais". The current tab is always in the row: when it would be hidden, it takes the last place.
    """
    tabs = list(tabs or ())
    if len(tabs) <= limit:
        return {"visible": tabs, "more": []}
    visible, more = tabs[: limit - 1], tabs[limit - 1 :]
    current = next((tab for tab in more if tab.get("current")), None)
    if current is not None:
        more.remove(current)
        more.insert(0, visible.pop())
        visible.append(current)
    return {"visible": visible, "more": more}


@register.simple_tag(takes_context=True)
def undo_action(context, message):
    """``{% undo_action message as undo %}``: the undo of a message (#1260), shown once; or ``None``."""
    from skeleton.web.undo import pop_undo

    request = context.get("request")
    if request is None:
        return None
    undo = pop_undo(request, message)
    # On the page of the undo itself (the restore form), the page's own form already does it.
    return None if undo and undo["url"] == request.path else undo


@register.filter(name="concept_icon")
def concept_icon_filter(concept):
    """``with name="billing"|concept_icon``: the one icon of a concept (#768)."""
    from skeleton.web.icons import concept_icon

    return concept_icon(concept)


@register.filter
def code_label(code, domain):
    """``{{ row.origin|code_label:"table_origin" }}``: the translated text of a code, as plain text."""
    if code is None or code == "":
        return EMPTY
    return CODE_LABELS.get(str(domain), {}).get(str(code), str(code))


def _required(field) -> bool:
    """A form field counts as required when Django requires it or the page marks it (#474)."""
    attrs = getattr(getattr(field, "widget", None), "attrs", {}) or {}
    return bool(
        getattr(field, "required", False) or getattr(field, "marked_required", False) or "data-required" in attrs
    )


@register.filter
def is_required(bound_field) -> bool:
    """``{% if not field|is_required %}``: fields that are not required get "(opcional)" (#944)."""
    return _required(getattr(bound_field, "field", None))


@register.filter
def summary_item(error):
    """One item of ``error-summary.html`` (#967): ``{"anchor": ..., "text": ...}``.

    An item is the text alone (no link, as before), a pair ``(anchor, text)`` or a mapping with
    ``anchor`` and ``text``; an item with an anchor becomes a link to ``#anchor``.
    """
    if isinstance(error, dict):
        return {"anchor": error.get("anchor") or "", "text": error.get("text", "")}
    if isinstance(error, list | tuple) and len(error) == 2:
        return {"anchor": error[0] or "", "text": error[1]}
    return {"anchor": "", "text": error}


def _field_anchor(bound_field) -> str:
    """Where the link of a field error goes: its control, or the first option of a group (#946)."""
    return bound_field.id_for_label or (f"{bound_field.auto_id}_0" if bound_field.auto_id else "")


@register.filter
def form_error_items(forms):
    """The items of ``form-errors.html``: one form, or several on the same page (#967).

    ``forms`` is a form, or a list whose items are forms or pairs ``(title, form)``. Errors that
    are not of a field come first in each form, as text; each field error links to the field and reads
    "Título · Rótulo: mensagem" (without the title for a single form, as before).
    """
    if forms is None or forms == "":
        return []
    entries = [forms] if hasattr(forms, "errors") else list(forms)
    items = []
    for entry in entries:
        title, form = entry if isinstance(entry, list | tuple) else ("", entry)
        if form is None or not form.errors:
            continue
        # The fields of this form no longer repeat its general errors on the page (#1119).
        form.skeleton_errors_summarized = True
        for error in form.non_field_errors():
            items.append({"anchor": "", "text": format_html("{} · {}", title, error) if title else error})
        for bound in form:
            for error in bound.errors:
                if bound.is_hidden:
                    items.append({"anchor": "", "text": error})
                    continue
                label = format_html("{} · {}", title, bound.label) if title else bound.label
                items.append({"anchor": _field_anchor(bound), "text": format_html("{}: {}", label, error)})
    return items


@register.filter
def errors_summarized(form):
    """``{% if not form|errors_summarized %}``: the summary of the page already listed its errors (#1119).

    ``components/form-errors.html`` lists the errors that are not of a field (and those of hidden
    fields); the fields below show them only when no summary did.
    """
    return bool(getattr(form, "skeleton_errors_summarized", False))


@register.simple_tag(takes_context=True)
def page_form_errors(context):
    """``{% page_form_errors as items %}``: ``form_error_items`` of ``error_forms``, or else of ``form``."""
    return form_error_items(context.get("error_forms") or context.get("form"))


@register.filter
def field_control(bound_field):
    """``{{ field|field_control }}``: the control pointing only at what is below it (#965).

    With an error, the message takes the place of the help (``form-field-note.html``), so the
    control is described by the error alone, never by a help id that is not on the page; without
    one, by the help. An ``aria-describedby`` the widget declares is kept, as Django does.
    """
    field = getattr(bound_field, "field", None)
    if (
        field is None
        or not bound_field.auto_id
        or bound_field.is_hidden
        or bound_field.use_fieldset
        or field.widget.attrs.get("aria-describedby")
    ):
        return bound_field
    if bound_field.errors:
        describedby = f"{bound_field.auto_id}_error"
    elif bound_field.help_text:
        describedby = f"{bound_field.auto_id}_helptext"
    else:
        return bound_field
    html = bound_field.as_widget(attrs={"aria-describedby": describedby})
    if field.show_hidden_initial:
        html += bound_field.as_hidden(only_initial=True)
    return html


@register.filter
def field_prerequisite(bound_field):
    """Return the field's ``MissingPrerequisite`` notice if attached, else ``None`` (#1107)."""
    return getattr(getattr(bound_field, "field", None), "missing_prerequisite", None)


@register.filter
def form_layout(form):
    """``{% for group in form|form_layout %}``: the groups and grid widths of a plain form (#951)."""
    from skeleton.web.form_layout import form_layout as layout

    return layout(form)


@register.simple_tag
def value_groups(form, values=None):
    """``{% value_groups form values as groups %}``: the form read on its edit grid (#963)."""
    from skeleton.web.form_layout import value_layout

    return value_layout(form, values) if hasattr(form, "fields") else []


@register.filter
def person(user_id, people):
    """``{{ row.actor_sysid|person:people }}``: the member's name, or "Pessoa indisponível" (#475).

    ``people`` comes from ``skeleton.web.people.people_labels`` (one lookup per page) and only
    holds active members of the current organization. A named person carries no identifier: a
    ``title`` could be read instead of the name, and the details of the row already show it.
    """
    if not user_id:
        return _("Sistema")
    key = str(user_id)
    name = (people or {}).get(key)
    if name:
        return format_html("<span>{}</span>", name)
    return format_html(
        '<span class="text-body-subtle">{}</span> <code class="uuid" title="{}">{}</code>',
        _("Pessoa indisponível"),
        key,
        key[:8],
    )


@register.simple_tag
def support_code():
    """The request's correlation id for the "Código para o suporte" line of error pages (#1300).

    Read from the process context only (no database, no request object), so the standalone error
    templates can show it too; empty outside a request. The same id the X-Request-ID header and
    the http.request log line carry, never a personal datum.
    """
    from skeleton.common.http_logging import current_request_id

    return current_request_id() or ""


class _AccountPageNode(template.Node):
    """Render an account page with its first heading lifted above the card (#1300).

    The pages of "Minha conta" (ours and allauth's) open with ``<h1>`` and, optionally, a
    ``<p class="page-description">``. The tag renders the block, takes those two out of the
    rendered (already escaped) markup and draws them as the page header, with the rest in a card.
    Nothing is re-escaped or parsed beyond moving those substrings.
    """

    def __init__(self, nodelist, eyebrow):
        self.nodelist = nodelist
        self.eyebrow = eyebrow

    def render(self, context):
        import re

        from django.utils.html import escape

        body = self.nodelist.render(context)
        match = re.match(r"\s*<h1>(.*?)</h1>\s*(<p class=\"page-description\">.*?</p>)?", body, re.S)
        if not match:
            return f'<div class="card">{body}</div>'
        eyebrow = escape(self.eyebrow.resolve(context))
        header = (
            f'<div class="page-header"><div class="min-w-0"><p class="page-eyebrow">{eyebrow}</p>'
            f"<h1>{match.group(1)}</h1>{match.group(2) or ''}</div></div>"
        )
        rest = body[match.end() :].strip()
        return header + (f'<div class="card">{rest}</div>' if rest else "")


@register.tag
def account_page(parser, token):
    """``{% account_page eyebrow %}...{% endaccount_page %}``: see ``_AccountPageNode``."""
    bits = token.split_contents()
    if len(bits) != 2:
        raise template.TemplateSyntaxError("account_page takes the eyebrow text")
    nodelist = parser.parse(("endaccount_page",))
    parser.delete_first_token()
    return _AccountPageNode(nodelist, parser.compile_filter(bits[1]))


@register.inclusion_tag("skeleton/web/components/highlight.html")
def highlight(value: object, term: str, group: str = "") -> dict[str, object]:
    """Segmentos no texto original. Até uma SafeString recebida é tratada como texto."""
    from django.core.exceptions import ValidationError

    from skeleton.common.text_match import match_text
    from skeleton.common.text_query import parse_query

    text = str(value or "")
    segments = []
    end = 0
    try:
        config = "simple" if group in {"skeleton.people", "people", "organizations"} else "portuguese"
        result = match_text(parse_query(term, config=config), (text,), partial=True)
    except ValidationError:
        result = None
    if result:
        for _index, left, right in result.positions:
            if right <= end:
                continue
            if left > end:
                segments.append((text[end:left], False))
            segments.append((text[max(end, left) : right], True))
            end = right
    segments.append((text[end:], False))
    return {"segments": segments}
