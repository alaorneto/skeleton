"""Erasure requests at /platform/privacy/ (#191): explicit views over ``skeleton.accounts.erasure``.

Only the platform administrator sees and decides them. The list shows who asked (by the identity's
current email, which becomes ``anon-…@erased.invalid`` once anonymized), the status and the dates. Each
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
    from skeleton.accounts.models import ErasureRequest

    rows = ErasureRequest.objects.select_related("user").order_by("-created_at")[:200]
    return render(
        request,
        "skeleton/web/platform/privacy.html",
        {"platform_section": "privacy", "rows": rows, "open_states": ErasureRequest.OPEN},
    )


def _describe_decision(request: Any, sysid: Any) -> Confirmation | None:
    """Approving erases an identity for good: it is confirmed first. Refusing needs no step."""
    from skeleton.accounts.models import ErasureRequest

    # On the POST the decision comes in the form: the level-4 word is checked whatever the URL says.
    decision = request.POST.get("decision") if request.method == "POST" else request.GET.get("decision")
    if decision != "approve":
        return None
    rows = ErasureRequest.objects.select_related("user").filter(pk=sysid, status__in=ErasureRequest.OPEN)
    if request.method == "POST":
        row = rows.first()
        if row is None:
            return None  # A request already decided: the view answers "Pedido indisponível", as before.
    else:
        row = get_object_or_404(rows)
    return Confirmation(
        title=gettext("Aprovar a eliminação"),
        subject=row.user.email,
        message=gettext(
            "O email e os nomes da pessoa são substituídos, os logins, sessões e tokens deixam de funcionar e as "
            "notificações e preferências dela são apagadas. Os registros de negócio continuam, ligados a uma "
            "identidade anônima. Não há como desfazer."
        ),
        consequences=(
            gettext("Logins, sessões e tokens da pessoa deixam de funcionar agora."),
            gettext("Email e nomes são substituídos; notificações e preferências são apagadas."),
        ),
        confirm_word=gettext("ELIMINAR"),  # Level 4 (#1279): destroys the data of a person.
        checks=(
            # decide_erasure refuses a service account; here it is said before the person types.
            (gettext("A conta é de uma pessoa, não de serviço."), not row.user.is_service_account),
        ),
        aside_title=gettext("Autenticação recente"),
        aside_lines=(gettext("Ações que não se desfazem pedem a senha de novo depois de alguns minutos."),),
        submit_label=gettext("Aprovar e eliminar"),
        cancel_url=reverse("platform:privacy"),
        eyebrow=gettext("Pedidos de eliminação"),
        hidden={"decision": "approve", "revision": row.revision},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "privacy"},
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
            messages.success(request, gettext("Pedido aprovado: a identidade foi anonimizada."))
        else:
            messages.success(request, gettext("Pedido recusado."))
    return redirect("platform:privacy")
