"""A person creates her own organization with the packages she chooses (#715, #1039).

With ``SKELETON_ORGANIZATION_SIGNUP_ENABLED``, an authenticated person with a verified email
creates an organization at ``/organizations/new/`` and becomes its administrator. The platform's
policy of new organizations (#703) and the default storage location (#706) apply. She chooses a
base package and any add-ons offered at the signup (``signup_visible``, active); the base package
replaces the default one and the add-ons are contracted with it (#1032), so their apps are on.

With billing on (#1034, #1036, #1038) the person accepts the terms (recorded on the billing
account), may type a voucher, and the packages' prices start the subscription: free for
``SKELETON_BILLING_FREE_MONTHS`` months, so there is no invoice to pay at once; without free
months the base package and the add-ons go on one first invoice (``engine.opening_invoice``,
with the voucher's discount) and the caller opens the checkout after the commit. Every price is
the current one of each package in the account's currency (``skeleton.billing.quote`` shows the
same before); nothing the client sends decides a price, only codes checked against the packages
offered.

Everything is one transaction: a refusal anywhere (a package without a price, ``no_price``; a
voucher that is invalid, used up, expired or restricted to an organization, the neutral
``invalid_voucher`` on ``voucher``) creates nothing. Also refused: signup off, unverified email,
a service account, the per-person ceiling, the rate limit, a package not offered at the signup,
an invalid or taken identifier, or a ``required`` rule of the policy (only the platform creates).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.translation import gettext

from skeleton.tenancy.context import system_context

SIGNUP_REASON = "organization:signup"
RATE_PER_HOUR = 5


@dataclass(frozen=True)
class SignupResult:
    organization: Any
    invoice_id: Any  # The invoice to pay at once (no free months), else None.


def enabled() -> bool:
    return bool(getattr(settings, "SKELETON_ORGANIZATION_SIGNUP_ENABLED", False))


def billing_enabled() -> bool:
    return bool(getattr(settings, "SKELETON_BILLING_ENABLED", False))


def unavailable_reason() -> str | None:
    """Why the signup cannot create organizations now (shown to the platform), or ``None``."""
    from .provisioning import required_rules

    if not enabled():
        return gettext("O cadastro de organizações está desligado.")
    if required_rules():
        return gettext("Uma regra da política das organizações novas exige um valor que só a plataforma informa.")
    return None


def _offered(kind: str) -> list[Any]:
    from skeleton.system.models import AppBundle

    return list(
        AppBundle.objects.filter(kind=kind, is_active=True, signup_visible=True).order_by("position", "label", "code")
    )


def signup_bundles() -> list[Any]:
    """The base packages offered at the signup."""
    return _offered("base")


def signup_addons() -> list[Any]:
    """The add-ons offered at the signup."""
    return _offered("addon")


def chosen_addons(codes: Iterable[str]) -> list[Any]:
    """The offered add-ons of ``codes``, in the page's order; a repeated or unknown code is refused on ``addons``."""
    codes = list(codes)
    offered = {item.code: item for item in signup_addons()}
    if len(set(codes)) != len(codes) or any(not isinstance(code, str) or code not in offered for code in codes):
        raise ValidationError({"addons": gettext("Escolha add-ons oferecidos.")})
    return [item for item in offered.values() if item.code in codes]


def remaining(user: Any) -> int:
    """How many more organizations the person may create by the signup."""
    from .models import OrganizationSignup

    ceiling = int(getattr(settings, "SKELETON_ORGANIZATION_SIGNUP_MAX_PER_PERSON", 1) or 0)
    return max(ceiling - OrganizationSignup.objects.filter(signup_user=user).count(), 0)


def eligible(user: Any) -> bool:
    from .admission import has_verified_email

    return bool(
        enabled()
        and getattr(user, "is_authenticated", False)
        and getattr(user, "account_type", "human") == "human"
        and has_verified_email(user)
        and remaining(user) > 0
    )


def signup_organization(
    *,
    user: Any,
    name: str,
    slug: str,
    bundle_code: str,
    addon_codes: Iterable[str] = (),
    voucher_code: str = "",
    accept_terms: bool = False,
) -> SignupResult:
    """Create the person's organization with the chosen packages; see the module docstring."""
    from skeleton.common.ratelimit import hit

    from .admission import has_verified_email
    from .models import OrganizationSignup
    from .services import create_organization

    if not enabled():
        raise PermissionDenied(gettext("O cadastro de organizações está desligado."))
    if not getattr(user, "is_authenticated", False) or getattr(user, "account_type", "human") != "human":
        raise PermissionDenied(gettext("Só uma pessoa cria uma organização pelo cadastro."))
    if not has_verified_email(user):
        raise PermissionDenied(gettext("Confirme o seu email antes de criar uma organização."))
    if not hit(f"organization-signup:{user.pk}", limit=RATE_PER_HOUR, window_s=3600).allowed:
        raise ValidationError(gettext("Muitas tentativas. Tente de novo mais tarde."), code="rate_limited")
    if unavailable_reason() is not None:
        raise ValidationError(gettext("O cadastro de organizações está indisponível."), code="signup_unavailable")
    bundle = next((item for item in signup_bundles() if item.code == bundle_code), None)
    if bundle is None:
        raise ValidationError({"bundle": gettext("Escolha um dos pacotes oferecidos.")})
    addons = chosen_addons(addon_codes)
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 200:
        raise ValidationError({"name": gettext("Informe o nome (até 200 caracteres).")})
    voucher_code = str(voucher_code or "").strip()
    billing = billing_enabled()
    if billing and not accept_terms:
        raise ValidationError({"accept_terms": gettext("Aceite os termos para contratar.")})
    if voucher_code and not billing:
        raise ValidationError({"voucher": ValidationError(gettext("Voucher inválido."), code="invalid_voucher")})
    from skeleton.accounts.models import User

    with transaction.atomic(), system_context(reason=SIGNUP_REASON):
        # Lock order: User before Organization (coherent with account lifecycle services).
        User.all_objects.select_for_update().get(pk=user.pk)
        if remaining(user) <= 0:
            raise ValidationError(gettext("Você já criou o número máximo de organizações."), code="signup_ceiling")
        from skeleton.system.product_packages import skip_default_package

        with skip_default_package():  # The chosen package, not the default one.
            organization = create_organization(owner=user, slug=slug, name=name.strip(), settings={})
        OrganizationSignup(signup_organization=organization, signup_user=user, bundle_code=bundle.code).save()
        with system_context(reason=SIGNUP_REASON, organization_id=organization.pk):
            invoice_id = _contract(organization, bundle, addons, voucher_code=voucher_code, user=user)
    return SignupResult(organization, invoice_id)


def _contract(organization: Any, bundle: Any, addons: list[Any], *, voucher_code: str, user: Any) -> Any:
    """The packages, the voucher and the terms, in the organization's context.

    Returns the open invoice to pay at once (only with billing on and without free months), else ``None``.
    """
    if not billing_enabled():
        _packages(organization, bundle, addons)
        return None
    from skeleton.billing import engine
    from skeleton.billing.models import Invoice

    with engine.opening_invoice():
        _packages(organization, bundle, addons)
        if voucher_code:
            _redeem(voucher_code, user)
        engine.accept_terms()
    invoice = Invoice.objects.filter(status=Invoice.Status.OPEN).order_by("-issued_at").first()
    return invoice.pk if invoice is not None else None


def _packages(organization: Any, bundle: Any, addons: list[Any]) -> None:
    from skeleton.system.product_packages import add_addon, change_base

    change_base(organization, bundle)
    for addon in addons:
        try:
            add_addon(organization, addon)
        except ValidationError as refused:
            # The policy answers on ``bundle`` (``no_price``); here the field is the add-ons'.
            if hasattr(refused, "error_dict") and "bundle" in refused.error_dict:
                raise ValidationError({"addons": refused.error_dict["bundle"]}) from None
            raise


def _redeem(code: str, user: Any) -> None:
    """Redeem the voucher for the new subscription; a refusal answers on ``voucher`` and undoes everything."""
    from skeleton.billing import vouchers

    try:
        vouchers.redeem(code, user=user)
    except ValidationError as refused:
        if hasattr(refused, "error_dict"):
            raise ValidationError(
                {"voucher": [item for items in refused.error_dict.values() for item in items]}
            ) from None
        raise ValidationError({"voucher": refused.error_list}) from None
