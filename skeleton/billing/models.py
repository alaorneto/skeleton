"""Catalog, billing accounts, subscriptions and the invoice ledger (#394).

The catalog (products and prices) is global and written by the platform. Everything an
organization owns (its billing account, subscription, invoices and payments) is an
``OrganizationRecord`` written only by the billing services. Amounts are integers of the
currency's minor unit (``skeleton.billing.money``).
"""

import re

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from skeleton.common.crypto import EncryptedTextField
from skeleton.common.exceptions import ImmutableRecord
from skeleton.common.models import OperationalRecord, OrganizationRecord, SystemRecord
from skeleton.common.money import validate_currency

# A product code is its package code (#1034), which may start with a digit.
_CODE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
_APP_LABEL = re.compile(r"[a-z][a-z0-9_]*\Z")
CURRENCY = Q(currency__regex=r"^[A-Z]{3}$")


class Interval(models.TextChoices):
    MONTH = "month", gettext_lazy("Mês")
    YEAR = "year", gettext_lazy("Ano")


class Product(SystemRecord):
    """What the platform sells: the price side of a package (#1034), a base package or an add-on.

    ``bundle`` is the package (``sk_system.AppBundle``) the product prices, one live product per
    package, written by ``skeleton.billing.packages.ensure_product``. The kinds ``app``,
    ``storage_pack`` and ``usage_pack`` (and products without a package) are history of the
    catalog before #1034: their rows stay, none can be created.
    """

    class Kind(models.TextChoices):
        BASE_PLAN = "base_plan", gettext_lazy("Pacote base")
        ADDON = "addon", gettext_lazy("Add-on")
        # History only (#1034): rows written before the packages, never created again.
        APP = "app", gettext_lazy("App")
        STORAGE_PACK = "storage_pack", gettext_lazy("Pacote de armazenamento")
        USAGE_PACK = "usage_pack", gettext_lazy("Pacote de uso")

    code = models.CharField(max_length=64)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    # The app a historical product of kind ``app`` sold; always empty since #1034.
    app_label = models.CharField(max_length=100, blank=True, default="")
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    is_public = models.BooleanField(default=True)
    bundle = models.ForeignKey(
        "sk_system.AppBundle", on_delete=models.PROTECT, null=True, blank=True, related_name="billing_products"
    )
    immutable_fields = ("code", "kind", "app_label", "bundle_id")

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("code",),
                condition=Q(deleted_at__isnull=True),
                name="sk_billing_product_code_live",
                violation_error_code="unique",
            ),
            models.UniqueConstraint(
                fields=("bundle",),
                condition=Q(deleted_at__isnull=True, bundle__isnull=False),
                name="sk_billing_product_bundle_live",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=("base_plan", "addon", "app", "storage_pack", "usage_pack")),
                name="sk_billing_product_kind",
            ),
            models.CheckConstraint(
                condition=(Q(kind="app") & ~Q(app_label="")) | (~Q(kind="app") & Q(app_label="")),
                name="sk_billing_product_app_label",
            ),
        ]

    def clean(self):
        super().clean()
        if not _CODE.match(self.code or ""):
            raise ValidationError({"code": gettext("Use letras minúsculas, dígitos, _ ou -.")})
        if self._state.adding and self.kind not in (self.Kind.BASE_PLAN, self.Kind.ADDON):
            # The old kinds stay readable as history and are never created again (#1034).
            raise ValidationError({"kind": ValidationError(gettext("Escolha pacote base ou add-on."), code="kind")})

    def __str__(self):
        return self.code


class Price(SystemRecord):
    """One version of a product's price in a currency; its terms never change (grandfathering).

    A new version replaces the current one (``skeleton.billing.packages.set_package_price``):
    at most one active price per product and currency. ``unit_amount`` is the monthly price
    (``0``: a free package). Only a base package's price sells members above the allowance
    (``extra_member_amount``, minor unit per member) and MB above it (``extra_storage_mb_micros``,
    millionths of the minor unit per MB, 1 MB = 1_048_576 bytes); empty means it does not sell them.
    """

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="prices")
    currency = models.CharField(max_length=3)
    unit_amount = models.PositiveBigIntegerField()
    interval = models.CharField(max_length=8, choices=Interval.choices, default=Interval.MONTH)
    interval_count = models.PositiveSmallIntegerField(default=1)
    extra_member_amount = models.PositiveBigIntegerField(null=True, blank=True)
    extra_storage_mb_micros = models.PositiveBigIntegerField(null=True, blank=True)
    # {"<app_label>.<meter>": {"included": N, "overage": "block"|"bill", ...}}: see skeleton/billing/usage.py.
    usage = models.JSONField(default=dict, blank=True)
    # The only term the platform changes: an inactive price is not offered to new subscriptions.
    is_active = models.BooleanField(default=True)
    immutable_fields = (
        "product_id",
        "currency",
        "unit_amount",
        "interval",
        "interval_count",
        "extra_member_amount",
        "extra_storage_mb_micros",
        "usage",
    )

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.CheckConstraint(condition=CURRENCY, name="sk_billing_price_currency"),
            models.CheckConstraint(condition=Q(interval__in=("month", "year")), name="sk_billing_price_interval"),
            models.CheckConstraint(condition=Q(interval_count__gte=1), name="sk_billing_price_interval_count"),
            models.UniqueConstraint(
                fields=("product", "currency"),
                condition=Q(is_active=True, deleted_at__isnull=True),
                name="sk_billing_price_current",
                violation_error_code="unique",
            ),
        ]

    def clean(self):
        super().clean()
        try:
            validate_currency(self.currency)
        except ValidationError as exc:
            raise ValidationError({"currency": exc.messages}) from None
        kind = Product.all_objects.filter(pk=self.product_id).values_list("kind", flat=True).first()
        if kind != Product.Kind.BASE_PLAN and (
            self.extra_member_amount is not None or self.extra_storage_mb_micros is not None
        ):
            message = gettext("Só o pacote base tem preço adicional.")
            raise ValidationError({"extra_member_amount": ValidationError(message, code="addon_extra")})
        if self._state.adding:  # The terms never change, so they are validated once.
            from .usage import validate_usage

            validate_usage(self.usage, product_kind=kind)

    def __str__(self):
        return f"{self.product_id} {self.unit_amount} {self.currency}/{self.interval}"


class InvoiceCounter(SystemRecord):
    """Last invoice number of a year, platform wide: invoices are issued by the platform."""

    year = models.PositiveSmallIntegerField()
    last_value = models.PositiveBigIntegerField(default=0)
    immutable_fields = ("year",)

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("year",),
                condition=Q(deleted_at__isnull=True),
                name="sk_billing_invoicecounter_year_live",
                violation_error_code="unique",
            ),
        ]

    def __str__(self):
        return f"{self.year}: {self.last_value}"


BILLING_KEYS = "BILLING_ENCRYPTION_KEYS"


class ProviderAccount(SystemRecord):
    """The platform's credentials at one payment provider (#400); secrets encrypted, never shown."""

    class Mode(models.TextChoices):
        TEST = "test", gettext_lazy("Teste")
        LIVE = "live", gettext_lazy("Produção")

    provider = models.CharField(max_length=32)
    label = models.CharField(max_length=100)
    mode = models.CharField(max_length=4, choices=Mode.choices, default=Mode.TEST)
    api_key = EncryptedTextField(keyring=BILLING_KEYS, blank=True, default="")
    webhook_secret = EncryptedTextField(keyring=BILLING_KEYS, blank=True, default="")
    # Currencies this account collects (empty: any) and the default account of the platform.
    currencies = models.JSONField(default=list, blank=True)
    is_default = models.BooleanField(default=False)
    enabled = models.BooleanField(default=True)
    immutable_fields = ("provider",)

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("is_default",),
                condition=Q(is_default=True, deleted_at__isnull=True),
                name="sk_billing_provider_default",
                violation_error_code="unique",
            ),
            models.CheckConstraint(condition=Q(mode__in=("test", "live")), name="sk_billing_provider_mode"),
        ]

    def clean(self):
        super().clean()
        if not _APP_LABEL.match(self.provider or ""):
            raise ValidationError({"provider": gettext("Provedor desconhecido.")})
        codes = self.currencies
        if not isinstance(codes, list) or not all(isinstance(code, str) for code in codes):
            raise ValidationError({"currencies": gettext("Use uma lista de moedas.")})
        for code in codes:
            try:
                validate_currency(code)
            except ValidationError as exc:
                raise ValidationError({"currencies": exc.messages}) from None
        from .providers.base import _providers

        provider = _providers.get(self.provider)
        accepted = provider.currencies(self) if provider is not None else None
        if accepted is not None:
            # An account of a provider that collects only some currencies says so (Asaas: BRL, #403).
            if not codes:
                self.currencies = codes = sorted(accepted)
            if set(codes) - set(accepted):
                raise ValidationError(
                    {
                        "currencies": gettext("Moeda não aceita por este provedor: %(codes)s.")
                        % {"codes": ", ".join(sorted(set(codes) - set(accepted)))}
                    }
                )

    def set_secrets(self, *, api_key=None, webhook_secret=None):
        """Replace the secrets given; an empty or missing value keeps the current one."""
        if api_key:
            self.api_key = api_key
        if webhook_secret:
            self.webhook_secret = webhook_secret

    def secret(self, name):
        value = getattr(self, name)
        if not value:
            return ""
        return value if isinstance(value, str) else value.reveal()

    def __str__(self):
        return f"{self.provider} {self.label}"


class BillingAccount(OrganizationRecord):
    """Who pays for an organization, and how far its access goes (one per organization)."""

    class AccessState(models.TextChoices):
        ACTIVE = "active", gettext_lazy("Em dia")
        PAST_DUE = "past_due", gettext_lazy("Em atraso")
        RESTRICTED = "restricted", gettext_lazy("Somente leitura")
        SUSPENDED = "suspended", gettext_lazy("Suspensa")

    legal_name = models.CharField(max_length=200, blank=True, default="")
    billing_email = models.EmailField(blank=True, default="")
    tax_id = models.CharField(max_length=32, blank=True, default="")
    country = models.CharField(max_length=2, blank=True, default="")
    currency = models.CharField(max_length=3)
    access_state = models.CharField(max_length=16, choices=AccessState.choices, default=AccessState.ACTIVE)
    access_state_since = models.DateTimeField(default=timezone.now)
    terms_version_accepted = models.CharField(max_length=32, blank=True, default="")
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    # The provider that collects this account (#400), its customer id there and the saved method:
    # a provider token plus brand and last digits, never a card number.
    provider_account = models.ForeignKey(
        ProviderAccount, on_delete=models.PROTECT, null=True, blank=True, related_name="billing_accounts"
    )
    provider_customer_id = models.CharField(max_length=200, blank=True, default="")
    payment_method_ref = models.CharField(max_length=500, blank=True, default="")
    payment_method_label = models.CharField(max_length=100, blank=True, default="")
    # A platform extension (#399): the access level stays active until then, whatever is owed.
    access_override_until = models.DateTimeField(null=True, blank=True)
    access_override_reason = models.CharField(max_length=500, blank=True, default="")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization",),
                condition=Q(deleted_at__isnull=True),
                name="sk_billing_account_organization_live",
                violation_error_code="unique",
            ),
            models.CheckConstraint(condition=CURRENCY, name="sk_billing_account_currency"),
            models.CheckConstraint(
                condition=Q(access_state__in=("active", "past_due", "restricted", "suspended")),
                name="sk_billing_account_access_state",
            ),
        ]

    def clean(self):
        super().clean()
        try:
            validate_currency(self.currency)
        except ValidationError as exc:
            raise ValidationError({"currency": exc.messages}) from None

    def __str__(self):
        return f"{self.organization_id} {self.access_state}"


class Subscription(OrganizationRecord):
    """The organization's recurring contract; every item shares its currency and cycle."""

    class Status(models.TextChoices):
        TRIALING = "trialing", gettext_lazy("Em avaliação")
        ACTIVE = "active", gettext_lazy("Ativa")
        PAST_DUE = "past_due", gettext_lazy("Em atraso")
        CANCELED = "canceled", gettext_lazy("Cancelada")
        INCOMPLETE = "incomplete", gettext_lazy("Aguardando pagamento")

    class Collection(models.TextChoices):
        AUTO_CHARGE = "auto_charge", gettext_lazy("Cobrança automática")
        SEND_INVOICE = "send_invoice", gettext_lazy("Fatura para pagamento")

    account = models.ForeignKey(BillingAccount, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=16, choices=Status.choices)
    currency = models.CharField(max_length=3)
    interval = models.CharField(max_length=8, choices=Interval.choices, default=Interval.MONTH)
    interval_count = models.PositiveSmallIntegerField(default=1)
    current_period_start = models.DateTimeField()
    current_period_end = models.DateTimeField()
    trial_end = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    canceled_at = models.DateTimeField(null=True, blank=True)
    collection = models.CharField(max_length=16, choices=Collection.choices, default=Collection.SEND_INVOICE)
    # Day of month the paid periods start on (#396); a shorter month ends on its last day. It moves
    # when a late first payment restarts the period, or when the platform changes it (#1036), with
    # its reason: the next renewal then opens a transition period up to the new day.
    billing_anchor_day = models.PositiveSmallIntegerField(default=1)
    billing_anchor_reason = models.CharField(max_length=500, blank=True, default="")
    # The most members and bytes above the allowance the organization accepts to pay for (#1086);
    # ``None``: no cap (the excess is limited only by the platform).
    members_overage_cap = models.PositiveIntegerField(null=True, blank=True)
    storage_overage_cap_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    # Base-plan price that replaces the current one at the period end (a downgrade).
    scheduled_price = models.ForeignKey(
        Price, on_delete=models.PROTECT, null=True, blank=True, related_name="scheduled_subscriptions"
    )
    immutable_fields = ("account_id", "currency", "interval", "interval_count")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            # One live subscription per organization; a canceled one stays as history.
            models.UniqueConstraint(
                fields=("organization",),
                condition=Q(deleted_at__isnull=True) & ~Q(status="canceled"),
                name="sk_billing_subscription_current",
                violation_error_code="unique",
            ),
            models.CheckConstraint(condition=CURRENCY, name="sk_billing_subscription_currency"),
            models.CheckConstraint(
                condition=Q(status__in=("trialing", "active", "past_due", "canceled", "incomplete")),
                name="sk_billing_subscription_status",
            ),
            models.CheckConstraint(
                condition=Q(current_period_end__gt=F("current_period_start")), name="sk_billing_subscription_period"
            ),
            models.CheckConstraint(
                condition=Q(status="canceled", canceled_at__isnull=False) | (~Q(status="canceled")),
                name="sk_billing_subscription_canceled_at",
            ),
            models.CheckConstraint(
                condition=Q(collection__in=("auto_charge", "send_invoice")), name="sk_billing_subscription_collection"
            ),
            models.CheckConstraint(
                condition=Q(billing_anchor_day__gte=1, billing_anchor_day__lte=31),
                name="sk_billing_subscription_anchor",
            ),
        ]

    def __str__(self):
        return f"{self.organization_id} {self.status}"


class AllowanceMetric(models.TextChoices):
    """What a contracted quantity adds to the packages' allowance (#1085)."""

    MEMBERS = "members", gettext_lazy("Usuários")
    STORAGE = "storage", gettext_lazy("Espaço (GB)")


class SubscriptionItem(OrganizationRecord):
    """One priced line of a subscription: the base plan, an app or a storage pack.

    The rows are the history too: an ended item keeps its dates, which is how a second
    trial of the same product in the same organization is refused.
    """

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Aguardando pagamento")
        ACTIVE = "active", gettext_lazy("Ativo")
        ENDED = "ended", gettext_lazy("Encerrado")

    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="items")
    price = models.ForeignKey(Price, on_delete=models.PROTECT, related_name="subscription_items")
    # Copy of the product's app label, so the entitlement check reads one table.
    app_label = models.CharField(max_length=100, blank=True, default="")
    quantity = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    trial_end = models.DateTimeField(null=True, blank=True)
    # The base-plan item an upgrade replaces: it ends when this item's invoice is paid (#396).
    replaces = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="replaced_by")
    # Members or GB contracted above the packages' allowance (#1085): ``quantity`` of them at the
    # base package's extra price (``price`` is the live base price). Empty for a package item.
    allowance_metric = models.CharField(max_length=8, blank=True, default="", choices=AllowanceMetric.choices)
    # A smaller quantity (0: none) that takes effect at the end of the period already paid.
    scheduled_quantity = models.PositiveIntegerField(null=True, blank=True)
    immutable_fields = ("subscription_id", "price_id", "app_label", "replaces_id", "allowance_metric")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=Q(quantity__gte=1), name="sk_billing_item_quantity"),
            models.CheckConstraint(
                condition=Q(allowance_metric__in=("", "members", "storage")), name="sk_billing_item_allowance_metric"
            ),
            models.UniqueConstraint(
                fields=("subscription", "allowance_metric"),
                condition=Q(status__in=("pending", "active"), deleted_at__isnull=True) & ~Q(allowance_metric=""),
                name="sk_billing_item_allowance_live",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("pending", "active", "ended")), name="sk_billing_item_status"
            ),
            models.CheckConstraint(
                condition=Q(ends_at__isnull=True) | Q(ends_at__gte=F("starts_at")), name="sk_billing_item_dates"
            ),
        ]
        indexes = [models.Index(fields=("organization", "app_label", "status"), name="sk_billing_item_app")]

    def __str__(self):
        return f"{self.subscription_id} {self.price_id} x{self.quantity}"


class Invoice(OrganizationRecord):
    """An amount the organization owes; its numbers never change once issued.

    Only the collection state moves (status, amount paid, dates), always by the billing
    services with the record's revision.
    """

    class Status(models.TextChoices):
        OPEN = "open", gettext_lazy("Em aberto")
        PAID = "paid", gettext_lazy("Paga")
        VOID = "void", gettext_lazy("Anulada")
        UNCOLLECTIBLE = "uncollectible", gettext_lazy("Incobrável")
        REFUNDED = "refunded", gettext_lazy("Estornada")

    account = models.ForeignKey(BillingAccount, on_delete=models.PROTECT, related_name="invoices")
    subscription = models.ForeignKey(
        Subscription, on_delete=models.PROTECT, null=True, blank=True, related_name="invoices"
    )
    number = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN)
    currency = models.CharField(max_length=3)
    subtotal = models.PositiveBigIntegerField()
    discount_total = models.PositiveBigIntegerField(default=0)
    tax_total = models.PositiveBigIntegerField(default=0)
    total = models.PositiveBigIntegerField()
    amount_paid = models.PositiveBigIntegerField(default=0)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    issued_at = models.DateTimeField()
    due_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    # Why the platform voided the invoice (#405), kept with it.
    status_note = models.CharField(max_length=500, blank=True, default="")
    # Collection attempts of an auto-charge invoice and when the next one is due (#399).
    attempt_count = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = (
        "account_id",
        "subscription_id",
        "number",
        "currency",
        "subtotal",
        "discount_total",
        "tax_total",
        "total",
        "period_start",
        "period_end",
        "issued_at",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=CURRENCY, name="sk_billing_invoice_currency"),
            models.CheckConstraint(
                condition=Q(status__in=("open", "paid", "void", "uncollectible", "refunded")),
                name="sk_billing_invoice_status",
            ),
            models.CheckConstraint(
                condition=Q(total=F("subtotal") - F("discount_total") + F("tax_total")),
                name="sk_billing_invoice_total",
            ),
            models.CheckConstraint(condition=Q(amount_paid__lte=F("total")), name="sk_billing_invoice_paid_amount"),
            models.CheckConstraint(
                condition=~Q(status="paid") | Q(paid_at__isnull=False, amount_paid=F("total")),
                name="sk_billing_invoice_paid",
            ),
            models.CheckConstraint(
                condition=~Q(status="void") | Q(voided_at__isnull=False), name="sk_billing_invoice_voided"
            ),
            models.CheckConstraint(
                condition=Q(period_start__isnull=True, period_end__isnull=True) | Q(period_end__gt=F("period_start")),
                name="sk_billing_invoice_period",
            ),
        ]
        indexes = [models.Index(fields=("organization", "status", "due_at"), name="sk_billing_invoice_due")]

    def __str__(self):
        return self.number


class InvoiceLine(OrganizationRecord):
    """One line of an invoice. Written with the invoice and never changed or deleted.

    The tombstone columns are frozen too, so not even a soft delete can hide a line.
    """

    class Kind(models.TextChoices):
        SUBSCRIPTION = "subscription", gettext_lazy("Assinatura")
        PRORATION = "proration", gettext_lazy("Proporcional")
        OVERAGE = "overage", gettext_lazy("Excedente")
        DISCOUNT = "discount", gettext_lazy("Desconto")
        ADJUSTMENT = "adjustment", gettext_lazy("Ajuste")

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="lines")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    description = models.CharField(max_length=300)
    price = models.ForeignKey(Price, on_delete=models.PROTECT, null=True, blank=True, related_name="invoice_lines")
    # The item this line charged: paying the invoice turns a pending item into a right (#396).
    subscription_item = models.ForeignKey(
        SubscriptionItem, on_delete=models.PROTECT, null=True, blank=True, related_name="invoice_lines"
    )
    app_label = models.CharField(max_length=100, blank=True, default="")
    quantity = models.PositiveIntegerField(default=1)
    # Signed: a discount or a credit adjustment line is negative.
    unit_amount = models.BigIntegerField()
    amount = models.BigIntegerField()
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True)
    # The usage meter an overage line charges (#524); empty for every other line.
    metric = models.CharField(max_length=100, blank=True, default="")
    immutable_fields = (
        "invoice_id",
        "kind",
        "description",
        "price_id",
        "subscription_item_id",
        "app_label",
        "quantity",
        "unit_amount",
        "amount",
        "period_start",
        "period_end",
        "metric",
        "deleted_at",
        "deleted_by",
    )

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(kind__in=("subscription", "proration", "overage", "discount", "adjustment")),
                name="sk_billing_line_kind",
            ),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="sk_billing_line_quantity"),
            models.CheckConstraint(
                condition=~Q(kind="discount") | Q(amount__lte=0), name="sk_billing_line_discount_sign"
            ),
        ]

    def delete(self, using=None, keep_parents=False):
        raise ImmutableRecord("Invoice lines are never deleted.")

    def __str__(self):
        return f"{self.invoice_id} {self.kind} {self.amount}"


class Payment(OrganizationRecord):
    """One attempt to pay an invoice, by a provider or registered offline by the platform."""

    class Method(models.TextChoices):
        CARD = "card", gettext_lazy("Cartão")
        PIX = "pix", gettext_lazy("Pix")
        BOLETO = "boleto", gettext_lazy("Boleto")
        OFFLINE = "offline", gettext_lazy("Pagamento registrado manualmente")

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Pendente")
        SUCCEEDED = "succeeded", gettext_lazy("Confirmado")
        FAILED = "failed", gettext_lazy("Recusado")
        REFUNDED = "refunded", gettext_lazy("Estornado")
        CANCELED = "canceled", gettext_lazy("Cancelado")

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="payments")
    method = models.CharField(max_length=8, choices=Method.choices)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    currency = models.CharField(max_length=3)
    amount = models.PositiveBigIntegerField()
    # Empty for an offline payment; otherwise the provider's code and its id of the charge.
    provider = models.CharField(max_length=32, blank=True, default="")
    provider_reference = models.CharField(max_length=200, blank=True, default="")
    failure_code = models.CharField(max_length=64, blank=True, default="")
    note = models.CharField(max_length=500, blank=True, default="")
    succeeded_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("invoice_id", "method", "currency", "amount", "provider")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(condition=CURRENCY, name="sk_billing_payment_currency"),
            models.CheckConstraint(
                condition=Q(method__in=("card", "pix", "boleto", "offline")), name="sk_billing_payment_method"
            ),
            models.CheckConstraint(
                condition=Q(status__in=("pending", "succeeded", "failed", "refunded", "canceled")),
                name="sk_billing_payment_status",
            ),
            models.CheckConstraint(condition=Q(amount__gte=1), name="sk_billing_payment_amount"),
            models.CheckConstraint(
                condition=Q(method="offline", provider="") | (~Q(method="offline") & ~Q(provider="")),
                name="sk_billing_payment_provider",
            ),
            models.UniqueConstraint(
                fields=("provider", "provider_reference"),
                condition=~Q(provider_reference=""),
                name="sk_billing_payment_reference",
                violation_error_code="unique",
            ),
        ]

    def clean(self):
        super().clean()
        if self.invoice_id and self._state.adding:
            invoice = Invoice.all_objects.filter(pk=self.invoice_id).values("currency").first()
            if invoice and invoice["currency"] != self.currency:
                raise ValidationError({"currency": gettext("A moeda do pagamento difere da fatura.")})

    def __str__(self):
        return f"{self.invoice_id} {self.method} {self.status}"


class Voucher(SystemRecord):
    """A code the platform creates and an organization redeems (#397); its terms never change."""

    class Kind(models.TextChoices):
        PERCENT = "percent", gettext_lazy("Percentual")
        FIXED = "fixed", gettext_lazy("Valor fixo")
        FREE_CYCLES = "free_cycles", gettext_lazy("Ciclos grátis")
        TRIAL_EXTENSION = "trial_extension", gettext_lazy("Extensão do período de avaliação")

    class Duration(models.TextChoices):
        ONCE = "once", gettext_lazy("Uma renovação")
        REPEATING = "repeating", gettext_lazy("Algumas renovações")
        FOREVER = "forever", gettext_lazy("Sempre")

    # Stored normalized (no spaces, upper case): codes ignore case.
    code = models.CharField(max_length=40)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    # Basis points (percent), minor units (fixed) or days (trial extension); ignored for free cycles.
    value = models.PositiveIntegerField(default=0)
    currency = models.CharField(max_length=3, blank=True, default="")
    duration = models.CharField(max_length=10, choices=Duration.choices, default=Duration.ONCE)
    duration_cycles = models.PositiveSmallIntegerField(null=True, blank=True)
    # Product codes the discount covers; empty covers every product.
    applies_to = models.JSONField(default=list, blank=True)
    max_redemptions = models.PositiveIntegerField(null=True, blank=True)
    redemption_count = models.PositiveIntegerField(default=0)
    valid_from = models.DateTimeField(null=True, blank=True)
    valid_until = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    # Only this organization may redeem it (#1038); None: any. Not named ``organization`` (E017):
    # the voucher stays a global record.
    restricted_organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    immutable_fields = (
        "code",
        "kind",
        "value",
        "currency",
        "duration",
        "duration_cycles",
        "applies_to",
        "restricted_organization_id",
    )

    class Meta(SystemRecord.Meta):
        constraints = SystemRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("code",),
                condition=Q(deleted_at__isnull=True),
                name="sk_billing_voucher_code_live",
                violation_error_code="unique",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=("percent", "fixed", "free_cycles", "trial_extension")),
                name="sk_billing_voucher_kind",
            ),
            models.CheckConstraint(
                condition=~Q(kind="percent") | Q(value__gte=1, value__lte=10000), name="sk_billing_voucher_percent"
            ),
            models.CheckConstraint(
                condition=~Q(kind="fixed") | (Q(value__gte=1) & Q(currency__regex=r"^[A-Z]{3}$")),
                name="sk_billing_voucher_fixed",
            ),
            models.CheckConstraint(
                condition=~Q(duration="repeating") | Q(duration_cycles__isnull=False, duration_cycles__gte=1),
                name="sk_billing_voucher_cycles",
            ),
            models.CheckConstraint(
                condition=Q(max_redemptions__isnull=True) | Q(redemption_count__lte=F("max_redemptions")),
                name="sk_billing_voucher_redemptions",
            ),
        ]

    def clean(self):
        from .vouchers import normalize

        super().clean()
        if self._state.adding:
            self.code = normalize(self.code)
        if not re.fullmatch(r"[A-Z0-9_-]{3,40}", self.code or ""):
            raise ValidationError({"code": gettext("Use de 3 a 40 letras, dígitos, _ ou -.")})
        if self.kind == self.Kind.FREE_CYCLES and self.duration != self.Duration.REPEATING:
            raise ValidationError({"duration": gettext("Ciclos grátis dizem quantas renovações cobrem.")})
        if self.kind == self.Kind.TRIAL_EXTENSION and not 1 <= self.value <= 365:
            raise ValidationError({"value": gettext("Estenda o período de avaliação de 1 a 365 dias.")})
        if self.kind == self.Kind.FIXED:
            try:
                validate_currency(self.currency)
            except ValidationError as exc:
                raise ValidationError({"currency": exc.messages}) from None
        if self.kind != self.Kind.FIXED and self.currency:
            raise ValidationError({"currency": gettext("Só o voucher de valor fixo tem moeda.")})
        codes = self.applies_to
        if not isinstance(codes, list) or not all(isinstance(code, str) and _CODE.match(code) for code in codes):
            raise ValidationError({"applies_to": gettext("Use uma lista de códigos de produto.")})

    def covered_cycles(self):
        """How many renewals the discount covers (``None``: every one)."""
        if self.duration == self.Duration.FOREVER:
            return None
        return 1 if self.duration == self.Duration.ONCE else self.duration_cycles

    def usable(self, *, now):
        if not self.is_active or self.deleted_at is not None:
            return False
        if (self.valid_from and now < self.valid_from) or (self.valid_until and now >= self.valid_until):
            return False
        return self.max_redemptions is None or self.redemption_count < self.max_redemptions

    def __str__(self):
        return self.code


class VoucherRedemption(OrganizationRecord):
    """A voucher used by an organization, once; ``remaining_cycles`` counts the renewals left."""

    voucher = models.ForeignKey(Voucher, on_delete=models.PROTECT, related_name="redemptions")
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="redemptions")
    redeemed_at = models.DateTimeField()
    # None: every renewal (forever); 0: nothing left.
    remaining_cycles = models.PositiveSmallIntegerField(null=True, blank=True)
    immutable_fields = ("voucher_id", "subscription_id", "redeemed_at")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "voucher"),
                condition=Q(deleted_at__isnull=True),
                name="sk_billing_redemption_once",
                violation_error_code="unique",
            ),
        ]

    def __str__(self):
        return f"{self.voucher_id} {self.remaining_cycles}"


class UsageSnapshot(OperationalRecord):
    """Storage and members of one organization on one UTC day (#398, #1037).

    The members and MB above the allowance are billed by the peak of the daily excess of the
    month (``extras.py``), so the row keeps the allowance of that day too: ``members_included``
    and ``storage_included_bytes`` (``NULL``: the packages set none, nothing exceeds).
    ``by_app`` is a report (bytes per app label of the attachments' tables); retention deletes
    rows older than ``SKELETON_BILLING_USAGE_RETENTION_DAYS``.
    """

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_billing_usage_snapshots"
    )
    day = models.DateField()
    bytes_used = models.PositiveBigIntegerField(default=0)
    by_app = models.JSONField(default=dict)
    members = models.PositiveIntegerField(default=0)
    members_included = models.PositiveIntegerField(null=True, blank=True)
    storage_included_bytes = models.PositiveBigIntegerField(null=True, blank=True)
    immutable_fields = ("day",)

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(fields=("organization", "day"), name="sk_billing_usage_day"),
        ]

    def __str__(self):
        return f"{self.organization_id} {self.day} {self.bytes_used}"


class UsageEvent(OperationalRecord):
    """One consumption of a usage meter (#523), the evidence behind ``UsageBalance``.

    The idempotency key is unique per organization and meter, so a repeated call never counts
    twice. Only ``voided_at`` changes, when the consumption is given back (``void_usage``);
    retention deletes the events of old periods.
    """

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_billing_usage_events"
    )
    meter = models.CharField(max_length=100)
    quantity = models.PositiveIntegerField()
    occurred_at = models.DateTimeField()
    period_start = models.DateTimeField()
    idempotency_key = models.CharField(max_length=200)
    source_app = models.CharField(max_length=100)
    voided_at = models.DateTimeField(null=True, blank=True)
    immutable_fields = ("meter", "quantity", "occurred_at", "period_start", "idempotency_key", "source_app")

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "meter", "idempotency_key"), name="sk_billing_usage_event_key"
            ),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="sk_billing_usage_event_quantity"),
        ]
        indexes = [models.Index(fields=("organization", "meter", "period_start"), name="sk_billing_usage_event_period")]

    def __str__(self):
        return f"{self.meter} {self.quantity}"


class UsageBalance(OperationalRecord):
    """What an organization used of a meter in one period (#523): the counter that decides in constant time.

    The row is locked (``select_for_update``) for every change, so the last unit has one winner.
    """

    organization = models.ForeignKey(
        "sk_tenancy.Organization", on_delete=models.PROTECT, related_name="sk_billing_usage_balances"
    )
    meter = models.CharField(max_length=100)
    period_start = models.DateTimeField()
    used = models.PositiveBigIntegerField(default=0)
    immutable_fields = ("meter", "period_start")

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=("organization", "meter", "period_start"), name="sk_billing_usage_balance_period"
            ),
        ]

    def __str__(self):
        return f"{self.meter} {self.period_start} {self.used}"


class CheckoutAttempt(OrganizationRecord):
    """A hosted payment page opened for an invoice (#400); its sysid is the idempotency key."""

    class Status(models.TextChoices):
        CREATED = "created", gettext_lazy("Criada")
        OPEN = "open", gettext_lazy("Aberta")
        FAILED = "failed", gettext_lazy("Falhou")

    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name="checkout_attempts")
    provider_account = models.ForeignKey(ProviderAccount, on_delete=models.PROTECT, related_name="checkout_attempts")
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.CREATED)
    reference = models.CharField(max_length=200, blank=True, default="")
    url = models.CharField(max_length=2000, blank=True, default="")
    expires_at = models.DateTimeField(null=True, blank=True)
    failure_code = models.CharField(max_length=64, blank=True, default="")
    immutable_fields = ("invoice_id", "provider_account_id")

    class Meta(OrganizationRecord.Meta):
        constraints = OrganizationRecord.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(status__in=("created", "open", "failed")), name="sk_billing_checkout_status"
            ),
        ]

    def __str__(self):
        return f"{self.invoice_id} {self.status}"


class ProviderEvent(OperationalRecord):
    """A verified inbound webhook (#400), recorded once per provider account and event id."""

    class Status(models.TextChoices):
        RECEIVED = "received", gettext_lazy("Recebido")
        PROCESSED = "processed", gettext_lazy("Processado")
        IGNORED = "ignored", gettext_lazy("Ignorado")
        FAILED = "failed", gettext_lazy("Falhou")

    provider_account = models.ForeignKey(ProviderAccount, on_delete=models.PROTECT, related_name="events")
    event_id = models.CharField(max_length=200)
    kind = models.CharField(max_length=100, blank=True, default="")
    payment_reference = models.CharField(max_length=200, blank=True, default="")
    body_digest = models.CharField(max_length=64)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RECEIVED)
    outcome = models.CharField(max_length=64, blank=True, default="")
    immutable_fields = ("provider_account_id", "event_id", "body_digest")

    class Meta(OperationalRecord.Meta):
        constraints = [
            models.UniqueConstraint(fields=("provider_account", "event_id"), name="sk_billing_provider_event_once"),
        ]

    def __str__(self):
        return f"{self.provider_account_id} {self.event_id} {self.status}"


class AccountStanding(OperationalRecord):
    """What each organization owes now, for the platform's lists (#1491).

    One global row per billing account, written only by ``skeleton.billing.standing.refresh`` in the
    transaction that derives the access level: the invoices themselves stay in the organization's
    tables. It holds amounts, dates and one invoice number, never a name, a payment method or a
    provider reference.
    """

    subject_organization = models.OneToOneField("sk_tenancy.Organization", on_delete=models.PROTECT, related_name="+")
    currency = models.CharField(max_length=3)
    access_state = models.CharField(max_length=16, choices=BillingAccount.AccessState.choices)
    access_override_until = models.DateTimeField(null=True, blank=True)
    overdue_amount = models.BigIntegerField(default=0)
    overdue_count = models.PositiveIntegerField(default=0)
    # The oldest unpaid invoice: the one that decides the access level and when it changes.
    invoice_id = models.UUIDField(null=True, blank=True)
    invoice_number = models.CharField(max_length=40, blank=True, default="")
    invoice_status = models.CharField(max_length=16, blank=True, default="")
    oldest_due_at = models.DateTimeField(null=True, blank=True)
    payment_pending = models.BooleanField(default=False)
    immutable_fields = ("subject_organization_id",)

    class Meta(OperationalRecord.Meta):
        indexes = [
            models.Index(
                fields=("oldest_due_at",), name="sk_billing_standing_overdue", condition=Q(overdue_count__gt=0)
            ),
        ]

    def __str__(self):
        return f"{self.subject_organization_id} {self.access_state}"
