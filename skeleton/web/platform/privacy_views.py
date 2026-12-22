"""Erasure requests at /platform/privacy/ (#191): explicit views over ``skeleton.accounts.erasure``.

Only the platform administrator sees and decides them. The list shows who asked (by the identity's
current email, which becomes ``anon-…@erased.invalid`` once anonymized), the status and the dates, and
one screen per request says what the system checked before the irreversible word (#1491). Each
decision needs a recent authentication, POST with CSRF and the revision the administrator saw
(CAS); GET never changes state. Approving anonymizes the identity at once, which cannot be undone.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_POST, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step

from .guards import platform_page


class DecisionForm(forms.Form):
    decision = forms.ChoiceField(choices=(("approve", gettext_lazy("Aprovar")), ("reject", gettext_lazy("Recusar"))))
    revision = forms.IntegerField(min_value=1)


@platform_page()
@require_safe
def privacy(request: HttpRequest) -> HttpResponse:
    from django.db.models import Case, IntegerField, Value, When

    from skeleton.accounts.models import ErasureRequest

    pending = ErasureRequest.Status.PENDING
    rows = (
        ErasureRequest.objects.select_related("user")
        .annotate(turn=Case(When(status=pending, then=Value(0)), default=Value(1), output_field=IntegerField()))
        .order_by("turn", "-created_at")[:200]
    )
    return render(
        request,
        "skeleton/web/platform/privacy.html",
        {
            "platform_section": "privacy",
            # Waiting ones first, the oldest on top; then what was decided, the newest first.
            "rows": [
                *sorted((row for row in rows if row.turn == 0), key=lambda row: row.created_at),
                *(row for row in rows if row.turn),
            ],
        },
    )


def _trail(title: str) -> list[dict[str, str]]:
    return [{"label": gettext("Pedidos de eliminação"), "url": reverse("platform:privacy")}, {"label": title}]


def _describe_decision(request: Any, sysid: Any) -> Confirmation | None:
    """One screen decides the request (#1491): what the system checked, what changes and the typed word.

    ``?decision=reject`` confirms the refusal. A POST that refuses needs no word.
    """
    from skeleton.accounts.models import ErasureRequest

    posted = request.method == "POST"
    # On the POST the decision comes in the form: the level-4 word is checked whatever the URL says.
    decision = request.POST.get("decision") if posted else request.GET.get("decision", "approve")
    if decision not in ("approve", "reject") or (posted and decision == "reject"):
        return None
    rows = ErasureRequest.objects.select_related("user").filter(pk=sysid, status__in=ErasureRequest.OPEN)
    if posted:
        row = rows.first()
        if row is None:
            return None  # A request already decided: the view answers "Pedido indisponível", as before.
    else:
        row = get_object_or_404(rows)
    return _reject(row) if decision == "reject" else _approve(request, row)


def _reject(row: Any) -> Confirmation:
    title = gettext("Recusar o pedido de eliminação?")
    return Confirmation(
        title=title,
        subject=row.user.email,
        message=gettext("Avise a pessoa do motivo: o sistema não manda uma mensagem por você."),
        consequences=(
            gettext("A conta continua ativa e nada muda nela"),
            gettext("O pedido sai da fila como recusado"),
            gettext("A pessoa pode pedir de novo quando quiser"),
        ),
        reversible=True,
        submit_label=gettext("Recusar pedido"),
        cancel_url=reverse("platform:privacy-decide", args=(row.pk,)),
        hidden={"decision": "reject", "revision": row.revision},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "privacy", "breadcrumbs": _trail(gettext("Recusar"))},
    )


def _approve(request: Any, row: Any) -> Confirmation:
    from skeleton.access.administration import is_sole_administrator

    person = row.user
    own = person.pk == request.user.pk
    human = not person.is_service_account
    alone = human and is_sole_administrator(actor=request.user, user=person)
    # decide_erasure refuses all of these; here they are said before the person types.
    checks = [
        (gettext("É a conta de uma pessoa"), human),
        (gettext("Nenhuma organização fica sem administrador"), not alone),
    ]
    if own:
        checks.append((gettext("Outro administrador decide o pedido da sua própria conta"), False))
    title = gettext("Decidir o pedido de eliminação")
    return Confirmation(
        title=title,
        subject=person.email,
        message="",
        consequences=(
            gettext("O email e os nomes são substituídos e não podem ser recuperados"),
            gettext("Logins, sessões e tokens deixam de funcionar agora"),
            gettext("Notificações e preferências são apagadas"),
            gettext("Os registros das organizações continuam, ligados a uma identidade anônima"),
        ),
        confirm_word=gettext("ELIMINAR"),  # Level 4 (#1279): destroys the data of a person.
        checks=tuple(checks),
        submit_label=gettext("Eliminar os dados"),
        cancel_url=reverse("platform:privacy"),
        hidden={"decision": "approve", "revision": row.revision},
        template="skeleton/web/platform/privacy_decide.html",
        context={
            "platform_section": "privacy",
            "breadcrumbs": _trail(title),
            "erasure": row,
            "alone": alone,
            "own": own,
            "reject_url": reverse("platform:privacy-decide", args=(row.pk,)) + "?decision=reject",
        },
    )


@platform_page()
@confirmation_step(_describe_decision, word=True)
@require_POST
@recent_authentication_required
def privacy_decide(request: Any, sysid: Any) -> HttpResponse:
    from skeleton.accounts.erasure import decide_erasure
    from skeleton.accounts.models import ErasureRequest

    form = DecisionForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Decisão inválida."))
        return redirect("platform:privacy")
    try:
        decide_erasure(
            actor=request.user,
            request_id=sysid,
            approve=form.cleaned_data["decision"] == "approve",
            expected_revision=form.cleaned_data["revision"],
        )
    except ErasureRequest.DoesNotExist:
        messages.error(request, gettext("Pedido indisponível."))
    except ConcurrentUpdate:
        messages.error(request, gettext("O pedido mudou; confira a lista antes de decidir."))
    except (ValidationError, PermissionDenied) as error:
        messages.error(request, "; ".join(getattr(error, "messages", None) or [str(error)]))
    else:
        if form.cleaned_data["decision"] == "approve":
            messages.success(request, gettext("Os dados foram eliminados: a conta virou uma identidade anônima."))
        else:
            messages.success(request, gettext("Pedido recusado."))
    return redirect("platform:privacy")
