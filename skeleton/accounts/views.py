from allauth.account.internal.decorators import login_not_required
from allauth.account.views import LogoutView
from allauth.account.views import ReauthenticateView as AllauthReauthenticateView
from allauth.mfa.base.views import ReauthenticateView as AllauthMFAReauthenticateView
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.http import urlencode
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from skeleton.common.client_ip import client_ip
from skeleton.common.exceptions import QuotaLimitExceeded
from skeleton.tenancy.external import forget_invitation as forget_external_invitation
from skeleton.tenancy.invitations import InvalidInvitation, accept_invitation, validate_invitation


@require_http_methods(["GET", "POST"])
def invitation_view(request, organization_id, token):
    try:
        proof = validate_invitation(organization_id, token)
    except (InvalidInvitation, ValidationError):
        return render(request, "account/invitation_invalid.html", status=400)
    forget_external_invitation(request)  # One invitation at a time: the last link opened (#1490).
    request.session["skeleton_invitation"] = {
        "organization": str(organization_id),
        "invitation": str(proof.sysid),
        "digest": proof.token_digest,
    }
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect("account_signup")
        from skeleton.accounts.reauthentication import has_recent_authentication, reauthentication_url

        # SSO-only accounts cannot reauthenticate locally; their login is accepted as before.
        if not has_recent_authentication(request, allow_without_reauthentication_flow=True):
            return redirect(f"{reauthentication_url(request.user)}?{urlencode({'next': request.path})}")
        try:
            accept_invitation(user=request.user, organization_id=organization_id, token=token)
        except QuotaLimitExceeded as full:
            # Reachable only when seats were taken by other paths after the invitation (#698).
            return render(
                request,
                "account/invitation.html",
                {
                    "invitation_email": proof.email,
                    "organization_name": proof.organization_name,
                    "own_account": True,
                    "error": " ".join(full.messages),
                },
                status=409,
            )
        except ValidationError:
            return render(request, "account/invitation_invalid.html", status=400)
        request.session.pop("skeleton_invitation", None)
        return redirect("web:dashboard", organization_id=organization_id)
    return render(
        request,
        "account/invitation.html",
        {
            "invitation_email": proof.email,
            "organization_name": proof.organization_name,
            "own_account": _owns(request.user, proof.email),
        },
    )


def _owns(user, email):
    """Whether the signed-in account is the invited one; the page tells which account to use when it is not."""
    from skeleton.accounts.emails import normalize_email

    return bool(user.is_authenticated and email and normalize_email(user.email or "") == email)


def _portal_refusal(request, status=400):
    """The one answer of a portal invitation that cannot be used, whatever the reason."""
    return render(request, "account/invitation_invalid.html", {"portal": True}, status=status)


def _portal_accepted(request, proof):
    return render(
        request,
        "account/external_invitation_accepted.html",
        {"organization_id": proof.organization_id, "organization_name": proof.organization_name},
    )


@never_cache
@require_http_methods(["GET", "POST"])
def external_invitation_view(request, organization_id, token):
    """Accept an invitation to an organization's portal (#532): sign in (or sign up) with the invited email.

    Opened by an anonymous person, an email invitation is also the permission to create the
    account of that address and only of it (#1490): the session keeps a reference to it, never
    the token, and the page is the same whether the address already has an account or not.
    """
    from skeleton.tenancy import external

    try:
        proof = external.validate(organization_id, token)
    except ValidationError:
        return _portal_refusal(request)
    if not request.user.is_authenticated:
        external.remember_invitation(request, proof)
    if proof.phone:
        return _external_phone_invitation(request, organization_id, token, proof)
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect(reverse_login(request.path))
        try:
            external.accept(user=request.user, organization_id=organization_id, token=token, ip=client_ip(request))
        except external.TooManyAttempts:
            return _portal_refusal(request, status=429)
        except ValidationError:
            # Another email, an unverified one, a plan limit: the same neutral answer.
            return _portal_refusal(request)
        external.forget_invitation(request)
        return _portal_accepted(request, proof)
    return render(
        request,
        "account/external_invitation.html",
        {
            "invitation_email": proof.email,
            "organization_name": proof.organization_name,
            "own_account": _owns(request.user, proof.email),
        },
    )


def _signup_open(request):
    from allauth.account.adapter import get_adapter

    return get_adapter(request).is_open_for_signup(request)


def _external_phone_invitation(request, organization_id, token, proof):
    """A portal invitation by phone (#1422): sign in, ask for the code, then confirm it.

    The page shows only the last digits of the number. ``send`` asks for a new code (sent by the
    app's channel); ``confirm`` accepts with the code typed. The code travels only in the body of
    the POST and is never written back. A refused code asks again with one message for every reason
    (#1490); the limits of attempts and of codes stay in the service, and an invitation that is no
    longer live keeps the neutral page.
    """
    from skeleton.accounts.forms import PhoneCodeForm
    from skeleton.tenancy import external

    def page(*, code_sent, refused=False):
        context = {
            "phone_ending": external.masked_phone(proof.phone)[-4:],
            "organization_name": proof.organization_name,
            "code_form": PhoneCodeForm(),
            "code_sent": code_sent,
            "code_refused": refused,
            "signup_open": not request.user.is_authenticated and _signup_open(request),
        }
        return render(request, "account/external_invitation_phone.html", context)

    if request.method != "POST":
        return page(
            code_sent=request.user.is_authenticated and external.phone_code_sent(user=request.user, proof=proof)
        )
    if not request.user.is_authenticated:
        return redirect(reverse_login(request.path))
    action = request.POST.get("action")
    try:
        if action == "send":
            external.send_phone_code(
                user=request.user, organization_id=organization_id, token=token, ip=client_ip(request)
            )
            return page(code_sent=True)
        if action != "confirm":
            return _portal_refusal(request)
        external.accept_phone(
            user=request.user,
            organization_id=organization_id,
            token=token,
            code=request.POST.get("code", ""),
            ip=client_ip(request),
        )
    except external.TooManyAttempts:
        return _portal_refusal(request, status=429)
    except external.WrongPhoneCode:
        # 200 on purpose: the middleware rolls back every answer from 400 up, and with it the attempt
        # that accept_phone counted. A 4xx here would leave the limit of tries per code without effect.
        return page(code_sent=True, refused=True)
    except ValidationError:
        # An invitation that ended meanwhile, a plan limit, the portal turned off: the same answer.
        return _portal_refusal(request)
    return _portal_accepted(request, proof)


@never_cache
@require_http_methods(["GET", "POST"])
def external_signup_view(request, organization_id, app_label):
    """The self signup of an app to an organization's portal (#1423); 404 unless the organization opened it.

    The person signs in (or signs up), confirms the email and types what the app asks. The data
    goes to the app's recognizer and nowhere else; every refusal (not recognized, already admitted,
    a plan limit) is the same neutral page, and too many attempts the same page with 429.
    """
    from skeleton.tenancy import external, external_signup

    spec = external_signup.open_signup(organization_id, app_label)
    page = {"organization_id": organization_id, "organization_name": external.public_name(organization_id)}
    if not request.user.is_authenticated:
        return render(request, "account/external_signup.html", {**page, "signup_open": _signup_open(request)})
    if external_signup.verified_email(request.user) is None:
        return render(request, "account/external_signup.html", {**page, "unverified": True})
    form = spec.form(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not form.is_valid():
            return render(request, "account/external_signup.html", {**page, "form": form}, status=400)
        try:
            external_signup.sign_up(
                user=request.user,
                organization_id=organization_id,
                app_label=app_label,
                data=form.cleaned_data,
                ip=client_ip(request),
            )
        except external_signup.TooManyAttempts:
            return render(request, "account/external_signup_refused.html", page, status=429)
        except ValidationError:
            return render(request, "account/external_signup_refused.html", page, status=400)
        return render(request, "account/external_signup_done.html", page)
    return render(request, "account/external_signup.html", {**page, "form": form})


def reverse_login(next_path):
    from django.urls import reverse

    return reverse("account_login") + "?" + urlencode({"next": next_path})


@method_decorator(login_not_required, name="dispatch")
class ProviderLogoutView(LogoutView):
    """End the local allauth session before a reviewed browser logout redirect."""

    def get_redirect_url(self):
        from allauth.account.internal.flows.login import AUTHENTICATION_METHODS_SESSION_KEY

        from skeleton.accounts.providers import configured_providers, govbr_openid_configuration

        if self.request.method == "POST" and self.request.user.is_authenticated:
            methods = self.request.session.get(AUTHENTICATION_METHODS_SESSION_KEY, [])
            providers = [self.request.session.get("skeleton_govbr_logout_provider")]
            providers.extend(
                method.get("provider") for method in reversed(methods) if method.get("method") == "socialaccount"
            )
            for provider_id in providers:
                binding = configured_providers().get(provider_id)
                if binding is not None and binding.protocol == "govbr":
                    options = binding.app["settings"]
                    endpoint = govbr_openid_configuration(options["govbr_environment"])["end_session_endpoint"]
                    return (
                        endpoint
                        + "?"
                        + urlencode(
                            {
                                "post_logout_redirect_uri": options["govbr_logout_redirect_uri"],
                            }
                        )
                    )
        return super().get_redirect_url()


logout = ProviderLogoutView.as_view()


# ----------------------------------------------------------------------------- confirmation

CONFIRM_TEMPLATE = "skeleton/web/confirm.html"


def confirmation_page(request, *, title, subject, message, submit_label, cancel_url, hidden=None):
    """The confirmation of an irreversible action of the account (#769), on the page of the web.

    The same page and context as ``skeleton.web.confirm``, which this package cannot import
    (the kernel never imports the surfaces, docs/architecture.md): the target, the consequence,
    a red button that POSTs to the same URL and "Cancelar".
    """
    return render(
        request,
        CONFIRM_TEMPLATE,
        {
            "title": title,
            "message": message,
            "submit_label": submit_label,
            "cancel_url": cancel_url,
            "subject_label": subject,
            "eyebrow": gettext("Minha conta"),
            "hidden": sorted((hidden or {}).items()),
        },
    )


@login_not_required
@never_cache
def verification_sent(request):
    """allauth's "verify your email" page with the address the person has just typed (#1490).

    It comes from the login this session left pending, so nobody else sees it, and it is the same
    whether the address was new or already had an account (allauth keeps the typed one).
    """
    from allauth.account.internal.stagekit import unstash_login
    from allauth.account.views import EmailVerificationSentView

    login = unstash_login(request, peek=True)
    address = (login.email or getattr(login.user, "email", "")) if login is not None else ""
    return EmailVerificationSentView.as_view(extra_context={"sent_to": address})(request)


# ------------------------------------------------------------------------------ email addresses


def _own_address(user, *, pk=None, email=None):
    """One of the person's own addresses, or ``None``: another person's never matches (#945)."""
    from allauth.account.models import EmailAddress

    rows = EmailAddress.objects.filter(user_id=user.pk)
    if pk is not None:
        return rows.filter(pk=pk).first()
    return rows.filter(email__iexact=email or "").first() if email else None


@require_http_methods(["GET", "POST"])
def email(request):
    """``/accounts/email/``: allauth's page, except that removing goes through a confirmation (#945).

    A removal never runs from this page: a POST with ``action_remove`` (an old page or a forged
    form) is sent to the confirmation of that address, whose red button removes it. An invalid
    address to add answers 400 with the typed value.
    """
    from allauth.account import views as allauth_views

    if request.method == "POST" and "action_remove" in request.POST:
        if not request.user.is_authenticated:
            return redirect(reverse_login(reverse("account_email")))
        address = _own_address(request.user, email=request.POST.get("email", ""))
        if address is not None and not address.primary:
            return redirect("account_email_remove", pk=address.pk)
        return redirect("account_email")
    response = allauth_views.email(request)
    if request.method == "POST" and "action_add" in request.POST and response.status_code == 200:
        form = (getattr(response, "context_data", None) or {}).get("form")
        if form is not None and form.errors:
            response.status_code = 400
    return response


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def email_remove(request, pk):
    """``/accounts/email/<pk>/remove/``: GET confirms, POST removes the address (#945).

    Only the person's own address (another one answers 404); the primary address is never
    removed: mark another one as primary first. The removal is allauth's (reauthentication,
    signal, message and the notice to the account).
    """
    from allauth.account.internal.flows import manage_email

    address = _own_address(request.user, pk=pk)
    if address is None:
        raise Http404
    if address.primary:
        messages.error(
            request, gettext("O e-mail principal não pode ser removido. Torne outro e-mail principal antes.")
        )
        return redirect("account_email")
    if request.method == "GET":
        return confirmation_page(
            request,
            title=gettext("Remover o e-mail"),
            subject=address.email,
            message=gettext(
                "O endereço deixa de servir para entrar e para recuperar a senha, e as mensagens deixam de chegar"
                " nele. Para usá-lo de novo, será preciso adicioná-lo e confirmá-lo outra vez."
            ),
            submit_label=gettext("Remover e-mail"),
            cancel_url=reverse("account_email"),
        )
    manage_email.delete_email(request, address)
    return redirect("account_email")


# --------------------------------------------------------------------------- reauthentication (#1116)


class ReturnAfterReauthenticationMixin:
    """The confirmation of identity never runs the action it was asked for (#1116).

    allauth's ``form_valid`` records the confirmation and replays the suspended POST in this same
    request. Here the suspended POST is taken out first, so allauth only records and redirects; it
    becomes a pending action, and the person goes back to the page that asked for it.
    """

    def form_valid(self, form):
        from skeleton.accounts.reauthentication import continue_after_reauthentication, take_suspended_request

        suspended = take_suspended_request(self.request)
        response = super().form_valid(form)
        if suspended is None:
            return response
        return continue_after_reauthentication(self.request, suspended) or response


class PasswordReauthenticateView(ReturnAfterReauthenticationMixin, AllauthReauthenticateView):
    pass


class MFAReauthenticateView(ReturnAfterReauthenticationMixin, AllauthMFAReauthenticateView):
    pass


reauthenticate = PasswordReauthenticateView.as_view()
mfa_reauthenticate = MFAReauthenticateView.as_view()


@login_required
@never_cache
@require_http_methods(["GET"])
def reauthentication_continue(request):
    """Where a confirmed action is sent again when its page is unknown (no same-site Referer)."""
    return render(request, "account/reauthenticate_continue.html")
