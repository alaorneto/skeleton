"""Operations after approval on the update screens (#1243): history, follow-up, recovery, logs,
rescue codes, diagnostics and repairs.
"""

import re

from django.contrib import messages
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.instance.resolve import is_replicated
from skeleton.system.models import DeploymentOperation
from skeleton.system.releases import (
    CLOSED_PREVIEW_STATES,
    RESCUE_CODE_ID,
    RESCUE_COOKIE,
    RESCUE_PATH,
    add_rescue_code,
    approver_rescue_ticket,
    confirm_operation,
    discard_preview,
    installation_diagnostics,
    operation_logs,
    preview_is_stale,
    prune_listing,
    reconcile_operation,
    repair_history,
    request_recovery,
    rescue_codes,
    retry_submission,
    revoke_rescue_code,
    revoke_rescue_sessions,
    run_repair,
    submission_can_retry,
)
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.fragments import operation_status_response

from .guards import platform_page
from .updates_common import (
    ACTIVE_STATES,
    AREAS,
    PLATFORM,
    TARGET_SESSION_KEY,
    _area,
    _component_names,
    _context,
    _described,
    _error,
    _inventory,
    _panel,
    agent_client,
    area_of,
    describe_plan,
    error_text,
    running_app_names,
    running_core,
)
from .updates_forms import (
    ConfirmationForm,
    RecoveryForm,
)
from .updates_paths import toward_target, update_paths
from .updates_progress import (
    current_step,
    now_card,
    operation_facts,
    operation_steps,
    outcome,
    plan_title,
    running_message,
)
from .updates_sources import _actor_label, _emails
from .updates_text import (
    DIAGNOSTIC_CHECK_TEXT,
    ERROR_TEXT,
    LOG_STEP_TEXT,
    REPAIR_TEXT,
    _text,
    diagnostic_sentence,
)


def _describe_cluster_restart(request):
    return Confirmation(
        title=gettext("Reiniciar os nós em rolagem"),
        message=gettext(
            "Os nós reiniciam um de cada vez com o mesmo release. A instância continua no ar, mas cada nó deixa "
            "de atender por alguns segundos e as requisições dele em andamento se perdem."
        ),
        submit_label=gettext("Reiniciar os nós"),
        cancel_url=reverse("platform:updates"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_cluster_restart)
@require_http_methods(["POST"])
@recent_authentication_required
def cluster_restart(request):
    """Restart the nodes one at a time with the same release (#682), through this node's agent."""
    try:
        # With one configuration for every node (#1528), a saved change waits for its own page to apply it.
        agent_client().cluster_restart(**({"revision": None} if is_replicated() else {}))
        messages.success(request, gettext("Reinício em rolagem iniciado: os nós reiniciam um de cada vez."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    return redirect("platform:updates")


@platform_page(capability="updates.operate", writes=True)
@require_safe
def operations(request):
    """The history of one area (#822): open and executed operations, or the closed previews (#821)."""
    area = _area(request.GET.get("area"))
    closed = request.GET.get("estado") == "encerradas"
    rows = DeploymentOperation.objects.order_by("-created_at")
    rows = rows.filter(operation="core_update") if area == PLATFORM else rows.exclude(operation="core_update")
    rows = rows.filter(state__in=CLOSED_PREVIEW_STATES) if closed else rows.exclude(state__in=CLOSED_PREVIEW_STATES)
    base = reverse("platform:updates-operations")
    filters = [
        {"label": gettext("Em aberto e executadas"), "url": f"{base}?area={area}", "current": not closed},
        {
            "label": gettext("Encerradas sem rodar"),
            "url": f"{base}?area={area}&estado=encerradas",
            "current": closed,
        },
    ]
    operations = _described(rows[:50])
    names = _emails(operation.created_by for operation in operations)
    for operation in operations:
        operation.prepared_by = names.get(operation.created_by)  # A removed account stays out.
    return render(
        request,
        "skeleton/web/platform/updates/operations.html",
        _context(area, "history", operations=operations, filters=filters, closed=closed),
    )


def approve_operation(request, response, operation_id, *, revision, force_window=False, retry=False):
    """Approve a recorded plan (or deliver its approval again); ``True`` when the agent may start.

    Shared by the page of a kept plan and the preview page (#1492): ``confirm_operation`` locks the
    row, compares the revision and reads the agent's generation again. On success, this browser gets
    the rescue console's session in ``response``; a refusal says what changed, in a message.
    """
    try:
        if retry:
            retry_submission(user=request.user, operation_id=operation_id, revision=revision)
        else:
            confirm_operation(
                user=request.user, operation_id=operation_id, revision=revision, force_window=force_window
            )
    except ConcurrentUpdate:
        # Inside the shell, never a bare 409 (#821): the page says what changed.
        messages.error(
            request,
            gettext(
                "O plano mudou ou a instalação mudou desde a prévia. Confira o estado abaixo e, "
                "se ele venceu, prepare a atualização de novo."
            ),
        )
        return False
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return False
    _give_rescue_session(request, response, operation_id)
    return True


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
def operation(request, operation_id):
    # No row lock while the agent answers (#250): confirm and retry lock on their own.
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    if request.method == "POST":
        form = ConfirmationForm(request.POST)
        if not form.is_valid() or form.cleaned_data["plan_digest"] != row.plan_digest:
            messages.error(request, gettext("A confirmação não corresponde a este plano. Confira o plano de novo."))
            return redirect("platform:updates-operation", operation_id=row.pk)
        response = redirect("platform:updates-operation", operation_id=row.pk)
        approve_operation(
            request,
            response,
            row.pk,
            revision=form.cleaned_data["revision"],
            force_window=request.POST.get("force_window") == "on",
            retry=request.POST.get("intent") == "retry",
        )
        return response
    status_url, stale, summary, names = None, False, None, running_app_names()
    if row.state == "preview":
        # Only reads (#821): a plan of an older generation is shown as expired, never approvable.
        inventory = _inventory()
        generation = inventory.get("generation")
        stale = preview_is_stale(row, generation if type(generation) is int else None)
        from .updates import plan_summary  # The planning screens import this module.

        summary = plan_summary(row.plan or {}, inventory or None)
        names = {**names, **_component_names(inventory)}
    elif row.state not in CLOSED_PREVIEW_STATES:
        try:
            row, status_url = _follow(row)
        except (ConcurrentUpdate, ValueError, RuntimeError, OSError) as exc:
            _error(request, exc)
    next_steps = None
    if row.state == "succeeded":
        try:
            cards, reached = toward_target(
                update_paths(agent_client().update_status()), request.session.get(TARGET_SESSION_KEY)
            )
            if reached:
                request.session.pop(TARGET_SESSION_KEY, None)
            next_steps = [card for card in cards if card["steps"] or (card["target"] and card["blocked"])]
        except (ValueError, RuntimeError, OSError, TypeError):
            next_steps = None  # Only hides the section; the operation page never breaks for it.
    closed = row.state in CLOSED_PREVIEW_STATES
    where = "closed" if closed else "stale" if stale else outcome(row)
    steps = [] if closed or where in ("preview", "stale") else operation_steps(row)
    title = plan_title(row.plan, "approve" if where == "preview" else where, names)
    row.target = describe_plan(row.plan, names)
    return render(
        request,
        "skeleton/web/platform/updates/operation.html",
        _context(
            area_of(row.operation),
            flow=None if closed else FLOW_OF.get(where, "review"),
            updates_crumb=True,
            plan_title=title,
            outcome=where,
            now=None if closed else now_card(row, running_core().get("version"), steps),
            steps=steps,
            facts=operation_facts(row),
            prepared_by=_emails([row.created_by]).get(row.created_by),  # A removed account stays out.
            step=current_step(row, steps) or "start",
            next_steps=next_steps,
            operation=row,
            closed=closed,
            stale=stale,
            summary=summary,
            error_text=ERROR_TEXT.get(row.error_code) if row.error_code else None,
            confirmation_form=ConfirmationForm(
                initial={"revision": row.revision, "plan_digest": row.plan_digest},
                rolling=(row.plan or {}).get("rollout_mode") == "rolling",
            ),
            status_url=status_url,
            # Where this goes on if the update leaves the site in maintenance (#1230).
            rescue_path=RESCUE_PATH if row.state in ("preview", *ACTIVE_STATES, "failed") and not stale else None,
            can_retry=submission_can_retry(row),
            recovery_form=RecoveryForm(initial={"revision": row.revision})
            if row.state in ("failed", "interrupted")
            else None,
        ),
    )


# The step of the flow each outcome is in (#1492): "preview" and "stale" are still the first one.
FLOW_OF = {"running": "follow", "done": "result", "failed": "result", "undone": "result"}


def _follow(row):
    """The row with what the agent says now, and the address of the independent follow-up, if any."""
    status = agent_client().operation(str(row.pk))  # No row lock while waiting for the agent.
    row = DeploymentOperation.objects.select_for_update().get(pk=row.pk)
    reconcile_operation(row, status)
    return row, status.get("status_url")


@platform_page(capability="updates.operate", writes=True)
@require_safe
def operation_state(request, operation_id, step):
    """Where an operation is (#1492), for the box of its page; a new step or the end redraws the page.

    ``step`` is the one the page shows. The agent out of reach is not the end of the operation: the
    box keeps what the last answer said.
    """
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    page = reverse("platform:updates-operation", kwargs={"operation_id": row.pk})
    if row.state not in CLOSED_PREVIEW_STATES and row.state != "preview":
        try:
            row, _status_url = _follow(row)
        except (ConcurrentUpdate, ValueError, RuntimeError, OSError):
            pass
    steps = operation_steps(row)
    if outcome(row) != "running" or row.state == "submission_failed" or (current_step(row, steps) or "start") != step:
        return operation_status_response("done", "", page)
    return operation_status_response("running", running_message(row, steps))


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def discard(request, operation_id):
    """Discard a plan awaiting approval (#821); it can be prepared again at any time."""
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        return HttpResponse(gettext("Revisão inválida."), status=400)
    try:
        discard_preview(user=request.user, operation_id=row.pk, revision=revision)
    except ConcurrentUpdate:
        messages.error(request, gettext("Este plano já foi aprovado, descartado ou substituído."))
        return redirect("platform:updates-operation", operation_id=row.pk)
    messages.success(request, gettext("Plano descartado. Você pode preparar a atualização de novo quando quiser."))
    return redirect(AREAS[area_of(row.operation)]["url_name"])


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def recover(request, operation_id):
    """Recover a failed operation through the running agent (#1005): the same guard as the approval."""
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    form = RecoveryForm(request.POST)
    if not form.is_valid():
        return HttpResponse(gettext("Pedido de recuperação inválido."), status=400)
    try:
        request_recovery(
            user=request.user,
            operation_id=row.pk,
            revision=form.cleaned_data["revision"],
            action=form.cleaned_data["action"],
            acknowledge_new_writes=form.cleaned_data["acknowledge_new_writes"],
        )
    except ConcurrentUpdate:
        messages.error(request, gettext("A operação mudou desde que a página foi aberta. Confira o estado abaixo."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    else:
        messages.success(request, gettext("A recuperação começou no agente; esta página mostra o andamento."))
    return redirect("platform:updates-operation", operation_id=row.pk)


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def status_link(request, operation_id):
    """Open the independent follow-up channel of a plan (#823): the ticket is asked for on the click.

    The ticket is short-lived and private to this operation; it is never stored, and asking for it
    only when the operator opens it keeps it from expiring on a page left open.
    """
    row = get_object_or_404(DeploymentOperation.objects, pk=operation_id)
    try:
        url = agent_client().status_ticket(str(row.pk)).get("status_url")
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-operation", operation_id=row.pk)
    if not isinstance(url, str) or not re.fullmatch(r"https?://[^\s\"'<>]{1,2000}", url):
        messages.error(request, gettext("O agente não devolveu um endereço de acompanhamento válido."))
        return redirect("platform:updates-operation", operation_id=row.pk)
    return HttpResponseRedirect(url)


RESCUE_EVENTS = {
    "code_added": gettext_lazy("Código gerado"),
    "code_revoked": gettext_lazy("Código revogado"),
    "code_used": gettext_lazy("Entrada com código"),
    "code_refused": gettext_lazy("Código recusado na entrada"),
    "ticket_issued": gettext_lazy("Sessão dada a quem aprovou"),
    "sessions_revoked": gettext_lazy("Sessões encerradas"),
    "action_started": gettext_lazy("Ação iniciada"),
    "action_refused": gettext_lazy("Ação recusada"),
    "action_finished": gettext_lazy("Ação concluída"),
    "action_failed": gettext_lazy("Ação falhou"),
    "logout": gettext_lazy("Saída do console"),
}


RESCUE_ACTIONS = {
    "abort": gettext_lazy("voltar à versão anterior"),
    "restore": gettext_lazy("restaurar o backup"),
    "complete": gettext_lazy("concluir a atualização"),
    "recheck": gettext_lazy("conferir de novo o release ativo"),
    "repoint": gettext_lazy("repor o release ativo"),
    "agent_restart": gettext_lazy("reiniciar o agente"),
    "agent_rollback": gettext_lazy("voltar o agente à versão anterior"),
    "agent_update": gettext_lazy("atualizar o agente"),
}


RESCUE_RESULT = re.compile(r"[a-z0-9_]{1,80}")


def _give_rescue_session(request, response, operation_id):
    """Who has just approved gets the console's session in this browser (#1230); never required."""
    try:
        ticket = approver_rescue_ticket(user=request.user, operation_id=operation_id)
    except (ValueError, RuntimeError, OSError):
        return
    if ticket is None:
        return
    response.set_cookie(
        RESCUE_COOKIE,
        ticket["value"],
        max_age=ticket["max_age"],
        path=RESCUE_PATH,
        secure=request.is_secure(),
        httponly=True,
        samesite="Strict",
    )


def _rescue_code_rows(listing):
    rows = []
    for row in (listing.get("codes") or ())[:16]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not RESCUE_CODE_ID.fullmatch(row["id"]):
            continue
        rows.append(
            {
                "id": row["id"],
                "created_at": _text(row.get("created_at"), 64),
                "expires_at": _text(row.get("expires_at"), 64),
            }
        )
    return rows


def _rescue_event_rows(listing):
    entries = [entry for entry in (listing.get("events") or ())[:20] if isinstance(entry, dict)]
    names = _emails([entry.get("actor_id") for entry in entries])
    rows = []
    for entry in entries:
        if entry.get("event") not in RESCUE_EVENTS:
            continue
        details = []
        if entry.get("action") in RESCUE_ACTIONS:
            details.append(str(RESCUE_ACTIONS[entry["action"]]))
        code_id = entry.get("code_id")
        if isinstance(code_id, str) and RESCUE_CODE_ID.fullmatch(code_id):
            details.append(gettext("código %(code)s") % {"code": code_id})
        result = entry.get("result")
        if isinstance(result, str) and RESCUE_RESULT.fullmatch(result):
            details.append(str(ERROR_TEXT.get(result) or result))
        rows.append(
            {
                "at": _text(entry.get("at"), 64),
                "label": RESCUE_EVENTS[entry["event"]],
                "detail": " · ".join(details) or "—",
                "actor": _actor_label(names, entry.get("actor_id")) or "—",
            }
        )
    return rows


@platform_page(capability="updates.operate", writes=True)
@require_safe
def rescue(request):
    """Resgate: what the console is and where it opens; the agent's list loads after (#1165)."""
    return render(
        request,
        "skeleton/web/platform/updates/rescue.html",
        _context(PLATFORM, "rescue", rescue_url=request.build_absolute_uri(RESCUE_PATH)),
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
@recent_authentication_required
def logs(request, run_id):
    """The command logs of an operation, a plan or an agent build (#1232); the agent's text loads after.

    The page says whose log it is (#1492): the operation, found by its identifier or its plan's.

    Reading needs a recent authentication: the text is redacted by the agent, yet it is what the
    commands printed on the server.
    """
    return render(
        request,
        "skeleton/web/platform/updates/logs.html",
        _log_context(run_id),
    )


def _log_context(run_id):
    row = DeploymentOperation.objects.filter(Q(pk=run_id) | Q(plan__id=str(run_id))).order_by("-created_at").first()
    if row is None:  # An agent build, or a preview that was never recorded.
        return _context(PLATFORM, run_id=str(run_id), log_title=gettext("Log dos comandos"), updates_crumb=True)
    names, kind = running_app_names(), outcome(row)
    kind = "closed" if row.state in CLOSED_PREVIEW_STATES else "approve" if kind == "preview" else kind
    return _context(
        area_of(row.operation),
        run_id=str(run_id),
        log_title=plan_title(row.plan, "log", names),
        trail=[
            {
                "label": plan_title(row.plan, kind, names),
                "url": reverse("platform:updates-operation", kwargs={"operation_id": row.pk}),
            }
        ],
    )


@platform_page(capability="updates.operate", writes=True)
@require_safe
def logs_panel(request, run_id, step=None):
    """The steps of a run and the redacted tail of one (#1232): a region of the log and operation pages.

    Without a recent authentication it shows only the way to confirm it; an agent from before
    #1232 answers ``not_found`` and the region says to update the agent.
    """
    from skeleton.accounts.reauthentication import has_recent_authentication

    if step is not None and not re.fullmatch(r"\d{2}", step):
        raise Http404
    page = reverse("platform:updates-logs", kwargs={"run_id": run_id})
    logs, agent_error, missing = None, None, False
    reauthenticate = not has_recent_authentication(request)
    if not reauthenticate:
        try:
            logs = operation_logs(user=request.user, run_id=run_id, step=step)
        except (ValueError, RuntimeError, OSError) as exc:
            if getattr(exc, "code", None) == "not_found":
                missing = True  # No log for this run, or an agent from before #1232.
            else:
                agent_error = error_text(exc)[0]
    return _panel(
        request,
        "skeleton/web/platform/updates/logs-panel.html",
        _context(
            PLATFORM,
            "history",
            run_id=str(run_id),
            logs=logs,
            log_steps=_log_steps(logs),
            agent_error=agent_error,
            missing=missing,
            reauthenticate=reauthenticate,
            page=page,
        ),
        title=gettext("Log"),
        back="platform:updates-operations",
    )


def _log_steps(logs):
    """The steps of a run in plain words, the one on the page marked."""
    shown = ((logs or {}).get("step") or {}).get("name")
    return [
        {
            "number": row["name"][:2],
            "label": LOG_STEP_TEXT.get(row["name"][3:], row["name"][3:]),
            "name": row["name"],
            "current": row["name"] == shown,
        }
        for row in (logs or {}).get("steps", ())
    ]


@platform_page(capability="updates.operate", writes=True)
@require_safe
def rescue_panel(request):
    """The valid codes, never their values, and what happened in the console: the agent's part of the tab."""
    listing, agent_error, unsupported = {}, None, False
    try:
        listing = rescue_codes(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        if getattr(exc, "code", None) == "not_found":
            unsupported = True  # An agent from before the console: the tab says how to get it.
        else:
            agent_error = error_text(exc)[0]
    listing = listing if isinstance(listing, dict) else {}
    limit = listing.get("limit") if type(listing.get("limit")) is int else 5
    codes = _rescue_code_rows(listing)
    return _panel(
        request,
        "skeleton/web/platform/updates/rescue-panel.html",
        _context(
            PLATFORM,
            "rescue",
            agent_error=agent_error,
            unsupported=unsupported,
            loaded=bool(listing),
            codes=codes,
            limit=limit,
            days=listing.get("days") if type(listing.get("days")) is int else 7,
            can_generate=bool(listing) and len(codes) < limit,
            events=_rescue_event_rows(listing),
        ),
        title=gettext("Códigos de resgate"),
        back="platform:updates-rescue",
    )


@platform_page(capability="updates.operate", writes=True)
@require_http_methods(["POST"])
@recent_authentication_required
def rescue_code(request):
    """Generate a rescue code and show it this once: the agent keeps only its hash, the web nothing."""
    try:
        made = add_rescue_code(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-rescue")
    response = render(
        request,
        "skeleton/web/platform/updates/rescue-code.html",
        _context(
            PLATFORM,
            "rescue",
            page="rescue-code",
            code=_text(made["code"], 64),
            expires_at=_text(made.get("expires_at"), 64),
            rescue_url=request.build_absolute_uri(RESCUE_PATH),
        ),
    )
    response["Cache-Control"] = "no-store"  # The code is on this page and nowhere else.
    return response


def _describe_revoke_rescue_code(request):
    code_id = request.GET.get("id", "")
    if not RESCUE_CODE_ID.fullmatch(code_id):
        raise Http404
    return Confirmation(
        title=gettext("Revogar código de resgate"),
        subject=code_id,
        message=gettext(
            "Este código deixa de abrir o console de resgate. Uma sessão já aberta com ele continua até expirar; "
            "para encerrá-la agora, use Encerrar sessões."
        ),
        submit_label=gettext("Revogar código"),
        cancel_url=reverse("platform:updates-rescue"),
        eyebrow=gettext("Atualizações da plataforma"),
        hidden={"id": code_id},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_revoke_rescue_code)
@require_http_methods(["POST"])
@recent_authentication_required
def rescue_revoke(request):
    code_id = request.POST.get("id", "")
    if not RESCUE_CODE_ID.fullmatch(code_id):
        return HttpResponse(gettext("Identificador de código inválido."), status=400)
    try:
        revoke_rescue_code(user=request.user, code_id=code_id)
        messages.success(request, gettext("Código de resgate revogado."))
    except (ValueError, RuntimeError, OSError) as exc:
        if getattr(exc, "code", None) == "not_found":
            messages.info(request, gettext("Este código já tinha sido usado, revogado ou vencido."))
        else:
            _error(request, exc)
    return redirect("platform:updates-rescue")


def _describe_end_rescue_sessions(request):
    return Confirmation(
        title=gettext("Encerrar sessões do console de resgate"),
        message=gettext(
            "Toda sessão aberta no console de resgate termina agora, inclusive a de quem aprovou uma atualização "
            "em andamento. Os códigos ainda não usados continuam valendo."
        ),
        submit_label=gettext("Encerrar sessões"),
        cancel_url=reverse("platform:updates-rescue"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_end_rescue_sessions)
@require_http_methods(["POST"])
@recent_authentication_required
def rescue_sessions(request):
    try:
        revoke_rescue_sessions(user=request.user)
        messages.success(request, gettext("Sessões do console de resgate encerradas."))
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
    response = redirect("platform:updates-rescue")
    response.delete_cookie(RESCUE_COOKIE, path=RESCUE_PATH)
    return response


# The URL slug of each repair; the agent's kinds stay out of the address.
REPAIR_SLUGS = {
    "prune": "prune",
    "cancel-preparation": "cancel_preparation",
    "restart-services": "restart_services",
    "release": "repair_release",
}


def _remedy(remedy):
    """What the screen offers for a remedy of the agent: a link, a repair or only the sentence."""
    links = {
        "rescue_console": ("platform:updates-rescue", gettext("Abrir Resgate")),
        "prune": ("platform:updates-prune", gettext("Ver o que pode ser apagado")),
        "agent_update": ("platform:updates", gettext("Ver o agente")),
        "sources": ("platform:updates-sources", gettext("Ver as fontes")),
        "nodes": ("platform:nodes", gettext("Ver os nós")),
        "retry": ("platform:updates-diagnostics", gettext("Verificar de novo")),
    }
    repairs = {
        "repair_release": "release",
        "cancel_preparation": "cancel-preparation",
        "restart_services": "restart-services",
    }
    if remedy in links:
        url_name, label = links[remedy]
        return {"url": reverse(url_name), "label": label, "repair": False}
    if remedy in repairs:
        slug = repairs[remedy]
        return {
            "url": reverse("platform:updates-repair", kwargs={"kind": slug}),
            "label": str(REPAIR_TEXT[REPAIR_SLUGS[slug]]),
            "repair": True,
        }
    return None


@platform_page(capability="updates.operate", writes=True)
@require_safe
def diagnostics(request):
    """Diagnóstico (#1233): what the agent checks of this node; the checks load after (#1165)."""
    return render(request, "skeleton/web/platform/updates/diagnostics.html", _context(PLATFORM, "diagnostics"))


@platform_page(capability="updates.operate", writes=True)
@require_safe
def diagnostics_panel(request):
    """The checks, the problems first, each with its sentence and the action that fixes it; and the repairs."""
    report, history, agent_error, unsupported = None, [], None, False
    try:
        report = installation_diagnostics(user=request.user)
        history = repair_history(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        if getattr(exc, "code", None) == "not_found":
            unsupported = True  # An agent from before #1233.
        else:
            agent_error = error_text(exc)[0]
    rows = [
        {
            "label": DIAGNOSTIC_CHECK_TEXT.get(row["check"], row["check"]),
            "severity": row["severity"],
            "text": diagnostic_sentence(row["code"], row["data"]),
            "remedy": _remedy(row["remedy"]) if row["severity"] != "ok" else None,
        }
        for row in (report or {}).get("checks", ())
    ]
    names = _emails(entry["actor_id"] for entry in history)
    repairs = [
        {
            "at": entry["at"],
            "label": REPAIR_TEXT[entry["kind"]],
            "result": gettext("Concluído") if entry["result"] == "done" else error_text(_Coded(entry["result"]))[0],
            "done": entry["result"] == "done",
            "actor": _actor_label(names, entry["actor_id"]) or "—",
        }
        for entry in history
    ]
    return _panel(
        request,
        "skeleton/web/platform/updates/diagnostics-panel.html",
        _context(
            PLATFORM,
            "diagnostics",
            checks=rows,
            problems=sum(1 for row in rows if row["severity"] != "ok"),
            checked_at=(report or {}).get("checked_at"),
            repairs=repairs,
            agent_error=agent_error,
            unsupported=unsupported,
        ),
        title=gettext("Diagnóstico"),
        back="platform:updates-diagnostics",
    )


class _Coded(Exception):
    """A result code of the repairs' history, read by ``error_text`` like an agent failure."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@platform_page(capability="updates.operate", writes=True)
@require_safe
def prune(request):
    """What a prune removes (#1234): the agent's list loads after; removing asks for confirmation."""
    return render(request, "skeleton/web/platform/updates/prune.html", _context(PLATFORM, "diagnostics", page="prune"))


@platform_page(capability="updates.operate", writes=True)
@require_safe
def prune_panel(request):
    listing, agent_error = None, None
    try:
        listing = prune_listing(user=request.user)
    except (ValueError, RuntimeError, OSError) as exc:
        agent_error = error_text(exc)[0]
    return _panel(
        request,
        "skeleton/web/platform/updates/prune-panel.html",
        _context(PLATFORM, "diagnostics", listing=listing, agent_error=agent_error),
        title=gettext("O que pode ser apagado"),
        back="platform:updates-prune",
    )


def _describe_repair(request, kind):
    kind = REPAIR_SLUGS.get(kind)
    if kind is None:
        raise Http404
    messages_by_kind = {
        "prune": gettext(
            "O agente apaga as versões que não estão em uso nem são a anterior, as prévias com mais de 7 dias e os "
            "backups fora do prazo de retenção. A versão em uso, a anterior e o backup da última atualização ficam."
        ),
        "cancel_preparation": gettext(
            "A prévia em preparação para, e o comando que ela roda é encerrado. Nada foi aplicado: depois disso, "
            "prepare a prévia de novo."
        ),
        "restart_services": gettext(
            "Web, worker e agendador deste nó reiniciam na versão em uso. As requisições em andamento podem falhar "
            "durante alguns segundos."
        ),
        "repair_release": gettext(
            "O agente monta de novo a versão em uso a partir dos mesmos pacotes conferidos e da mesma versão de "
            "origem. Só troca se o resultado for idêntico, arquivo por arquivo, ao que ele registrou; a versão "
            "alterada fica guardada até a próxima limpeza. Os serviços reiniciam no fim."
        ),
    }
    return Confirmation(
        title=str(REPAIR_TEXT[kind]),
        subject=gettext("Agente de deployment"),
        message=messages_by_kind[kind],
        submit_label=str(REPAIR_TEXT[kind]),
        cancel_url=reverse("platform:updates-diagnostics"),
        eyebrow=gettext("Atualizações da plataforma"),
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "updates"},
    )


@platform_page(capability="updates.operate", writes=True)
@confirmation_step(_describe_repair)
@require_http_methods(["POST"])
@recent_authentication_required
def repair(request, kind):
    """Run one repair of #1234; the agent records it with who asked, and the long ones run in its thread."""
    agent_kind = REPAIR_SLUGS.get(kind)
    if agent_kind is None:
        raise Http404
    try:
        run_repair(user=request.user, kind=agent_kind)
    except (ValueError, RuntimeError, OSError) as exc:
        _error(request, exc)
        return redirect("platform:updates-diagnostics")
    if agent_kind == "cancel_preparation":
        messages.success(request, gettext("Preparação cancelada. Prepare a prévia de novo quando quiser."))
    else:
        messages.success(
            request,
            gettext("Reparo iniciado. O resultado aparece no histórico de reparos, abaixo, em alguns instantes."),
        )
    return redirect("platform:updates-diagnostics")
