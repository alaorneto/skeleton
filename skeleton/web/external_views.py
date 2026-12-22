"""Administration of the organization's external people (#532): portal policy, accesses and invitations.

The self signup of each app that declared one (#1423) is opened or closed here too.
"""

from django import forms
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST

from skeleton.access.capabilities import EXTERNAL_MANAGE
from skeleton.service_api import Conflict, Forbidden, InvalidInput, NotFound
from skeleton.service_api.external import ExternalAccessService
from skeleton.web.confirm import Confirmation, confirmation_step
from skeleton.web.views import tenant_page


class PortalPolicyForm(forms.Form):
    enabled = forms.BooleanField(
        label=gettext_lazy("Portal ligado"),
        required=False,
        help_text=gettext_lazy("Desligado, ninguém entra no portal e nenhum convite sai."),
    )
    invitation_ttl_hours = forms.IntegerField(
        label=gettext_lazy("Validade dos convites"),
        min_value=1,
        max_value=720,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
        help_text=gettext_lazy("Em horas, de 1 a 720 (30 dias)."),
    )
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)


def _revision(request):
    try:
        return int(request.POST.get("revision", ""))
    except ValueError:
        raise Http404 from None


@tenant_page(capability=EXTERNAL_MANAGE)
@require_http_methods(["GET", "POST"])
def external_admin(request, organization_id):
    from skeleton.common.exceptions import ConcurrentUpdate
    from skeleton.tenancy import external

    current = external.policy()
    initial = {
        "enabled": current.enabled,
        "invitation_ttl_hours": current.invitation_ttl_hours,
        "revision": current.revision if current.pk and not current._state.adding else 0,
    }
    form = PortalPolicyForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    external.configure_policy(
                        user=request.user,
                        enabled=data["enabled"],
                        invitation_ttl_hours=data["invitation_ttl_hours"],
                        expected_revision=data["revision"],
                    )
            except ConcurrentUpdate:
                form.add_error(None, gettext("O portal mudou desde que a página foi aberta. Atualize e tente de novo."))
                status = 409
            else:
                messages.success(request, gettext("Portal salvo."))
                return redirect("web:external", organization_id=organization_id)
        else:
            status = 400
    from skeleton.access.profiles import managed_label
    from skeleton.tenancy import external_signup
    from skeleton.web.people_views import trail

    service = ExternalAccessService()
    return render(
        request,
        "skeleton/web/external/admin.html",
        {
            "organization_id": organization_id,
            "form": form,
            "signups": [
                {
                    "item": service.signup_policy(actor=request.user, app_label=policy.app_label),
                    "app": managed_label(policy.app_label),
                    "url": request.build_absolute_uri(
                        reverse("external-signup", args=[organization_id, policy.app_label])
                    ),
                }
                for policy in external_signup.signup_policies()
            ],
            "accesses": [
                {"item": item, "app": managed_label(item.app_label)}
                for item in service.accesses(actor=request.user, page_size=100).items
            ],
            "invitations": [
                {"item": item, "app": managed_label(item.app_label)} for item in service.invitations(actor=request.user)
            ],
            "breadcrumbs": trail(organization_id, "memberships", gettext("Membros"), gettext("Pessoas externas")),
        },
        status=status,
    )


def _access(request, sysid):
    """The external access by the same authorized listing as the page (404 when it is not there)."""
    service, cursor = ExternalAccessService(), None
    while True:
        page = service.accesses(actor=request.user, cursor=cursor, page_size=100)
        for access in page.items:
            if access.sysid == sysid and access.is_active:
                return access
        if not page.next_cursor:
            raise Http404
        cursor = page.next_cursor


def _invitation(request, sysid):
    for invitation in ExternalAccessService().invitations(actor=request.user):
        if invitation.sysid == sysid:
            return invitation
    raise Http404


def _describe_access_revoke(request, organization_id, sysid):
    access = _access(request, sysid)
    return Confirmation(
        title=gettext("Revogar o acesso ao portal"),
        subject=access.display_name or gettext("Pessoa sem nome"),
        message=gettext(
            "A pessoa deixa de ver o registro no portal na próxima página que abrir. Para voltar a ter acesso, ela"
            " precisa de um convite novo."
        ),
        submit_label=gettext("Revogar acesso"),
        cancel_url=reverse("web:external", kwargs={"organization_id": organization_id}),
        hidden={"revision": access.revision},
        context={"organization_id": organization_id},
    )


def _describe_invitation_revoke(request, organization_id, sysid):
    invitation = _invitation(request, sysid)
    return Confirmation(
        title=gettext("Revogar o convite"),
        subject=invitation.email or invitation.phone,
        message=gettext(
            "O link enviado deixa de funcionar na hora. Para convidar a pessoa de novo, envie outro convite pelo"
            " aplicativo."
        ),
        submit_label=gettext("Revogar convite"),
        cancel_url=reverse("web:external", kwargs={"organization_id": organization_id}),
        hidden={"revision": invitation.revision},
        context={"organization_id": organization_id},
    )


@tenant_page(capability=EXTERNAL_MANAGE)
@confirmation_step(_describe_access_revoke)
@require_POST
@transaction.atomic
def external_access_revoke(request, organization_id, sysid):
    try:
        ExternalAccessService().revoke(actor=request.user, access_id=sysid, expected_revision=_revision(request))
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict:
        messages.error(request, gettext("O acesso mudou. Atualize a página e tente de novo."))
    else:
        messages.success(request, gettext("Acesso revogado."))
    return redirect("web:external", organization_id=organization_id)


@tenant_page(capability=EXTERNAL_MANAGE)
@confirmation_step(_describe_invitation_revoke)
@require_POST
@transaction.atomic
def external_invitation_revoke(request, organization_id, sysid):
    try:
        ExternalAccessService().revoke_invitation(
            actor=request.user, invitation_id=sysid, expected_revision=_revision(request)
        )
    except (NotFound, Forbidden):
        raise Http404 from None
    except Conflict:
        messages.error(request, gettext("O convite mudou. Atualize a página e tente de novo."))
    else:
        messages.success(request, gettext("Convite revogado."))
    return redirect("web:external", organization_id=organization_id)


@tenant_page(capability=EXTERNAL_MANAGE)
@require_POST
@transaction.atomic
def external_signup_policy(request, organization_id, app_label):
    """Open or close the self signup of one app (#1423), from the checkbox of its row."""
    try:
        policy = ExternalAccessService().configure_signup(
            actor=request.user,
            app_label=app_label,
            enabled=request.POST.get("enabled") == "on",
            expected_revision=_revision(request),
        )
    except (NotFound, Forbidden, InvalidInput):
        raise Http404 from None
    except Conflict:
        messages.error(request, gettext("A inscrição mudou. Atualize a página e tente de novo."))
    else:
        messages.success(
            request,
            gettext("Inscrição pelo portal ligada.") if policy.enabled else gettext("Inscrição pelo portal desligada."),
        )
    return redirect("web:external", organization_id=organization_id)
