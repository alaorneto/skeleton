from django import forms
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect
from django.utils.translation import gettext
from django.views.decorators.http import require_POST

from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.invitations import resend_invitation
from skeleton.tenancy.models import Invitation
from skeleton.web.errors import error_response
from skeleton.web.views import tenant_page


class ResendForm(forms.Form):
    revision = forms.IntegerField(min_value=1)


@tenant_page(capability="invitations.manage")
@require_POST
def resend(request, organization_id, sysid):
    invitation = Invitation.objects.filter(pk=sysid).first()
    if invitation is None:
        raise Http404
    form = ResendForm(request.POST)
    if set(request.POST) - {"revision", "from", "csrfmiddlewaretoken"} or not form.is_valid():
        from django.core.exceptions import ValidationError

        raise ValidationError(gettext("Revisão inválida."))
    try:
        resend_invitation(invitation, user=request.user, revision=form.cleaned_data["revision"], request=request)
    except ConcurrentUpdate:
        return error_response(request, gettext("Convite alterado. Atualize a lista."), status=409)
    messages.success(request, gettext("Convite reenviado para %(email)s.") % {"email": invitation.email})
    # From "Precisa de você" (#1484): back to what is left there.
    origin = {"home": "web:dashboard", "settings": "web:organization-admin"}.get(request.POST.get("from", ""))
    if origin:
        return redirect(origin, organization_id=organization_id)
    return redirect("web:access-list", organization_id=organization_id, resource="invitations")
