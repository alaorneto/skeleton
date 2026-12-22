"""Admission decisions live in adapters, not race-prone social signals."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, NoReturn

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.mfa.adapter import DefaultMFAAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpRequest, HttpResponseForbidden
from django.utils.translation import gettext

from skeleton.accounts.mfa import cipher
from skeleton.accounts.providers import admission_for, binding_for_sociallogin
from skeleton.accounts.services import ensure_profile, normalized_email, password_allowed
from skeleton.common.logging import security_event
from skeleton.tenancy.external import pending_invitation as pending_external_invitation
from skeleton.tenancy.invitations import accept_invitation, pending_invitation

if TYPE_CHECKING:
    from skeleton.access.models import Role
    from skeleton.accounts.models import User
    from skeleton.accounts.providers import ProviderBinding
    from skeleton.tenancy.external import ExternalProof
    from skeleton.tenancy.links import JoinLinkProof
    from skeleton.tenancy.models import JoinRequest, Membership, Organization


def _domain_admission(user: User, email: str) -> str:
    """Admission by verified email domain (#28); skipped if this request already chose a tenant."""
    from skeleton.tenancy.context import InvalidContext
    from skeleton.tenancy.domains import apply_verified_email_admission

    try:
        return apply_verified_email_admission(user, email)
    except InvalidContext:
        # Another admission (link, invitation, SSO) already used this request's tenant; the
        # person can still use the domain later from the home page suggestion.
        return "skipped"


def _deny() -> NoReturn:
    raise ImmediateHttpResponse(HttpResponseForbidden("Identity admission denied."))


def _accept_pending(request: Any, user: User) -> bool:
    proof = pending_invitation(request)
    if proof is None:
        return False
    from skeleton.common.exceptions import QuotaLimitExceeded

    try:
        with transaction.atomic():
            accept_invitation(user=user, organization_id=proof.organization_id, proof=proof, verified_signup=True)
    except QuotaLimitExceeded:
        # The account exists; the invitation stays pending until a seat frees (#698).
        security_event(
            "membership.limit_reached", reason_code="invitation", record_sysid=str(proof.organization_id), status=409
        )
        return False
    # setup_user_email runs after save_user; preserve only this request's proof.
    request._skeleton_verified_invitation_email = proof.email
    request.session.pop("skeleton_invitation", None)
    return True


def _accept_external(request: Any, user: User, proof: ExternalProof) -> None:
    """Admit the account just created from a portal invitation, in the sign-up's transaction (#1490).

    The proof was validated again in this request, and its token was sent only to that address: the
    address is written as verified. A plan without room (or too many attempts from the IP) keeps the
    account and the invitation, to be accepted later by the same link; an invitation that ended
    meanwhile undoes the whole sign-up, with the same neutral page as its link.
    """
    from django.contrib import messages
    from django.shortcuts import render
    from django.urls import reverse

    from skeleton.common.client_ip import client_ip
    from skeleton.common.exceptions import QuotaLimitExceeded
    from skeleton.tenancy import external

    external.forget_invitation(request)
    try:
        with transaction.atomic():
            external.accept(
                user=user,
                organization_id=proof.organization_id,
                proof=proof,
                ip=client_ip(request),
                verified_signup=True,
            )
    except (QuotaLimitExceeded, external.TooManyAttempts):
        security_event("external.signup_not_admitted", record_sysid=str(proof.organization_id), status=409)
        messages.warning(
            request,
            gettext(
                "Sua conta foi criada, mas o convite não pôde ser aceito agora. Abra de novo o link do convite mais"
                " tarde ou fale com quem o enviou."
            ),
        )
    except external.InvalidExternalInvitation as ended:
        raise ImmediateHttpResponse(
            render(request, "account/invitation_invalid.html", {"portal": True}, status=400)
        ) from ended
    else:
        request._skeleton_portal_url = reverse(
            "web:portal-organization", kwargs={"organization_id": proof.organization_id}
        )
    request._skeleton_verified_invitation_email = proof.email


def _name_from_invitation(user: User, form: Any) -> None:
    """The name of an account created from an invitation (#1076): the "Nome" of the sign-up form.

    The form starts with the name typed on the invitation; what the person sends wins. The first
    word becomes the first name and the rest the last name, as on the profile page.
    """
    cleaned = getattr(form, "cleaned_data", None) or {}
    name = " ".join(str(cleaned.get("name") or "").split())
    if not name or user.first_name or user.last_name:
        return
    first, _, last = name.partition(" ")
    user.first_name = first[:150]
    user.last_name = last[:150]


def _link_signup(request: HttpRequest) -> JoinLinkProof | None:
    """The join link this session opened, when its organization lets people sign up through it (#27)."""
    from skeleton.tenancy.links import pending_join_link

    proof = pending_join_link(request)
    return proof if proof is not None and proof.signup_allowed else None


class AccountAdapter(DefaultAccountAdapter):
    def pre_login(self, request: HttpRequest, user: User, **kwargs: Any) -> Any:
        # Defense in depth after the backend: no interactive login path admits a service account (#44).
        if getattr(user, "is_service_account", False):
            _deny()
        return super().pre_login(request, user, **kwargs)

    def is_open_for_signup(self, request: HttpRequest) -> bool:
        return (
            pending_invitation(request) is not None
            or getattr(settings, "SKELETON_PUBLIC_SIGNUP", False)
            or _link_signup(request) is not None
            # The invited email of a portal invitation, and only it (#1490): the form fixes the address.
            or pending_external_invitation(request) is not None
        )

    def get_signup_redirect_url(self, request: HttpRequest) -> str:
        """The portal just opened by the invitation the account was created from (#1490)."""
        return getattr(request, "_skeleton_portal_url", None) or super().get_signup_redirect_url(request)

    def get_login_redirect_url(self, request: HttpRequest) -> str:
        """Someone who only has a portal lands on it, not on an empty list of organizations (#1490)."""
        from django.shortcuts import resolve_url
        from django.urls import reverse

        from skeleton.tenancy.external import only_external

        url = super().get_login_redirect_url(request)
        if url == resolve_url(settings.LOGIN_REDIRECT_URL) and only_external(request.user):
            return reverse("web:portal")
        return url

    def clean_email(self, email: str) -> str:
        return normalized_email(super().clean_email(email))

    def get_reauthentication_methods(self, user: Any) -> list[dict[str, Any]]:
        """With MFA enrolled, sensitive actions are confirmed by MFA only, never by the password (#818).

        The authenticator code (or a recovery code, or a security key) proves the person holds the
        device; the password alone does not. allauth refuses a method outside this list, so its
        password page sends the person to the MFA one. Without MFA the password stays.
        """
        methods = super().get_reauthentication_methods(user)
        mfa = [method for method in methods if method["id"].startswith("mfa_reauthenticate")]
        return mfa or methods

    def is_email_verified(self, request: HttpRequest, email: str) -> bool:
        if getattr(request, "_skeleton_verified_invitation_email", None) == normalized_email(email):
            return True
        proof = pending_invitation(request)
        return bool(proof and proof.email == normalized_email(email)) or super().is_email_verified(request, email)

    def save_user(self, request: HttpRequest, user: User, form: Any, commit: bool = True) -> User:
        with transaction.atomic():
            user = super().save_user(request, user, form, commit=False)
            user.email = normalized_email(user.email)
            proof = pending_invitation(request)
            # Only the local sign-up spends a portal invitation: a provider's sign-up (commit=False)
            # keeps its own admission rules (#1490).
            portal = pending_external_invitation(request) if commit and proof is None else None
            invited = proof or portal
            if invited is not None and user.email != invited.email:
                raise ValidationError({"email": gettext("O email do convite não pode ser alterado.")})
            if invited is not None:
                _name_from_invitation(user, form)
            if commit:
                user.save()
                ensure_profile(user)
                if portal is not None:
                    _accept_external(request, user, portal)
                elif not _accept_pending(request, user):
                    link = _link_signup(request)
                    if link is not None:
                        from skeleton.tenancy.links import forget, start_link_signup

                        # Holds one use until the email is confirmed (possibly on another device).
                        start_link_signup(user=user, proof=link)
                        forget(request)
            return user

    def confirm_email(self, request: HttpRequest, email_address: Any) -> Any:
        with transaction.atomic():
            confirmed = super().confirm_email(request, email_address)
            if confirmed and email_address.user.is_active and not email_address.user.deleted_at:
                from skeleton.tenancy.links import finish_link_signup

                if finish_link_signup(email_address.user) is None:
                    _domain_admission(email_address.user, email_address.email)
            if confirmed:
                from allauth.socialaccount.models import SocialAccount

                from skeleton.accounts.providers import configured_providers
                from skeleton.tenancy.context import system_context
                from skeleton.tenancy.models import Membership, Organization

                user = email_address.user
                if not user.is_active or user.deleted_at:
                    _deny()
                for account in SocialAccount.objects.filter(user=user):
                    binding = configured_providers().get(account.provider)
                    pending = account.extra_data.get("skeleton_pending_email")
                    if not (
                        binding
                        and binding.organization_slug
                        and admission_for(binding).jit_provisioning
                        and pending == normalized_email(email_address.email)
                        and account.extra_data.get("skeleton_binding") == binding.fingerprint
                    ):
                        continue
                    target = SocialAccountAdapter()._binding_target(binding)
                    if target is None:
                        # The admission is no longer possible; the email confirmation itself must not fail.
                        security_event("sso.jit_admission_skipped", level=logging.WARNING, target_sysid=str(user.pk))
                        continue
                    organization, role = target
                    with system_context(reason="sso:validated", organization_id=organization.pk):
                        Organization.objects.select_for_update(no_key=True).get(pk=organization.pk)
                        # A pending initial admission is not authority to undo local offboarding.
                        existed = Membership.objects.with_deleted().filter(user=user).exists()
                        account.extra_data = {"skeleton_binding": binding.fingerprint}
                        account.save(update_fields=["extra_data"])
                        if not existed:
                            admit_or_request_social(user, binding)
            return confirmed

    def send_password_reset_mail(self, user: User, email: str, context: dict[str, Any]) -> Any:
        if password_allowed(user):
            return super().send_password_reset_mail(user, email, context)
        return None

    def set_password(self, user: User, password: str) -> None:
        from skeleton.accounts.services import set_local_password

        set_local_password(user, password)

    def is_safe_url(self, url: str) -> bool:
        """Also an organization address (#486), but only that: never another host under the base domain.

        allauth accepts any host of ``ALLOWED_HOSTS``, and ``.<base domain>`` is there (#482):
        a URL on an organization host is safe only when ``is_site_url`` says so and the current
        request is on a host that shares the session.
        """
        from urllib.parse import urlsplit

        from allauth.core import context as allauth_context

        from skeleton.tenancy.site import classify_host, is_site_url, shares_session

        if not url:
            return False
        netloc = urlsplit(url).netloc
        if netloc:
            host = netloc.rpartition("@")[2]
            kind = classify_host(host)
            if kind.kind != "platform":
                request = allauth_context.request
                if kind.kind == "organization" and not kind.label and kind.organization_id is not None:
                    site = getattr(request, "organization_site", None)
                    return bool(
                        site is not None
                        and site.organization_id == kind.organization_id
                        and is_site_url(url, organization_id=site.organization_id)
                    )
                return shares_session(request.get_host()) and is_site_url(url)
        return bool(super().is_safe_url(url))

    def send_mail(self, template_prefix: str, email: str, context: dict[str, Any]) -> None:
        from types import SimpleNamespace

        from allauth.core import context as allauth_context
        from django.contrib.sites.shortcuts import get_current_site

        from skeleton.common.mail import schedule_mail

        request = allauth_context.request
        # The base context of allauth's own send_mail (#508): without it the templates greet
        # "Hello from !". The caller's keys still win.
        base: dict[str, Any] = {"email": email}
        if request is not None:
            base |= {"request": request, "current_site": get_current_site(request)}
        context = base | context
        site = getattr(request, "organization_site", None)
        if site is not None:
            # Account emails sent from an organization address greet with its public name (#486).
            context["current_site"] = SimpleNamespace(name=site.name, domain=request.get_host())
        elif request is not None and "current_site" in base:
            from skeleton.appearance.snapshot import current_appearance

            product = current_appearance().product_name
            if product:
                # On the main domain they greet with the product name of the instance (#600).
                context["current_site"] = SimpleNamespace(name=product, domain=request.get_host())
        # Render now; the commit callback holds only materialized email, never lazy tenant ORM.
        message = self.render_mail(template_prefix, email, context)
        schedule_mail(message, request=request)


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    PROVIDER_CLASSES = {"oidc": "openid_connect", "saml": "saml", "ldap": "ldap"}

    def list_apps(self, request: HttpRequest, provider: str | None = None, client_id: str | None = None) -> list[Any]:
        """File apps plus database providers (#29), built in memory per request, never saved."""
        from allauth.socialaccount.models import SocialApp

        from skeleton.accounts.identity_providers import database_bindings

        apps = super().list_apps(request, provider=provider, client_id=client_id)
        present = {app.provider_id for app in apps if app.provider_id}
        for binding in database_bindings():
            if binding.provider_id in present or binding.protocol not in self.PROVIDER_CLASSES:
                continue  # The file keeps its own app; validate_provider_bindings reports conflicts.
            app = SocialApp(provider=self.PROVIDER_CLASSES[binding.protocol], **binding.app)
            if provider and provider not in (app.provider, app.provider_id):
                continue
            if client_id and app.client_id != client_id:
                continue
            apps.append(app)
        return apps

    def is_email_verified(self, provider: Any, email: str) -> bool:
        # Preserve protocol evidence, never fabricate it from operator/domain overrides.
        return False

    def can_authenticate_by_email(self, login: Any, email: str) -> bool:
        return False

    def is_open_for_signup(self, request: HttpRequest, sociallogin: Any) -> bool:
        binding = binding_for_sociallogin(sociallogin)
        return (
            pending_invitation(request) is not None
            or bool(binding.organization_slug and admission_for(binding).jit_provisioning)
            or bool(not binding.organization_slug and getattr(settings, "SKELETON_PUBLIC_SIGNUP", False))
        )

    def pre_social_login(self, request: HttpRequest, sociallogin: Any) -> None:
        """One step per concern, in the order they apply (#304)."""
        self._refuse_service_account(request, sociallogin)
        binding = binding_for_sociallogin(sociallogin)
        connecting = sociallogin.state.get("process") == "connect"
        if connecting:
            self._require_recent_connect(request)
        if sociallogin.is_existing:
            self._check_existing(request, sociallogin, binding, connecting)
        elif not connecting:
            self._check_first_login(request, sociallogin, binding)
        self._minimize(sociallogin, binding)
        if binding.organization_slug:
            self._resolve_binding(binding)
        if connecting and binding.protocol == "govbr":
            # Connecting also opens a government browser session. Only a
            # validated, recently authenticated flow can set this provider ID.
            request.session["skeleton_govbr_logout_provider"] = binding.provider_id

    def _refuse_service_account(self, request: HttpRequest, sociallogin: Any) -> None:
        if getattr(getattr(request, "user", None), "is_service_account", False) or (
            sociallogin.is_existing and sociallogin.user.is_service_account
        ):
            _deny()  # Service accounts never connect or log in through a provider (#44).

    # Any: request.user is known authenticated here only through has_recent_authentication().
    def _require_recent_connect(self, request: Any) -> None:
        from skeleton.accounts.reauthentication import has_recent_authentication

        # SSO-only accounts get no fallback: connecting needs a recent record for this user.
        if not has_recent_authentication(request) or request.user.deleted_at:
            _deny()

    def _check_existing(
        self, request: HttpRequest, sociallogin: Any, binding: ProviderBinding, connecting: bool
    ) -> None:
        user = sociallogin.user
        if user.deleted_at or not user.is_active:
            _deny()
        stored = sociallogin.account.extra_data.get("skeleton_binding")
        if stored != binding.fingerprint:
            _deny()
        if connecting and user.pk != request.user.pk:
            _deny()

    def _check_first_login(self, request: HttpRequest, sociallogin: Any, binding: ProviderBinding) -> None:
        from skeleton.accounts.models import User

        email = normalized_email(sociallogin.user.email) if sociallogin.user.email else ""
        if email and User.all_objects.filter(email=email).exists():
            # Existing emails must log in and explicitly connect after reauthentication.
            _deny()
        if not email and (binding.protocol != "govbr" or not self.is_open_for_signup(request, sociallogin)):
            _deny()
        proof = pending_invitation(request)
        if proof is not None and email and email != proof.email:
            _deny()
        if binding.organization_slug and proof is None:
            allowed = admission_for(binding).allowed_email_domains
            from skeleton.tenancy.domains import email_domain

            if allowed and (not email or email_domain(email) not in allowed):
                _deny()  # Same neutral answer: the rule itself is never revealed (#31).

    def _minimize(self, sociallogin: Any, binding: ProviderBinding) -> None:
        # Trust only assertions already validated by the library and explicitly permitted by config.
        for address in sociallogin.email_addresses:
            address.verified = bool(address.verified and binding.trust_verified_email)
        # Never persist tokens/claims or allow an IdP to promote platform privileges.
        pending_email = (
            sociallogin.account.extra_data.get("skeleton_pending_email") if sociallogin.is_existing else None
        )
        sociallogin.account.extra_data = {"skeleton_binding": binding.fingerprint}
        if isinstance(pending_email, str):
            sociallogin.account.extra_data["skeleton_pending_email"] = pending_email
        sociallogin.user.is_staff = False if not sociallogin.is_existing else sociallogin.user.is_staff
        sociallogin.user.is_superuser = False if not sociallogin.is_existing else sociallogin.user.is_superuser
        # Protocol validation/token use has completed before this hook. Pending signup
        # must not retain credentials or arbitrary protocol state in django_session.
        sociallogin.token = None
        sociallogin.state = {
            key: sociallogin.state[key] for key in ("process", "next", "headless") if key in sociallogin.state
        }

    def _binding_target(self, binding: ProviderBinding) -> tuple[Organization, Role] | None:
        """Organization and default role of a binding, or None when it cannot admit anyone now."""
        from skeleton.access.capabilities import privileged_role
        from skeleton.access.models import Role
        from skeleton.tenancy.context import system_context
        from skeleton.tenancy.models import Organization

        organization = Organization.objects.filter(slug=binding.organization_slug, is_active=True).first()
        if organization is None:
            return None
        admission = admission_for(binding)
        with system_context(reason="sso:validated", organization_id=organization.pk):
            # The role comes from the organization's rules or the file, never from a claim.
            if admission.default_role_id is not None:
                # Chosen in the organization's admission rules by someone with access.manage (#31).
                role = Role.objects.filter(pk=admission.default_role_id).first()
            else:
                role = Role.objects.filter(code=admission.default_role_code).first()
                if role is not None and privileged_role(role):
                    role = None  # A file binding never hands out an administrative capability (#228).
            if role is None:
                return None
            return organization, role

    def _resolve_binding(self, binding: ProviderBinding) -> tuple[Organization, Role]:
        target = self._binding_target(binding)
        if target is None:
            _deny()
        return target

    def save_user(self, request: HttpRequest, sociallogin: Any, form: Any = None) -> User:
        binding = binding_for_sociallogin(sociallogin)
        with transaction.atomic():
            if not self.is_open_for_signup(request, sociallogin):
                _deny()
            proof = pending_invitation(request)
            email = form.cleaned_data.get("email") if form is not None else sociallogin.user.email
            email = normalized_email(email or "")
            from skeleton.accounts.models import User

            if not email or User.all_objects.filter(email=email).exists():
                _deny()
            if proof is not None and email != proof.email:
                _deny()
            sociallogin.user.local_password_allowed = False
            sociallogin.user.set_unusable_password()
            user = super().save_user(request, sociallogin, form=form)
            ensure_profile(user)
            invited = _accept_pending(request, user)
            if not invited and binding.organization_slug and admission_for(binding).jit_provisioning:
                # Never provision a membership from an unverified email; allauth confirmation can
                # later finish this same binding via email_confirmed without trusting external claims.
                from allauth.account.models import EmailAddress

                if EmailAddress.objects.filter(user=user, email__iexact=user.email, verified=True).exists():
                    admit_or_request_social(user, binding)
                    return user
                else:
                    sociallogin.account.extra_data = {
                        "skeleton_binding": binding.fingerprint,
                        "skeleton_pending_email": normalized_email(user.email),
                    }
                    sociallogin.account.save(update_fields=["extra_data"])
            if not invited:
                from allauth.account.models import EmailAddress

                if EmailAddress.objects.filter(user=user, email__iexact=user.email, verified=True).exists():
                    _domain_admission(user, user.email)
            return user


def admit_or_request_social(user: User, binding: ProviderBinding) -> Membership | JoinRequest | None:
    """JIT admission (#29, #31): the membership, or a pending ``sso`` request when approval is on."""
    if admission_for(binding).jit_requires_approval:
        return request_social_admission(user, binding)
    return provision_social_membership(user, binding)


def request_social_admission(user: User, binding: ProviderBinding) -> JoinRequest | None:
    from django.utils import timezone

    from skeleton.tenancy.admission import REQUEST_TTL, effective_status
    from skeleton.tenancy.context import system_context
    from skeleton.tenancy.models import JoinRequest, Membership, Organization

    organization, role = SocialAccountAdapter()._resolve_binding(binding)
    with system_context(reason="sso:validated", organization_id=organization.pk), transaction.atomic():
        Organization.objects.select_for_update(no_key=True).get(pk=organization.pk)
        if Membership.objects.filter(user=user, is_active=True).exists():
            return None
        existing = JoinRequest.objects.select_for_update().filter(user=user, status__in=JoinRequest.OPEN).first()
        if existing is not None and effective_status(existing) != JoinRequest.Status.EXPIRED:
            return existing
        if existing is not None:
            existing.status = JoinRequest.Status.EXPIRED
            existing.save(update_fields={"status"})
        record = JoinRequest(
            organization=organization,
            user=user,
            channel=JoinRequest.Channel.SSO,
            role=role,
            status=JoinRequest.Status.PENDING,
            expires_at=timezone.now() + REQUEST_TTL,
        )
        record.save()
        return record


def provision_social_membership(user: User, binding: ProviderBinding) -> Membership | None:
    """The JIT membership; ``None`` when the organization has no seat (#698): the person stays out."""
    from skeleton.access.services import provision_membership
    from skeleton.common.exceptions import QuotaLimitExceeded
    from skeleton.tenancy.context import system_context

    organization, role = SocialAccountAdapter()._resolve_binding(binding)
    with system_context(reason="sso:validated", organization_id=organization.pk):
        try:
            with transaction.atomic():
                return provision_membership(organization=organization, user=user, role=role)
        except QuotaLimitExceeded:
            security_event("membership.limit_reached", reason_code="sso", record_sysid=str(organization.pk), status=409)
            return None


class EncryptedMFAAdapter(DefaultMFAAdapter):
    def encrypt(self, text: str) -> str:
        return cipher().encrypt(text.encode()).decode()

    def decrypt(self, encrypted_text: str) -> str:
        return cipher().decrypt(encrypted_text.encode()).decode()
