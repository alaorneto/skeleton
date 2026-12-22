"""Join requests (#26): ``/join/`` for the person, ``/o/<org>/admission/`` and ``/requests/`` for deciders.

``/join/<org>/`` answers the same 404 as a missing organization whenever the organization
does not accept requests. Every decision and withdrawal carries the revision the page
showed; a stale form answers 409.
"""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.access.capabilities import ADMISSION_CONFIGURE, ADMISSION_DECIDE, INVITATIONS_MANAGE
from skeleton.common.exceptions import ConcurrentUpdate, QuotaLimitExceeded
from skeleton.tenancy import admission
from skeleton.tenancy.context import current_context
from skeleton.tenancy.site import shareable_url
from skeleton.web.confirm import Confirmation, confirmation_step
from skeleton.web.errors import error_response
from skeleton.web.form_widgets import ChoiceCards, show_when

from .views import member_limit_meter, tenant_page

STATUS_LABELS = {
    "awaiting_verification": gettext_lazy("Aguardando confirmação do e-mail"),
    "pending": gettext_lazy("Aguardando aprovação"),
    "approved": gettext_lazy("Aprovado"),
    "rejected": gettext_lazy("Recusado"),
    "withdrawn": gettext_lazy("Retirado"),
    "expired": gettext_lazy("Expirado"),
}


def _global_page(view):
    """Pages of the person outside any organization: login and no tenant in the URL."""

    @login_required
    def wrapped(request, *args, **kwargs):
        if current_context().organization_id is not None:
            raise Http404
        return view(request, *args, **kwargs)

    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def request_rows(user, listed=()):
    """The person's requests; ``listed`` are the organizations of the directory, where one can ask again."""
    listed = {entry.organization_id for entry in listed}
    rows = []
    for item in admission.my_join_requests(user):
        status = admission.effective_status(item)
        rows.append(
            {
                "sysid": item.pk,
                "organization_name": item.organization.name,
                "status": status,
                "status_label": STATUS_LABELS.get(status, status),
                "revision": item.revision,
                "open": status in ("pending", "awaiting_verification"),
                "created_at": item.created_at,
                # Asking again only where the organization still lists itself for requests.
                "again_url": reverse("web:join-organization", args=[item.organization_id])
                if item.organization_id in listed and status in ("rejected", "expired", "withdrawn")
                else "",
            }
        )
    return rows


class JoinRequestForm(forms.Form):
    # The component marks the field "(opcional)"; the label never repeats it (#946).
    message = forms.CharField(
        label=gettext_lazy("Mensagem para quem administra"),
        max_length=admission.MESSAGE_MAX,
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text=gettext_lazy("Quem decide vê também seu nome e seu e-mail."),
    )


def _rate_limited(request, retry_after):
    response = error_response(
        request, gettext("Muitas solicitações em pouco tempo. Tente de novo mais tarde."), status=429
    )
    response["Retry-After"] = str(retry_after)
    return response


@_global_page
@require_safe
def join_directory(request):
    verified = admission.has_verified_email(request.user)
    organizations = admission.directory(request.user)
    return render(
        request,
        "skeleton/web/join/directory.html",
        {
            "verified": verified,
            "organizations": organizations,
            "requests": request_rows(request.user, organizations),
        },
    )


@_global_page
@require_http_methods(["GET", "POST"])
def join_organization(request, organization_id):
    if not admission.has_verified_email(request.user):
        return render(request, "skeleton/web/join/unverified.html", status=403)
    form = JoinRequestForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not form.is_valid():
            return _join_page(request, organization_id, form, status=400)
        try:
            with transaction.atomic():
                admission.submit_join_request(
                    user=request.user, organization_id=organization_id, message=form.cleaned_data["message"]
                )
        except admission.JoinRateLimited as limited:
            return _rate_limited(request, limited.retry_after)
        except admission.JoinUnavailable:
            raise Http404 from None
        except admission.AlreadyMember:
            return redirect("web:dashboard", organization_id=organization_id)
        messages.success(request, gettext("Pedido enviado. A resposta chega por e-mail."))
        return redirect("web:join")
    return _join_page(request, organization_id, form)


def _join_page(request, organization_id, form, *, status=200):
    try:
        target = admission.accepting(organization_id)
    except admission.JoinUnavailable:
        raise Http404 from None
    return render(request, "skeleton/web/join/request.html", {"form": form, "target": target}, status=status)


@_global_page
@require_POST
def join_withdraw(request, sysid):
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = None
    try:
        with transaction.atomic():
            admission.withdraw_join_request(user=request.user, join_request_id=sysid, expected_revision=revision)
    except admission.JoinUnavailable:
        raise Http404 from None
    except (ConcurrentUpdate, ValidationError):
        return error_response(
            request, gettext("O pedido mudou desde que a página foi aberta. Atualize e tente de novo."), status=409
        )
    messages.success(request, gettext("Pedido retirado."))
    return redirect("web:join")


# --------------------------------------------------------------------------- organization


def _role_choices(field):
    """Roles of the organization a decider may hand out: never the builtin administrator."""
    from skeleton.access.models import Role

    field.queryset = Role.objects.exclude(code="organization_admin", is_builtin=True).order_by("name")
    field.label_from_instance = lambda role: role.name
    return field


ENTRY_CARDS = {
    "approval": (gettext_lazy("Com aprovação"), gettext_lazy("Alguém decide cada pedido.")),
    "direct": (gettext_lazy("Direta"), gettext_lazy("A pessoa entra na hora.")),
}


def _entry_field(direct_value, *, direct_text, help_text):
    """The way in of a link or domain (#957): two radio cards, "Com aprovação" first."""
    return forms.ChoiceField(
        label=gettext_lazy("Entrada"),
        choices=(("approval", ENTRY_CARDS["approval"][0]), (direct_value, ENTRY_CARDS["direct"][0])),
        initial="approval",
        help_text=help_text,
        widget=ChoiceCards(
            descriptions={"approval": ENTRY_CARDS["approval"][1], direct_value: direct_text},
            icons={"approval": "clipboard-check", direct_value: "bolt"},
        ),
    )


class AdmissionPolicyForm(forms.Form):
    join_requests_enabled = forms.BooleanField(
        label=gettext_lazy("Aceitar pedidos"),
        required=False,
        help_text=gettext_lazy("Quem tem e-mail confirmado pode pedir para entrar, e alguém da organização decide."),
    )
    discoverable = show_when(
        forms.BooleanField(
            label=gettext_lazy("Aparecer na lista de organizações"),
            required=False,
            help_text=gettext_lazy("Desligado, só pede para entrar quem tiver o endereço para pedidos."),
        ),
        "join_requests_enabled",
        "on",
    )
    request_default_role = show_when(
        forms.ModelChoiceField(
            label=gettext_lazy("Papel de quem é aprovado"),
            queryset=None,
            required=False,
            empty_label=gettext_lazy("Membro, sem acesso ainda"),
            help_text=gettext_lazy(
                "O papel Membro só deixa entrar: o acesso aos aplicativos você define depois, na página da pessoa."
            ),
        ),
        "join_requests_enabled",
        "on",
    )
    join_links_enabled = forms.BooleanField(
        label=gettext_lazy("Permitir links de ingresso"),
        required=False,
        help_text=gettext_lazy("Um endereço que várias pessoas usam para entrar, com validade e limite de usos."),
    )
    signup_via_link_enabled = show_when(
        forms.BooleanField(
            label=gettext_lazy("Permitir criar conta pelo link"),
            required=False,
            help_text=gettext_lazy("Quem ainda não tem conta cria uma pelo link e entra depois de confirmar o e-mail."),
        ),
        "join_links_enabled",
        "on",
    )
    domain_join_enabled = forms.BooleanField(
        label=gettext_lazy("Aceitar quem tem e-mail de um domínio da organização"),
        required=False,
        help_text=gettext_lazy("Cadastre o domínio na aba Domínios de e-mail."),
    )
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    sections = (
        (gettext_lazy("Pedidos para entrar"), ("join_requests_enabled", "discoverable", "request_default_role")),
        (gettext_lazy("Links e e-mail"), ("join_links_enabled", "signup_via_link_enabled", "domain_join_enabled")),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _role_choices(self.fields["request_default_role"])


@tenant_page(capability=ADMISSION_CONFIGURE)
@require_http_methods(["GET", "POST"])
def admission_policy(request, organization_id):
    record = admission.current_policy()
    initial = {
        "join_requests_enabled": bool(record and record.join_requests_enabled),
        "discoverable": bool(record and record.discoverable),
        "join_links_enabled": bool(record and record.join_links_enabled),
        "signup_via_link_enabled": bool(record and record.signup_via_link_enabled),
        "domain_join_enabled": bool(record and record.domain_join_enabled),
        "request_default_role": record.request_default_role_id if record else None,
        "revision": admission.revision_of(record),
    }
    from skeleton.tenancy.setting_locks import locked_fields

    from .organization_settings_views import lock_fields

    data = request.POST.copy() if request.method == "POST" else None
    # Flags the platform locked (#701) are shown read-only and sent with their locked value.
    form = lock_fields(AdmissionPolicyForm(data, initial=initial), locked_fields("admission"), data)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = dict(form.cleaned_data)
            revision = data.pop("revision")
            try:
                with transaction.atomic():
                    admission.configure_policy(actor=request.user, data=data, expected_revision=revision)
            except ConcurrentUpdate:
                form.add_error(
                    None, gettext("As regras mudaram desde que a página foi aberta. Atualize e tente de novo.")
                )
                status = 409
            except ValidationError as exc:
                from skeleton.web.forms import form_error

                form_error(form, exc)
                status = 400
            else:
                messages.success(request, gettext("Entrada de novas pessoas salva."))
                return redirect("web:admission", organization_id=organization_id)
        else:
            status = 400
    dashboard = reverse("web:dashboard", kwargs={"organization_id": organization_id})
    return render(
        request,
        "skeleton/web/admission/policy.html",
        {
            "form": form,
            "organization_id": organization_id,
            "join_url": shareable_url(
                request, organization_id, reverse("web:join-organization", args=[organization_id])
            ),
            "breadcrumbs": [
                {"label": gettext("Início"), "url": dashboard},
                {"label": gettext("Entrada de novas pessoas")},
            ],
        },
        status=status,
    )


@tenant_page(capability=ADMISSION_DECIDE)
@require_safe
def join_requests(request, organization_id):
    return _queue_page(request, organization_id)


def _queue_page(request, organization_id, *, status=200, error=None):
    from skeleton.access.capabilities import ACCESS_MANAGE, capabilities_for
    from skeleton.access.overview import useful_roles

    rows = list(admission.pending_requests()[:200])
    returning = admission.previous_members([row.user_id for row in rows])
    useful = useful_roles() if rows else frozenset()
    dashboard = reverse("web:dashboard", kwargs={"organization_id": organization_id})
    return render(
        request,
        "skeleton/web/admission/requests.html",
        {
            "organization_id": organization_id,
            "rows": [
                {"record": row, "returning": row.user_id in returning, "no_access": row.role_id not in useful}
                for row in rows
            ],
            "without_access": any(row.role_id not in useful for row in rows),
            "approved": _approved_step(request, organization_id)
            if ACCESS_MANAGE in capabilities_for(request.user)
            else None,
            "error": error,
            "meter": member_limit_meter(organization_id),
            "breadcrumbs": [
                {"label": gettext("Início"), "url": dashboard},
                {"label": gettext("Solicitações de ingresso")},
            ],
        },
        status=status,
    )


def _approved_step(request, organization_id):
    """The next step of a request just approved (``?approved=``): the person's access, while they have none."""
    from uuid import UUID

    from skeleton.access import overview
    from skeleton.web.people_forms import display_name

    try:
        sysid = UUID(request.GET.get("approved", ""))
    except ValueError:
        return None
    member = overview.active_members().filter(pk=sysid).first()
    if member is None:
        return None
    if overview.active_members().filter(overview.with_access(overview.useful_roles()), pk=sysid).exists():
        return None
    person = display_name(member.user)
    return {
        "title": gettext("Falta dar acesso a %(person)s") % {"person": person},
        "detail": gettext("%(person)s já recebeu o e-mail e pode entrar, mas ainda não vê nenhum aplicativo.")
        % {"person": person},
        "action": {
            "label": gettext("Definir o acesso"),
            "icon": "key",
            "url": reverse(
                "web:access-edit",
                kwargs={"organization_id": organization_id, "resource": "memberships", "sysid": member.pk},
            ),
        },
    }


class ApproveForm(forms.Form):
    """Approve with another role than the one the request came with (#1485)."""

    def __init__(self, *args, roles, **kwargs):
        from skeleton.web.people_forms import ordered_roles, role_field

        super().__init__(*args, **kwargs)
        self.role_options = ordered_roles(roles)
        self.fields["role"] = role_field(self.role_options, label=gettext("Papel"))
        self.fields["revision"] = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def role(self):
        return next(role for role in self.role_options if str(role.pk) == self.cleaned_data["role"])


@tenant_page(capability=ADMISSION_DECIDE)
@require_http_methods(["GET", "POST"])
def join_request_approve(request, organization_id, sysid):
    """Approve a request with another role: the roles offered are the ones this person may hand out."""
    from skeleton.records.references import target_queryset
    from skeleton.tenancy.models import Invitation
    from skeleton.web.people_forms import display_name

    record = admission.pending_requests().filter(pk=sysid).first()
    if record is None:
        raise Http404
    roles = target_queryset(Invitation._meta.get_field("role"), user=request.user, source_model=Invitation).exclude(
        is_builtin=True, code="organization_admin"
    )
    form = ApproveForm(
        request.POST if request.method == "POST" else None,
        roles=roles,
        initial={"role": str(record.role_id), "revision": record.revision},
    )
    if request.method == "POST" and form.is_valid():
        return _decide(
            request, organization_id, sysid, approve=True, revision=form.cleaned_data["revision"], role=form.role()
        )
    queue = reverse("web:join-requests", kwargs={"organization_id": organization_id})
    person = display_name(record.user)
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": gettext("Aprovar %(person)s com outro papel") % {"person": person},
            "description": record.user.email,
            "form": form,
            "submit_label": gettext("Aprovar pedido"),
            "organization_id": organization_id,
            "cancel_url": queue,
            "breadcrumbs": [{"label": gettext("Solicitações"), "url": queue}, {"label": person}],
        },
        status=400 if form.is_bound else 200,
    )


@tenant_page(capability=ADMISSION_DECIDE)
@require_POST
def join_request_decide(request, organization_id, sysid):
    decision = request.POST.get("decision")
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = None
    if decision not in ("approve", "reject"):
        return _queue_page(request, organization_id, status=400, error=gettext("Escolha aprovar ou recusar."))
    return _decide(request, organization_id, sysid, approve=decision == "approve", revision=revision)


def _decide(request, organization_id, sysid, *, approve, revision, role=None):
    from skeleton.tenancy.models import Membership

    try:
        with transaction.atomic():
            record = admission.decide_join_request(
                actor=request.user,
                join_request_id=sysid,
                approve=approve,
                expected_revision=revision,
                role=role,
                request=request,
            )
    except admission.JoinUnavailable:
        raise Http404 from None
    except PermissionDenied:
        return _queue_page(
            request,
            organization_id,
            status=403,
            error=gettext(
                "Só quem administra a organização aprova um pedido com um papel que administra pessoas ou aplicativos."
            ),
        )
    except QuotaLimitExceeded as full:
        # The request stays pending (the transaction rolled back): it can be approved once a seat frees.
        return _queue_page(request, organization_id, status=409, error=" ".join(full.messages))
    except (ConcurrentUpdate, ValidationError):
        return _queue_page(
            request,
            organization_id,
            status=409,
            error=gettext("O pedido mudou ou já foi decidido. Confira a lista atualizada."),
        )
    queue = reverse("web:join-requests", kwargs={"organization_id": organization_id})
    if record.status != "approved":
        messages.success(request, gettext("Pedido de %(email)s recusado.") % {"email": record.user.email})
        return redirect(queue)
    messages.success(request, gettext("%(email)s agora é membro da organização.") % {"email": record.user.email})
    member = Membership.objects.filter(user_id=record.user_id).values_list("pk", flat=True).first()
    return redirect(f"{queue}?approved={member}")


# --------------------------------------------------------------------------- join links (#27)


def _invalid_link(request):
    return render(request, "skeleton/web/join/link_invalid.html", status=404)


@never_cache
@require_http_methods(["GET", "POST"])
def join_link(request, organization_id, token):
    """GET validates and remembers a reference (never the token); POST with CSRF uses the link."""
    from skeleton.tenancy import links

    if current_context().organization_id is not None:
        raise Http404
    try:
        proof = links.validate_join_link(organization_id, token)
    except links.InvalidJoinLink:
        links.forget(request)
        return _invalid_link(request)
    links.remember(request, proof)
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect(reverse("account_login") + "?next=" + request.path)
        try:
            with transaction.atomic():
                result = links.redeem_join_link(user=request.user, proof=proof)
        except links.InvalidJoinLink:
            links.forget(request)
            return _invalid_link(request)
        except PermissionDenied:
            return render(request, "skeleton/web/join/unverified.html", status=403)
        except QuotaLimitExceeded as full:
            return render(
                request, "skeleton/web/join/link.html", {"proof": proof, "error": " ".join(full.messages)}, status=409
            )
        links.forget(request)
        if result.outcome in ("member", "admitted"):
            if result.outcome == "admitted":
                messages.success(
                    request,
                    gettext("Você agora é membro de %(organization)s.") % {"organization": proof.organization_name},
                )
            return redirect("web:dashboard", organization_id=proof.organization_id)
        messages.success(request, gettext("Pedido enviado. A resposta chega por e-mail."))
        return redirect("web:join")
    return render(request, "skeleton/web/join/link.html", {"proof": proof})


class JoinLinkForm(forms.Form):
    label = forms.CharField(
        label=gettext_lazy("Nome do link"),
        max_length=100,
        help_text=gettext_lazy("Só para você reconhecer o link na lista."),
    )
    role = forms.ModelChoiceField(label=gettext_lazy("Papel de quem entrar"), queryset=None)
    mode = _entry_field(
        "direct",
        direct_text=gettext_lazy("A pessoa entra na hora."),
        help_text=gettext_lazy("Quem já foi membro sempre passa por aprovação."),
    )
    days = forms.IntegerField(label=gettext_lazy("Validade (dias)"), min_value=1, max_value=90, initial=7)
    max_uses = forms.IntegerField(label=gettext_lazy("Limite de usos"), min_value=1, max_value=10000, initial=10)
    sections = ((None, (("label", 6), ("role", 6), "mode", "days", "max_uses")),)

    def __init__(self, *args, **kwargs):
        from skeleton.access.models import Role

        super().__init__(*args, **kwargs)
        field = _role_choices(self.fields["role"])
        field.initial = Role.objects.filter(code="member", is_builtin=True).values_list("pk", flat=True).first()


def _link_row(link):
    """A link and whether it still lets someone in (#1485)."""
    if link.expires_at <= timezone.now():
        state, label = "expired", gettext("Venceu")
    elif link.use_count >= link.max_uses:
        state, label = "ended", gettext("Esgotado")
    else:
        state, label = "active", gettext("Ativo")
    return {"record": link, "state": state, "label": label}


def _links_page(request, organization_id, form, *, status=200, created=None, error=None):
    from skeleton.tenancy import links
    from skeleton.tenancy.admission import current_policy

    policy = current_policy()
    dashboard = reverse("web:dashboard", kwargs={"organization_id": organization_id})
    return render(
        request,
        "skeleton/web/admission/links.html",
        {
            "form": form,
            "organization_id": organization_id,
            "enabled": bool(policy and policy.join_links_enabled),
            "rows": [_link_row(link) for link in links.live_links()[:200]],
            "created": created,
            "error": error,
            "breadcrumbs": [{"label": gettext("Início"), "url": dashboard}, {"label": gettext("Links de ingresso")}],
        },
        status=status,
    )


@never_cache
@tenant_page(capability=INVITATIONS_MANAGE)
@require_http_methods(["GET", "POST"])
def join_links(request, organization_id):
    from skeleton.tenancy import links

    form = JoinLinkForm(request.POST if request.method == "POST" else None)
    if request.method != "POST":
        return _links_page(request, organization_id, form)
    if not form.is_valid():
        return _links_page(request, organization_id, form, status=400)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            link, token = links.create_join_link(
                actor=request.user,
                label=data["label"],
                role=data["role"],
                mode=data["mode"],
                days=data["days"],
                max_uses=data["max_uses"],
            )
    except PermissionDenied:
        form.add_error(
            "role",
            gettext("Só quem administra a organização cria links com um papel que administra pessoas ou aplicativos."),
        )
        return _links_page(request, organization_id, form, status=403)
    except ValidationError as exc:
        from skeleton.web.forms import form_error

        form_error(form, exc)
        return _links_page(request, organization_id, form, status=400)
    url = shareable_url(
        request, organization_id, reverse("web:join-link", kwargs={"organization_id": organization_id, "token": token})
    )
    # The token is shown in this response only; the page is never cached.
    return _links_page(request, organization_id, JoinLinkForm(), status=201, created={"label": link.label, "url": url})


def _describe_link_revoke(request, organization_id, sysid):
    """Revoking a link cannot be undone (#955): a new link has another address."""
    from skeleton.tenancy import links

    link = links.live_links().filter(pk=sysid).first()
    if link is None:
        raise Http404
    return Confirmation(
        title=gettext("Revogar link de ingresso"),
        subject=link.label,
        message=gettext(
            "O link deixa de funcionar na hora e não volta a valer. Quem já entrou por ele continua membro; "
            "para receber mais pessoas, crie outro link."
        ),
        submit_label=gettext("Revogar link"),
        cancel_url=reverse("web:join-links", kwargs={"organization_id": organization_id}),
        hidden={"revision": link.revision},
        context={"organization_id": organization_id},
    )


@tenant_page(capability=INVITATIONS_MANAGE)
@confirmation_step(_describe_link_revoke)
@require_POST
def join_link_revoke(request, organization_id, sysid):
    from skeleton.tenancy import links

    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = None
    try:
        with transaction.atomic():
            links.revoke_join_link(actor=request.user, link_id=sysid, expected_revision=revision)
    except links.InvalidJoinLink:
        raise Http404 from None
    except ConcurrentUpdate:
        return _links_page(
            request,
            organization_id,
            JoinLinkForm(),
            status=409,
            error=gettext("O link mudou. Atualize e tente de novo."),
        )
    messages.success(request, gettext("Link revogado. Ele deixa de funcionar na hora."))
    return redirect("web:join-links", organization_id=organization_id)


# --------------------------------------------------------------------------- verified domains (#28)


class DomainForm(forms.Form):
    domain = forms.CharField(
        label=gettext_lazy("Domínio"),
        max_length=253,
        help_text=gettext_lazy("Só o domínio, sem @."),
        widget=forms.TextInput(
            attrs={
                "placeholder": "empresa.com.br",
                "autocomplete": "off",
                "spellcheck": "false",
                "autocapitalize": "none",
            }
        ),
    )
    admission = _entry_field(
        "auto",
        direct_text=gettext_lazy("A pessoa entra ao confirmar o e-mail."),
        help_text=gettext_lazy("Quem já foi membro sempre passa por aprovação."),
    )
    role = forms.ModelChoiceField(label=gettext_lazy("Papel de quem entrar"), queryset=None)
    sections = ((None, (("domain", 6), ("role", 6), "admission")),)

    def __init__(self, *args, **kwargs):
        from skeleton.access.models import Role

        super().__init__(*args, **kwargs)
        field = _role_choices(self.fields["role"])
        field.initial = Role.objects.filter(code="member", is_builtin=True).values_list("pk", flat=True).first()


def _domains_page(request, organization_id, form, *, status=200, error=None):
    from skeleton.tenancy import domains
    from skeleton.tenancy.admission import current_policy

    policy = current_policy()
    rows = list(domains.domains())
    for row in rows:
        row.proof_name = domains.CHALLENGE_PREFIX + row.domain  # What the page copies.
    dashboard = reverse("web:dashboard", kwargs={"organization_id": organization_id})
    return render(
        request,
        "skeleton/web/admission/domains.html",
        {
            "form": form,
            "organization_id": organization_id,
            "enabled": bool(policy and policy.domain_join_enabled),
            "rows": rows,
            "error": error,
            "breadcrumbs": [
                {"label": gettext("Início"), "url": dashboard},
                {"label": gettext("Domínios de e-mail")},
            ],
        },
        status=status,
    )


@tenant_page(capability=ADMISSION_CONFIGURE)
@require_http_methods(["GET", "POST"])
def verified_domains(request, organization_id):
    from skeleton.tenancy import domains

    form = DomainForm(request.POST if request.method == "POST" else None)
    if request.method != "POST":
        return _domains_page(request, organization_id, form)
    if not form.is_valid():
        return _domains_page(request, organization_id, form, status=400)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            domains.add_domain(
                actor=request.user, domain=data["domain"], admission=data["admission"], role=data["role"]
            )
    except ValidationError as exc:
        from skeleton.web.forms import form_error

        form_error(form, exc)
        return _domains_page(request, organization_id, form, status=400)
    messages.success(
        request, gettext("Domínio cadastrado. Falta comprovar que ele é da organização: siga os passos abaixo.")
    )
    return redirect("web:verified-domains", organization_id=organization_id)


def _describe_domain_revoke(request, organization_id, sysid):
    """Removing a domain stops the admission by it and drops its proof (#955); verifying is not confirmed."""
    from skeleton.tenancy import domains

    if request.GET.get("action") != "revoke":
        return None
    record = domains.domains().filter(pk=sysid).first()
    if record is None:
        raise Http404
    return Confirmation(
        title=gettext("Remover domínio"),
        subject=record.domain,
        message=gettext(
            "Quem tem e-mail deste domínio deixa de entrar por ele na hora. Para voltar a usá-lo, é preciso "
            "cadastrá-lo e comprová-lo de novo."
        ),
        submit_label=gettext("Remover domínio"),
        cancel_url=reverse("web:verified-domains", kwargs={"organization_id": organization_id}),
        hidden={"action": "revoke", "revision": record.revision},
        context={"organization_id": organization_id},
    )


@tenant_page(capability=ADMISSION_CONFIGURE)
@confirmation_step(_describe_domain_revoke)
@require_POST
def verified_domain_action(request, organization_id, sysid):
    from skeleton.tenancy import domains

    action = request.POST.get("action")
    if action not in ("verify", "revoke"):
        return _domains_page(request, organization_id, DomainForm(), status=400, error=gettext("Ação inválida."))
    try:
        with transaction.atomic():
            if action == "verify":
                record = domains.verify_domain(actor=request.user, domain_id=sysid)
            else:
                try:
                    revision = int(request.POST.get("revision", ""))
                except ValueError:
                    revision = None
                domains.revoke_domain(actor=request.user, domain_id=sysid, expected_revision=revision)
                record = None
    except domains.DomainUnavailable:
        return _domains_page(
            request,
            organization_id,
            DomainForm(),
            status=409,
            error=gettext("Não foi possível verificar este domínio para esta organização."),
        )
    except ConcurrentUpdate:
        return _domains_page(
            request,
            organization_id,
            DomainForm(),
            status=409,
            error=gettext("O domínio mudou. Atualize e tente de novo."),
        )
    if record is None:
        messages.success(request, gettext("Domínio removido. Ninguém mais entra por ele."))
    elif record.status == "verified":
        messages.success(request, gettext("%(domain)s verificado.") % {"domain": record.domain})
    else:
        messages.warning(
            request,
            gettext("Ainda não encontramos o registro de %(domain)s. Ele pode levar algumas horas para valer.")
            % {"domain": record.domain},
        )
    return redirect("web:verified-domains", organization_id=organization_id)


@_global_page
@require_POST
def join_by_domain(request, organization_id):
    """The home page suggestion: apply the person's verified email domain to that organization."""
    from allauth.account.models import EmailAddress

    from skeleton.tenancy import domains

    targets = {item.organization_id: item for item in domains.suggestions(request.user)}
    target = targets.get(organization_id)
    if target is None:
        raise Http404
    email = (
        EmailAddress.objects.filter(user=request.user, verified=True, email__iendswith="@" + target.domain)
        .values_list("email", flat=True)
        .first()
    )
    with transaction.atomic():
        outcome = domains.apply_verified_email_admission(request.user, email or "")
    if outcome in ("admitted", "member"):
        return redirect("web:dashboard", organization_id=organization_id)
    if outcome == "requested":
        messages.success(request, gettext("Pedido enviado. A resposta chega por e-mail."))
        return redirect("web:join")
    if outcome == "full":
        messages.error(request, gettext("Esta organização não tem vagas no momento. Fale com o administrador."))
        return redirect("web:join")
    raise Http404
