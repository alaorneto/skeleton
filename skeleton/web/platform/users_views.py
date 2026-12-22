"""Platform administration of people: identities, roles, MFA reset and removal (#929)."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.access.services import LastAdministrator
from skeleton.accounts.platform import LastPlatformAdministrator
from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.accounts.services import (
    PLATFORM_USER_FIELDS,
    MFAResetRefused,
    create_identity,
    deactivate_user,
    mfa_methods,
    reset_mfa,
    update_platform_user,
)
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.views import form_error, pagination

from .forms import (
    PlatformUserCreateForm,
    PlatformUserForm,
    RevisionForm,
)
from .guards import platform_page
from .helpers import _model, _search, _show_chips

# --------------------------------------------------------------------------- users


@platform_page
@require_safe
def users(request):
    query, filters = _search(request)
    # Service accounts belong to their organization, outside platform lists and limits (#44).
    queryset = _model("sk_accounts.User").objects.filter(account_type="human").order_by("email")
    if query:
        from .helpers import list_search

        queryset = list_search(queryset, query)
    show, chips, filters = _show_chips(
        request,
        filters,
        [("", gettext("Todas")), ("platform", gettext("Com acesso de plataforma")), ("inactive", gettext("Inativas"))],
    )
    if show == "platform":
        # The full administrator (is_staff and is_superuser) or a limited role still granted (#34).
        queryset = queryset.filter(
            Q(is_staff=True, is_superuser=True)
            | Q(pk__in=_model("sk_accounts.PlatformRoleAssignment").objects.values("user_id"))
        )
    elif show == "inactive":
        queryset = queryset.filter(is_active=False)
    return render(
        request,
        "skeleton/web/platform/users.html",
        {
            "platform_section": "users",
            "rows": pagination(request, queryset, validated_filters=filters),
            "q": query,
            "chips": chips,
        },
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def user_create(request):
    form = PlatformUserCreateForm(request.POST or None)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            try:
                with transaction.atomic():
                    user = create_identity(
                        email=data["email"],
                        password=data["password1"],
                        first_name=data["first_name"],
                        last_name=data["last_name"],
                    )
            except ValidationError as exc:
                status = form_error(form, exc)
            except IntegrityError:
                form.add_error("email", gettext("Já existe uma identidade com este email."))
                status = 409
            else:
                messages.success(request, gettext("Identidade %(email)s criada.") % {"email": user.email})
                return redirect("platform:user", sysid=user.pk)
        else:
            status = 400
    return render(
        request,
        "skeleton/web/platform/form.html",
        {
            "platform_section": "users",
            "form": form,
            "title": gettext("Nova identidade"),
            "breadcrumbs": [
                {"label": gettext("Usuários"), "url": reverse("platform:users")},
                {"label": gettext("Nova identidade")},
            ],
            "description": gettext(
                "Cria a conta de uma pessoa nesta instância. Ela não entra em nenhuma organização por isso."
            ),
            "submit_label": gettext("Criar identidade"),
            "cancel_url": reverse("platform:users"),
        },
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def user_detail(request, sysid):
    user = get_object_or_404(_model("sk_accounts.User").objects, pk=sysid, account_type="human")
    initial = {name: getattr(user, name) for name in PLATFORM_USER_FIELDS}
    form = PlatformUserForm(request.POST or None, initial={**initial, "expected_revision": user.revision})
    status = 200
    if request.method == "POST":
        if form.is_valid():
            data = dict(form.cleaned_data)
            revision = data.pop("expected_revision")
            try:
                with transaction.atomic():
                    user = update_platform_user(user, actor=request.user, data=data, expected_revision=revision)
            except (ValidationError, ConcurrentUpdate, LastAdministrator) as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, gettext("Identidade atualizada."))
                return redirect("platform:user", sysid=user.pk)
        else:
            status = 400
    profile = _model("sk_accounts.UserProfile").objects.filter(user_id=user.pk).first()
    roles = _model("sk_accounts.PlatformRoleAssignment").objects.filter(user=user).order_by("role")
    return render(
        request,
        "skeleton/web/platform/user.html",
        {
            "platform_section": "users",
            "subject": user,
            "profile": profile,
            "form": form,
            "platform_roles": roles,
            "mfa_methods": mfa_methods(user),
            "is_self": user.pk == request.user.pk,
        },
        status=status,
    )


MFA_METHOD_LABELS = {
    "totp": gettext_lazy("Aplicativo autenticador"),
    "recovery_codes": gettext_lazy("Códigos de recuperação"),
}


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def user_mfa_reset(request, sysid):
    """Reset the MFA of a person who lost the authenticator and the recovery codes (#736)."""
    user = get_object_or_404(_model("sk_accounts.User").objects, pk=sysid, account_type="human")
    form = RevisionForm(
        request.POST if request.method == "POST" else None, initial={"expected_revision": user.revision}
    )
    status = 200
    error = None
    if request.method == "POST":
        if not form.is_valid():
            error = gettext("Formulário inválido. Atualize a página e tente novamente.")
            status = 400
        else:
            try:
                with transaction.atomic():
                    reset_mfa(user, actor=request.user, expected_revision=form.cleaned_data["expected_revision"])
            except ConcurrentUpdate:
                error = gettext("A identidade mudou. Atualize a página antes de tentar novamente.")
                status = 409
            except MFAResetRefused as exc:
                error = " ".join(exc.messages)
                status = 409
            else:
                messages.success(
                    request,
                    gettext("Os dois fatores de %(email)s foram redefinidos. A pessoa os configura de novo ao entrar.")
                    % {"email": user.email},
                )
                return redirect("platform:user", sysid=user.pk)
    methods = [str(MFA_METHOD_LABELS.get(method, method)) for method in mfa_methods(user)]
    return render(
        request,
        "skeleton/web/platform/confirm.html",
        {
            "platform_section": "users",
            "title": gettext("Redefinir os dois fatores?"),
            "breadcrumbs": [
                {"label": gettext("Usuários"), "url": reverse("platform:users")},
                {"label": user.email, "url": reverse("platform:user", args=(user.pk,))},
                {"label": gettext("Redefinir os dois fatores")},
            ],
            "subject_label": f"{user.email} · {', '.join(methods) or gettext('sem dois fatores cadastrados')}",
            "message": gettext("Confira por outro canal quem pediu antes de continuar. Um email avisa a pessoa."),
            "consequences": (
                gettext("O autenticador e os códigos de recuperação param de valer"),
                gettext("A pessoa sai de todos os aparelhos"),
                gettext("Ela configura de novo ao entrar, com a senha ou o login corporativo"),
            ),
            "reversible": True,
            "error": error,
            "submit_label": gettext("Redefinir os dois fatores"),
            "cancel_url": reverse("platform:user", kwargs={"sysid": user.pk}),
            "form": form,
        },
        status=status,
    )


@platform_page
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def user_roles(request, sysid):
    """Grant a limited platform role (#34); only the platform administrator."""
    from skeleton.accounts.platform import grant_platform_role

    user = get_object_or_404(_model("sk_accounts.User").objects, pk=sysid, account_type="human")
    try:
        with transaction.atomic():
            grant_platform_role(actor=request.user, user=user, role=request.POST.get("role", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect("platform:user", sysid=user.pk)
    messages.success(request, "Papel de plataforma concedido.")
    return redirect("platform:user", sysid=user.pk)


def _describe_role_revoke(request, sysid, assignment):
    user = get_object_or_404(_model("sk_accounts.User").objects, pk=sysid, account_type="human")
    row = get_object_or_404(_model("sk_accounts.PlatformRoleAssignment").objects, pk=assignment, user=user)
    return Confirmation(
        title=gettext("Revogar papel de plataforma"),
        subject=f"{user.email} · {row.get_role_display()}",
        message=gettext("A pessoa perde o papel e as sessões dela são encerradas na hora."),
        submit_label=gettext("Revogar papel"),
        cancel_url=reverse("platform:user", kwargs={"sysid": user.pk}),
        eyebrow=gettext("Usuários"),
        hidden={"revision": row.revision},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "users"},
    )


@platform_page
@confirmation_step(_describe_role_revoke)
@require_http_methods(["POST"])
@recent_authentication_required
@transaction.atomic
def user_role_revoke(request, sysid, assignment):
    from skeleton.accounts.platform import revoke_platform_role

    user = get_object_or_404(_model("sk_accounts.User").objects, pk=sysid, account_type="human")
    if not _model("sk_accounts.PlatformRoleAssignment").objects.filter(pk=assignment, user=user).exists():
        raise Http404
    try:
        revision = int(request.POST.get("revision", ""))
    except ValueError:
        revision = None
    with transaction.atomic():
        revoke_platform_role(actor=request.user, assignment_id=assignment, expected_revision=revision)
    messages.success(request, "Papel de plataforma revogado.")
    return redirect("platform:user", sysid=user.pk)


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def user_delete(request, sysid):
    user = get_object_or_404(_model("sk_accounts.User").objects, pk=sysid, account_type="human")
    form = RevisionForm(
        request.POST if request.method == "POST" else None, initial={"expected_revision": user.revision}
    )
    status = 200
    error = None
    if request.method == "POST":
        if not form.is_valid():
            error = gettext("Formulário inválido. Atualize a página e tente novamente.")
            status = 400
        else:
            try:
                with transaction.atomic():
                    deactivate_user(
                        user,
                        actor=request.user,
                        delete=True,
                        expected_revision=form.cleaned_data["expected_revision"],
                    )
            except ConcurrentUpdate:
                error = gettext("A identidade mudou. Atualize a página antes de tentar novamente.")
                status = 409
            except LastPlatformAdministrator:
                error = gettext("A remoção deixaria a plataforma sem administrador ativo.")
                status = 409
            except LastAdministrator:
                error = gettext("A remoção deixaria uma organização sem administrador ativo.")
                status = 409
            else:
                messages.success(
                    request,
                    gettext("Identidade %(email)s removida. Perfil e vínculos históricos foram mantidos.")
                    % {"email": user.email},
                )
                return redirect("platform:users")
    return render(
        request,
        "skeleton/web/platform/confirm.html",
        {
            "platform_section": "users",
            "title": gettext("Remover identidade"),
            "eyebrow": gettext("Usuários"),
            "subject_label": user.email,
            "message": gettext(
                "A identidade é desativada e marcada como removida; sessões são revogadas. "
                "Perfil, vínculos e auditoria são preservados. Não há exclusão física."
            ),
            "error": error,
            "submit_label": gettext("Remover identidade"),
            "cancel_url": reverse("platform:user", kwargs={"sysid": user.pk}),
            "form": form,
        },
        status=status,
    )
