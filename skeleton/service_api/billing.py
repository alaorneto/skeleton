"""Billing of the organization (#404): rights and quotas for apps, the account for its surfaces.

Apps read their organization's standing (``access_state``, ``entitlement``,
``storage_allowance``) and check their own plan limits (``check_quota``). The billing pages and
API of the core use the rest, which needs the ``billing.view`` or ``billing.manage`` capability.
The service stays usable while the organization's access is limited (``access_exempt``): it is
how the account is settled.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.core.exceptions import ValidationError

from .base import ServiceAPI, service_method
from .dto import Page, as_utc, paginate
from .errors import Conflict, Forbidden, InvalidInput, NotFound

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from django.contrib.auth.base_user import AbstractBaseUser


def register_quota_metric(code: str, counter: Callable[[Any], int]) -> None:
    """Declare a state metric a price can limit, from the ``ready()`` of an app (#542).

    ``code`` is ``<app_label>.<name>``; ``counter(organization_id)`` returns the current quantity.
    A thin public surface over the billing's registry: apps never import ``skeleton.billing``.
    """
    from skeleton.billing.quota import register_quota_metric as register

    register(code, counter)


@dataclass(frozen=True, slots=True)
class AccessState:
    level: str  # active, past_due, restricted or suspended.
    since: datetime | None


@dataclass(frozen=True, slots=True)
class StorageAllowance:
    quota_bytes: int | None  # None: unlimited.
    used_bytes: int
    overage: str  # block or bill.


@dataclass(frozen=True, slots=True)
class SubscriptionItemSummary:
    sysid: UUID
    product: str
    kind: str
    app_label: str
    quantity: int
    unit_amount: int
    status: str
    ends_at: datetime | None
    trial_end: datetime | None


@dataclass(frozen=True, slots=True)
class SubscriptionSummary:
    sysid: UUID
    status: str
    currency: str
    interval: str
    interval_count: int
    current_period_start: datetime
    current_period_end: datetime
    trial_end: datetime | None
    cancel_at_period_end: bool
    scheduled_price: UUID | None
    items: tuple[SubscriptionItemSummary, ...]


@dataclass(frozen=True, slots=True)
class InvoiceSummary:
    sysid: UUID
    number: str
    status: str
    currency: str
    total: int
    amount_paid: int
    issued_at: datetime
    due_at: datetime
    paid_at: datetime | None


@dataclass(frozen=True, slots=True)
class PriceOffer:
    sysid: UUID
    product: str
    product_code: str
    kind: str
    app_label: str
    currency: str
    unit_amount: int
    interval: str
    interval_count: int
    trial_days: int
    included_storage_bytes: int


@dataclass(frozen=True, slots=True)
class CheckoutLink:
    url: str


def _require(actor: AbstractBaseUser, capability: str) -> None:
    from skeleton.access.capabilities import has_capability

    if not has_capability(actor, capability):  # type: ignore[arg-type]
        raise NotFound()


def _view(actor: AbstractBaseUser) -> None:
    from skeleton.access.capabilities import BILLING_VIEW

    _require(actor, BILLING_VIEW)


def _manage(actor: AbstractBaseUser) -> None:
    from skeleton.access.capabilities import BILLING_MANAGE

    _require(actor, BILLING_MANAGE)


def _invalid(error: ValidationError) -> InvalidInput:
    return InvalidInput(error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages})


def _summary(subscription: object) -> SubscriptionSummary:
    from skeleton.billing import engine

    items = engine.live_items(subscription, now=engine.clock(), statuses=("active", "pending"))
    return SubscriptionSummary(
        sysid=subscription.pk,  # type: ignore[attr-defined]
        status=subscription.status,  # type: ignore[attr-defined]
        currency=subscription.currency,  # type: ignore[attr-defined]
        interval=subscription.interval,  # type: ignore[attr-defined]
        interval_count=subscription.interval_count,  # type: ignore[attr-defined]
        current_period_start=as_utc(subscription.current_period_start),  # type: ignore[attr-defined]
        current_period_end=as_utc(subscription.current_period_end),  # type: ignore[attr-defined]
        trial_end=as_utc(subscription.trial_end) if subscription.trial_end else None,  # type: ignore[attr-defined]
        cancel_at_period_end=subscription.cancel_at_period_end,  # type: ignore[attr-defined]
        scheduled_price=subscription.scheduled_price_id,  # type: ignore[attr-defined]
        items=tuple(
            SubscriptionItemSummary(
                sysid=item.pk,
                product=item.price.product.name,
                kind=item.price.product.kind,
                app_label=item.app_label,
                quantity=item.quantity,
                unit_amount=item.price.unit_amount,
                status=item.status,
                ends_at=as_utc(item.ends_at) if item.ends_at else None,
                trial_end=as_utc(item.trial_end) if item.trial_end else None,
            )
            for item in items
        ),
    )


def _invoice(invoice: object) -> InvoiceSummary:
    return InvoiceSummary(
        sysid=invoice.pk,  # type: ignore[attr-defined]
        number=invoice.number,  # type: ignore[attr-defined]
        status=invoice.status,  # type: ignore[attr-defined]
        currency=invoice.currency,  # type: ignore[attr-defined]
        total=invoice.total,  # type: ignore[attr-defined]
        amount_paid=invoice.amount_paid,  # type: ignore[attr-defined]
        issued_at=as_utc(invoice.issued_at),  # type: ignore[attr-defined]
        due_at=as_utc(invoice.due_at),  # type: ignore[attr-defined]
        paid_at=as_utc(invoice.paid_at) if invoice.paid_at else None,  # type: ignore[attr-defined]
    )


def _offered() -> Any:
    """Current prices of the packages offered to organizations (live, active, ``signup_visible``)."""
    from skeleton.billing.models import Price

    return Price.objects.select_related("product", "product__bundle").filter(
        is_active=True,
        product__is_public=True,
        product__deleted_at__isnull=True,
        product__bundle__isnull=False,
        product__bundle__deleted_at__isnull=True,
        product__bundle__is_active=True,
        product__bundle__signup_visible=True,
    )


def _price(price_id: UUID) -> object:
    price = _offered().filter(pk=price_id).first()
    if price is None:
        raise NotFound()
    return price


class BillingService(ServiceAPI):
    """The organization's billing: standing and quotas for apps, the account for its pages."""

    access_exempt = True

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def access_state(self, *, actor: AbstractBaseUser | None) -> AccessState:
        """How far the organization's access goes, from its billing standing.

        Autorização: qualquer membro (e infraestrutura em ``system_context``).
        Erros: nenhum além do contrato.
        Efeitos: nenhum.
        """
        from skeleton.billing import engine
        from skeleton.common.entitlements import organization_access
        from skeleton.tenancy.context import current_context

        level = organization_access(current_context().organization_id)  # type: ignore[arg-type]
        account = engine.account()
        since = as_utc(account.access_state_since) if account is not None and level.value != "active" else None
        return AccessState(level=level.value, since=since)

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def entitlement(self, *, actor: AbstractBaseUser | None, app_label: str) -> bool:
        """Whether the organization may use ``app_label`` (an app without a price always may).

        Autorização: qualquer membro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from skeleton.common.entitlements import entitled_apps
        from skeleton.tenancy.context import current_context

        return entitled_apps(current_context().organization_id, [app_label])[app_label]  # type: ignore[arg-type]

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def storage_allowance(self, *, actor: AbstractBaseUser | None) -> StorageAllowance:
        """The storage quota in force and the bytes in use.

        Autorização: qualquer membro.
        Erros: nenhum.
        Efeitos: nenhum.
        """
        from skeleton.files.quota import quota_for, usage_for
        from skeleton.tenancy.context import current_context

        organization_id = current_context().organization_id
        quota, _ = quota_for(organization_id)
        # The packages' allowance blocks above it; the MB above it are billed in #1037.
        return StorageAllowance(
            quota_bytes=quota,
            used_bytes=int(usage_for(organization_id).bytes_used),
            overage="block",
        )

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def check_quota(self, *, actor: AbstractBaseUser | None, metric: str, increment: int = 1) -> None:
        """Refuse ``increment`` more of ``metric`` above the organization's limit (plan, apps, instance default).

        Autorização: qualquer membro.
        Erros: ``Conflict("quota_exceeded")`` acima do limite;
        ``InvalidInput`` para métrica não registrada.
        Efeitos: nenhum.
        """
        from skeleton.billing.quota import check_quota
        from skeleton.common.exceptions import QuotaLimitExceeded

        if type(increment) is not int:
            raise InvalidInput({"increment": ("Use um inteiro.",)})
        try:
            check_quota(metric, increment=increment)
        except QuotaLimitExceeded:
            raise Conflict("quota_exceeded") from None
        except ValueError:
            raise InvalidInput({"metric": ("Métrica não registrada.",)}) from None

    @service_method(read_only=True, since="0.1.0")
    def subscription(self, *, actor: AbstractBaseUser) -> SubscriptionSummary | None:
        """The current subscription and its live items.

        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        from skeleton.billing import engine

        _view(actor)
        subscription = engine.current_subscription()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=True, since="0.1.0")
    def list_invoices(
        self, *, actor: AbstractBaseUser, page_size: int = 20, cursor: str | None = None
    ) -> Page[InvoiceSummary]:
        """The organization's invoices, newest first.

        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        from skeleton.billing.models import Invoice

        _view(actor)
        queryset = Invoice.objects.order_by("-number")
        return paginate(queryset, convert=_invoice, page_size=page_size, cursor=cursor, key=("-number",))

    @service_method(read_only=True, since="0.1.0")
    def offers(self, *, actor: AbstractBaseUser) -> tuple[PriceOffer, ...]:
        """Current prices of the packages offered (``signup_visible``) in the organization's currency and cycle.

        Autorização: capacidade ``billing.view``.
        Erros: ``NotFound`` sem a capacidade.
        Efeitos: nenhum.
        """
        from skeleton.billing import engine

        _view(actor)
        account = engine.account()
        currency = account.currency if account is not None else engine.default_currency()
        prices = _offered().filter(currency=currency)
        subscription = engine.current_subscription()
        if subscription is not None:
            prices = prices.filter(interval=subscription.interval, interval_count=subscription.interval_count)
        return tuple(
            PriceOffer(
                sysid=price.pk,
                product=price.product.name,
                product_code=price.product.code,
                kind=price.product.kind,
                app_label=price.product.app_label,
                currency=price.currency,
                unit_amount=price.unit_amount,
                interval=price.interval,
                interval_count=price.interval_count,
                # Kept until the billing API changes (#1040): the free months replace trial days.
                trial_days=0,
                included_storage_bytes=price.product.bundle.included_storage_bytes or 0,
            )
            for price in prices.order_by("product__kind", "unit_amount", "sysid")
        )

    @service_method(read_only=False, since="0.1.0")
    def contract(self, *, actor: AbstractBaseUser, price_id: UUID, terms_version: str = "") -> SubscriptionSummary:
        """Contract the package of ``price_id``: a base package replaces the current one, an add-on is added.

        Autorização: capacidade ``billing.manage``.
        Erros: ``NotFound`` (preço inexistente ou
        não oferecido); ``InvalidInput`` (moeda ou ciclo diferentes, add-on já contratado,
        pacote sem preço na moeda); ``Conflict`` (organização em modo restrito).
        Efeitos: a troca de pacotes, sem fatura avulsa: um add-on ou um pacote base de preço
        maior ou igual vale na hora e a próxima fatura cobra o proporcional; um pacote base mais
        barato vale no fim do período. As apps seguem os pacotes.
        """
        from skeleton.billing import engine
        from skeleton.common.entitlements import AccessLevel, organization_access
        from skeleton.system.product_packages import add_addon, change_base
        from skeleton.tenancy.context import current_context
        from skeleton.tenancy.models import Organization

        _manage(actor)
        price = _price(price_id)
        organization_id = current_context().organization_id
        if organization_access(organization_id) in (  # type: ignore[arg-type]
            AccessLevel.RESTRICTED,
            AccessLevel.SUSPENDED,
        ):
            raise Conflict("organization_restricted")
        bundle = price.product.bundle  # type: ignore[attr-defined]
        try:
            organization = Organization.objects.get(pk=organization_id)
            if price.product.kind == "base_plan":  # type: ignore[attr-defined]
                change_base(organization, bundle, now=engine.clock())
            else:
                add_addon(organization, bundle, now=engine.clock())
        except ValidationError as error:
            raise _invalid(error) from None
        if terms_version:
            self._accept_terms(terms_version)
        return _summary(engine.current_subscription())

    def _accept_terms(self, version: str) -> None:
        from skeleton.billing import engine

        account = engine.account(lock=True)
        if account is not None and account.terms_version_accepted != version[:32]:
            account.terms_version_accepted = version[:32]
            account.terms_accepted_at = engine.clock()
            account.save(update_fields={"terms_version_accepted", "terms_accepted_at"})

    @service_method(read_only=False, since="0.1.0")
    def remove_item(self, *, actor: AbstractBaseUser, item_id: UUID) -> SubscriptionSummary | None:
        """Remove an add-on: its package and its item leave at the end of the period (at once while free).

        Autorização: ``billing.manage``.
        Erros: ``NotFound``; ``InvalidInput`` para o pacote base.
        Efeitos: as apps que nenhum outro pacote traz deixam de ter direito.
        """
        from skeleton.billing import engine
        from skeleton.billing.models import SubscriptionItem
        from skeleton.system.product_packages import remove_addon
        from skeleton.tenancy.context import current_context
        from skeleton.tenancy.models import Organization

        _manage(actor)
        item = SubscriptionItem.objects.select_related("price__product__bundle").filter(pk=item_id).first()
        if item is None:
            raise NotFound()
        bundle = item.price.product.bundle
        try:
            if bundle is not None and bundle.kind == "addon":
                organization = Organization.objects.get(pk=current_context().organization_id)
                remove_addon(organization, bundle, now=engine.clock())
            else:
                engine.remove_item(item)  # The base package (refused) or an item of the old catalog.
        except ValidationError as error:
            raise _invalid(error) from None
        subscription = engine.current_subscription()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=False, since="0.1.0")
    def cancel(self, *, actor: AbstractBaseUser, at_period_end: bool = True) -> SubscriptionSummary | None:
        """Cancel at the period end (at once during a trial); ``resume`` undoes it before the end.

        Autorização: ``billing.manage``.
        Erros: ``InvalidInput`` sem assinatura.
        Efeitos: nenhum dado apagado.
        """
        from skeleton.billing import engine

        _manage(actor)
        try:
            engine.cancel(at_period_end=at_period_end)
        except ValidationError as error:
            raise _invalid(error) from None
        subscription = engine.current_subscription()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=False, since="0.1.0")
    def resume(self, *, actor: AbstractBaseUser) -> SubscriptionSummary | None:
        """Undo a cancellation scheduled for the period end.

        Autorização: ``billing.manage``.
        Erros: nenhum.
        Efeitos: a renovação volta a acontecer.
        """
        from skeleton.billing import engine

        _manage(actor)
        subscription = engine.resume()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=False, since="0.1.0")
    def redeem_voucher(self, *, actor: AbstractBaseUser, code: str) -> SubscriptionSummary | None:
        """Redeem a voucher code for the subscription.

        Autorização: ``billing.manage``.
        Erros: ``InvalidInput`` (``invalid_voucher``,
        ``already_redeemed``, ``too_many_attempts``, ``no_subscription``).
        Efeitos: desconto nas próximas renovações ou trial estendido.
        """
        from skeleton.billing import engine, vouchers

        _manage(actor)
        try:
            vouchers.redeem(code, user=actor)
        except ValidationError as error:
            raise _invalid(error) from None
        subscription = engine.current_subscription()
        return _summary(subscription) if subscription is not None else None

    @service_method(read_only=False, since="0.1.0")
    def update_account(
        self,
        *,
        actor: AbstractBaseUser,
        legal_name: str,
        billing_email: str,
        tax_id: str,
        country: str,
    ) -> None:
        """Who pays: legal name, billing email, tax id and country.

        Autorização: ``billing.manage``.
        Erros: ``InvalidInput``.
        Efeitos: o provedor recebe os
        dados no próximo checkout.
        """
        from skeleton.billing import engine

        _manage(actor)
        account = engine.ensure_account()
        account = engine.account(lock=True)
        account.legal_name = legal_name.strip()[:200]
        account.billing_email = billing_email.strip()[:254]
        account.tax_id = tax_id.strip()[:32]
        account.country = country.strip().upper()[:2]
        try:
            account.save(update_fields={"legal_name", "billing_email", "tax_id", "country"})
        except ValidationError as error:
            raise _invalid(error) from None

    @service_method(read_only=False, since="0.1.0")
    def checkout(self, *, actor: AbstractBaseUser, invoice_id: UUID, return_url: str) -> CheckoutLink:
        """A hosted payment page for one open invoice of the organization.

        Autorização: ``billing.manage``.
        Erros: ``NotFound`` (fatura inexistente ou de outra
        organização); ``InvalidInput`` (fatura não aberta, ``return_url`` fora dos hosts
        permitidos, sem provedor).
        Efeitos: o provedor
        cria a página; o pagamento chega por webhook.
        """
        from skeleton.billing import payments
        from skeleton.billing.models import Invoice
        from skeleton.tenancy.context import current_context

        _manage(actor)
        _validate_return_url(return_url, organization_id=current_context().organization_id)
        invoice = Invoice.objects.filter(pk=invoice_id).select_related("account").first()
        if invoice is None:
            raise NotFound()
        try:
            attempt = payments.create_checkout(invoice, return_url=return_url)
        except ValidationError as error:
            raise _invalid(error) from None
        if not attempt.url:
            raise Forbidden()
        return CheckoutLink(url=attempt.url)

    # ------------------------------------------------------------------ usage meters (#523)

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def record_usage(
        self,
        *,
        actor: AbstractBaseUser | None,
        meter: str,
        idempotency_key: str,
        quantity: int = 1,
        occurred_at: datetime | None = None,
    ) -> UsageReceipt:
        """Count ``quantity`` of a usage meter in the current period.

        Use the business record's identifier as ``idempotency_key`` (never a phone, email or
        name), in the same transaction that enqueues the external effect.
        Autorização: qualquer membro, ou ``system_context``; a app do prefixo do medidor ativa.
        Erros: ``Conflict("quota_exceeded")`` acima do limite; ``Conflict("usage_voided")`` para
        chave anulada; ``Unavailable`` com a app desativada; ``InvalidInput``.
        Efeitos: grava o consumo e o contador na transação do chamador; cobrança desligada ou sem
        assinatura não grava nada (``metered=False``); a mesma chave devolve o primeiro recibo.
        """
        from skeleton.billing import usage

        _meter_app(meter)
        return _usage_call(
            lambda: _receipt(
                usage.record(meter, quantity=quantity, idempotency_key=idempotency_key, now=_moment(occurred_at))
            )
        )

    @service_method(read_only=False, since="0.1.0", allow_system=True)
    def void_usage(self, *, actor: AbstractBaseUser | None, meter: str, idempotency_key: str) -> UsageReceipt:
        """Give back a consumption of the open period (the effect failed for good after it was counted).

        Autorização: qualquer membro, ou ``system_context``; a app do prefixo do medidor ativa.
        Erros: ``NotFound`` para chave desconhecida; ``Conflict("usage_period_closed")`` para
        consumo de período fechado; ``Unavailable``; ``InvalidInput``.
        Efeitos: marca o consumo como anulado e devolve a unidade; anular de novo não muda nada.
        """
        from skeleton.billing import usage

        _meter_app(meter)
        return _usage_call(lambda: _receipt(usage.void(meter, idempotency_key=idempotency_key)))

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def check_usage(self, *, actor: AbstractBaseUser | None, meter: str, quantity: int = 1) -> UsageStatus:
        """Whether ``quantity`` more of a meter fits in the period, without recording it.

        Autorização: qualquer membro, ou ``system_context``; a app do prefixo do medidor ativa.
        Erros: ``Conflict("quota_exceeded")`` quando não cabe; ``Unavailable``; ``InvalidInput``.
        Efeitos: nenhum.
        """
        from skeleton.billing import usage

        _meter_app(meter)
        return _usage_call(lambda: _status(usage.check(meter, quantity=quantity)))

    @service_method(read_only=True, since="0.1.0", allow_system=True)
    def usage(self, *, actor: AbstractBaseUser | None) -> tuple[UsageStatus, ...]:
        """The period's use of every registered meter of an active app.

        Autorização: qualquer membro, ou ``system_context``.
        Erros: nenhum além do contrato do contexto.
        Efeitos: nenhum.
        """
        from skeleton.billing import usage

        return tuple(
            _status(usage.status(meter.code))
            for meter in usage.registered_usage_meters()
            if _app_enabled(meter.app_label)
        )


def register_usage_meter(code: str, *, label: object, unit_label: object) -> None:
    """Declare a usage meter from the ``ready()`` of an app (#522): ``code`` is ``<app_label>.<name>``.

    A meter counts what is spent within a billing period (messages sent, documents signed); prices
    give it an allowance and say whether the excess is blocked or billed. A thin public surface over
    the billing's registry: apps never import ``skeleton.billing``. ``ValueError`` for a code without
    the app prefix, already a quota metric, or registered with other labels.
    """
    from skeleton.billing.usage import register_usage_meter as register

    register(code, label=label, unit_label=unit_label)


def registered_usage_meters() -> tuple[tuple[str, str, str], ...]:
    """``(code, label, unit label)`` of every registered usage meter, by code (#522)."""
    from skeleton.billing.usage import registered_usage_meters as meters

    return tuple((meter.code, str(meter.label), str(meter.unit_label)) for meter in meters())


@dataclass(frozen=True, slots=True)
class UsageReceipt:
    """The outcome of recording or voiding a consumption (#523); ``limit`` ``None`` is no limit."""

    meter: str
    metered: bool  # False: billing off or no subscription, nothing recorded.
    created: bool  # False: the key was already recorded (or this was a void).
    used: int
    included: int
    limit: int | None
    overage: str  # block, bill or unlimited.


@dataclass(frozen=True, slots=True)
class UsageStatus:
    """A meter in the period a consumption now goes to (#523)."""

    meter: str
    label: str
    unit_label: str
    used: int
    included: int
    limit: int | None
    overage: str
    period_start: datetime | None
    period_end: datetime | None


def _receipt(receipt: Any) -> UsageReceipt:
    return UsageReceipt(
        receipt.meter,
        receipt.metered,
        receipt.created,
        receipt.used,
        receipt.included,
        receipt.limit,
        receipt.overage,
    )


def _status(found: Any) -> UsageStatus:
    from skeleton.billing.usage import get_meter

    meter = get_meter(found.meter)
    return UsageStatus(
        meter.code,
        str(meter.label),
        str(meter.unit_label),
        found.used,
        found.included,
        found.limit,
        found.overage,
        found.period_start,
        found.period_end,
    )


def _moment(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise InvalidInput({"occurred_at": ("Use uma data e hora com fuso.",)})
    return value


def _app_enabled(app_label: str) -> bool:
    from django.core.exceptions import PermissionDenied

    from skeleton.system.applications import require_application_enabled

    try:
        require_application_enabled(app_label)
    except PermissionDenied:
        return False
    return True


def _meter_app(meter: object) -> None:
    """The app of the meter's prefix must be enabled in the organization; unknown meters are ``InvalidInput``."""
    from skeleton.billing.usage import is_meter

    from .errors import Unavailable

    if not isinstance(meter, str) or not is_meter(meter):
        raise InvalidInput({"meter": ("Medidor não registrado.",)})
    if not _app_enabled(meter.split(".", 1)[0]):
        raise Unavailable()


def _allowed_return_hosts(organization_id: UUID | None) -> set[str]:
    from urllib.parse import urlsplit

    from django.conf import settings

    from skeleton.tenancy import site as org_site
    from skeleton.tenancy.site_domains import custom_hosts

    hosts: set[str] = set()
    public = (getattr(settings, "SKELETON_PUBLIC_URL", "") or "").strip()
    public_port = None
    if public:
        parsed = urlsplit(public)
        if parsed.netloc:
            hosts.add(parsed.netloc.lower())
        if parsed.hostname:
            hosts.add(parsed.hostname.lower())
        try:
            public_port = parsed.port
        except ValueError:
            public_port = None
    raw_allowed = getattr(settings, "ALLOWED_HOSTS", ())
    static_hosts = (
        list.__iter__(raw_allowed) if isinstance(raw_allowed, org_site.SiteAllowedHosts) else iter(raw_allowed)
    )
    for host in static_hosts:
        if isinstance(host, str) and host and host != "*" and not host.startswith(".") and "*" not in host:
            hosts.add(host.lower())
    if organization_id is not None:
        base = org_site.base_domain()
        site = org_site.site_of(organization_id)
        if site is not None and base:
            origin = org_site.organization_origin(site.slug)
            if origin:
                parsed = urlsplit(origin)
                if parsed.netloc:
                    hosts.add(parsed.netloc.lower())
                if parsed.hostname:
                    hosts.add(parsed.hostname.lower())
        for domain, owner_org_id in custom_hosts().items():
            if owner_org_id == organization_id and domain:
                lowered = domain.lower()
                hosts.add(lowered)
                if public_port:
                    hosts.add(f"{lowered}:{public_port}")
    return hosts


def _validate_return_url(return_url: str, *, organization_id: UUID | None) -> None:
    from django.conf import settings
    from django.utils.http import url_has_allowed_host_and_scheme

    from skeleton.common.links import absolute_url_parts

    parts = absolute_url_parts(return_url)
    if parts is None or parts.scheme not in ("https", "http"):
        raise InvalidInput({"return_url": ("Use uma URL absoluta de um host permitido.",)})
    allowed = _allowed_return_hosts(organization_id)
    if not url_has_allowed_host_and_scheme(return_url, allowed_hosts=allowed, require_https=not settings.DEBUG):
        raise InvalidInput({"return_url": ("Use uma URL absoluta de um host permitido.",)})


def _usage_call(function: Callable[[], Any]) -> Any:
    from skeleton.billing import usage
    from skeleton.common.exceptions import QuotaLimitExceeded

    try:
        return function()
    except QuotaLimitExceeded:
        raise Conflict("quota_exceeded") from None
    except usage.UsageVoided:
        raise Conflict("usage_voided") from None
    except usage.UsagePeriodClosed:
        raise Conflict("usage_period_closed") from None
    except usage.UsageNotFound:
        raise NotFound() from None
    except ValidationError as error:
        raise InvalidInput(
            error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages}
        ) from None
