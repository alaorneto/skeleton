"""Forms of the platform billing pages (#947): vouchers, provider accounts and accounts.

Amounts are typed the Brazilian way and cleaned to ``int`` minor units (``skeleton.common.money``,
never ``float``); percentages are parsed as ``Decimal``. Every field error is said on its field,
and what the service refuses comes back on the field it is about (``service_error``). The
packages' prices are set on the packages page (#1035), with the helpers kept here
(``AmountField``, ``_amount``, ``_multiple``, ``sellable_apps``, ``USAGE_MODES``).
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from skeleton.common import money
from skeleton.web.form_widgets import (
    ChoiceCards,
    MoneyInput,
    SearchSelect,
    SearchSelectMultiple,
    SecretInput,
    show_when,
)

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
CODE_ATTRS = {"autocapitalize": "none", "spellcheck": "false", "autocomplete": "off"}


def _decimal(text, *, places, message):
    value = str(text or "").strip().replace(" ", "").replace(",", ".")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise ValidationError(message) from None
    if not number.is_finite() or number < 0 or -number.as_tuple().exponent > places:
        raise ValidationError(message)
    return number


class AmountField(forms.CharField):
    """An amount whose currency is another field of the form: cleaned to minor units in ``clean``."""

    def __init__(self, **kwargs):
        kwargs.setdefault("widget", MoneyInput)
        kwargs.setdefault("max_length", 20)
        super().__init__(**kwargs)


def _amount(form, name, currency):
    text = form.cleaned_data.get(name)
    if not text or not currency or name in form.errors:
        return None
    try:
        amount = money.parse_localized(text, currency)
    except ValidationError as error:
        form.add_error(name, error.messages)
        return None
    if amount <= 0:
        form.add_error(name, gettext("Informe um valor maior que zero."))
        return None
    return amount


def _currency(value):
    code = (value or "").strip().upper()
    try:
        return money.validate_currency(code)
    except ValidationError:
        raise ValidationError(gettext("Use o código ISO 4217 da moeda, com três letras, como BRL.")) from None


def day_start(value):
    """The first instant (UTC) of a typed day: what the pages stored for ``AAAA-MM-DD`` before."""
    return datetime.combine(value, time.min, tzinfo=UTC) if value else None


def service_error(form, error, field_map=None):
    """Put a ``ValidationError`` of the billing service on the fields it is about (never 500)."""
    mapping = field_map or {}
    if not hasattr(error, "error_dict"):
        form.add_error(None, error.messages)
        return
    for key, problems in error.message_dict.items():
        target = mapping.get(key, key)
        form.add_error(target if target in form.fields else None, problems)


def _multiple(choices, *, label, help_text=""):
    """Checkboxes for a short list, a filtered multiple select for a long one."""
    widget = forms.CheckboxSelectMultiple if len(choices) <= 7 else SearchSelectMultiple
    return forms.MultipleChoiceField(label=label, required=False, choices=choices, widget=widget, help_text=help_text)


# Shared by the package price form (#1035) ----------------------------------------------------------------------------------------


def sellable_apps():
    """Apps a package may bring: every registered app that is not a library (#792)."""
    from skeleton.system.app_registry import all_apps, is_library

    return [(app.app_label, app.label or app.app_label) for app in all_apps() if not is_library(app.app_label)]


USAGE_MODES = (("none", _("Fora do preço")), ("block", _("Franquia")), ("bill", _("Franquia e excedente")))


def _field_key(code):
    """A field name for a metric or meter code: ``app.metric`` → ``app-metric`` (``-`` never is in a code)."""
    return code.replace(".", "-")


VOUCHER_KINDS = (
    ("percent", _("Percentual")),
    ("fixed", _("Valor fixo")),
    ("free_cycles", _("Meses grátis")),
    ("trial_extension", _("Mais dias de avaliação")),
)
# Every invoice is a monthly renewal (#1036), so the form speaks of months (#1038). The model's
# ``once`` stays valid (one month); the form offers some months or indefinitely.
VOUCHER_MONTHS_MODES = (
    ("months", _("Por alguns meses")),
    ("forever", _("Por tempo indeterminado")),
)


class VoucherForm(forms.Form):
    """A voucher in three sections (#1038): Desconto, Duração (months or indefinitely) and Restrições.

    Some months map to ``duration="repeating"`` with ``duration_cycles=months``; indefinitely to
    ``duration="forever"``. Free months use the same number of months; a trial extension has no
    duration (``once``: it is used when redeemed).
    """

    # The service says "value" for the percent, the amount and the days alike.
    VALUE_FIELDS = {"percent": "percent", "fixed": "amount", "trial_extension": "days"}
    DISCOUNT_KINDS = ("percent", "fixed", "free_cycles")

    code = forms.CharField(
        label=_("Código"),
        max_length=40,
        min_length=3,
        help_text=_("De 3 a 40 letras, dígitos, _ ou -. Maiúsculas e minúsculas valem o mesmo."),
        widget=forms.TextInput(attrs={"placeholder": "LANCAMENTO20", **CODE_ATTRS}),
    )
    kind = forms.ChoiceField(
        label=_("Tipo"),
        choices=VOUCHER_KINDS,
        initial="percent",
        widget=ChoiceCards(
            descriptions={
                "percent": _("Desconto de uma parte de cada fatura."),
                "fixed": _("Desconto de um valor numa moeda em cada fatura."),
                "free_cycles": _("Faturas sem cobrança."),
                "trial_extension": _("Estende o período de avaliação."),
            },
            icons={"percent": "ticket", "fixed": "credit-card", "free_cycles": "refresh", "trial_extension": "clock"},
        ),
    )
    percent = show_when(
        forms.CharField(
            label=_("Percentual (%)"),
            required=False,
            max_length=6,
            help_text=_("Só no percentual. De 0,01 a 100, como 20 ou 12,5."),
            widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "20", "autocomplete": "off"}),
        ),
        "kind",
        "percent",
    )
    amount = show_when(
        AmountField(label=_("Valor do desconto"), required=False, help_text=_("Só no valor fixo.")), "kind", "fixed"
    )
    currency = show_when(
        forms.CharField(
            label=_("Moeda"),
            required=False,
            max_length=3,
            help_text=_("Só no valor fixo. Código ISO 4217, como BRL."),
            widget=forms.TextInput(
                attrs={"autocapitalize": "characters", "spellcheck": "false", "autocomplete": "off"}
            ),
        ),
        "kind",
        "fixed",
    )
    days = show_when(
        forms.IntegerField(
            label=_("Dias a mais"),
            required=False,
            min_value=1,
            max_value=365,
            help_text=_("Só na avaliação: de 1 a 365."),
        ),
        "kind",
        "trial_extension",
    )
    months_mode = show_when(
        forms.ChoiceField(
            label=_("Por quanto tempo"),
            required=False,
            choices=VOUCHER_MONTHS_MODES,
            initial="months",
            widget=ChoiceCards(
                descriptions={
                    "months": _("Vale nas faturas de alguns meses, a partir da próxima."),
                    "forever": _("Vale em toda fatura, a partir da próxima."),
                },
                icons={"months": "calendar", "forever": "refresh"},
            ),
            help_text=_("Meses grátis valem por alguns meses. A extensão da avaliação não tem duração."),
        ),
        "kind",
        *DISCOUNT_KINDS,
    )
    months = show_when(
        forms.IntegerField(
            label=_("Meses de desconto"),
            required=False,
            min_value=1,
            max_value=120,
            help_text=_("De 1 a 120. Nos meses grátis, são os meses sem cobrança."),
        ),
        "months_mode",
        "months",
    )
    max_redemptions = forms.IntegerField(
        label=_("Máximo de usos"),
        required=False,
        min_value=1,
        help_text=_("Somando todas as organizações. Vazio não limita."),
    )
    valid_until = forms.DateField(
        label=_("Pode ser usado até"),
        required=False,
        widget=DATE,
        help_text=_("Vale até o fim deste dia (UTC). Vazio não expira."),
    )

    def __init__(self, *args, packages=(), organizations=(), **kwargs):
        kwargs.setdefault("auto_id", "voucher_%s")
        super().__init__(*args, **kwargs)
        self.fields["restricted_organization"] = forms.ChoiceField(
            label=gettext("Só para a organização"),
            required=False,
            choices=[("", gettext("Qualquer organização"))]
            + [(str(organization.pk), f"{organization.name} · {organization.slug}") for organization in organizations],
            widget=SearchSelect,
            help_text=gettext("Vazio: qualquer organização pode usar."),
        )
        self.fields["applies_to"] = _multiple(
            [(package.code, f"{package.label} · {package.code}") for package in packages],
            label=gettext("Vale para os pacotes"),
            help_text=gettext("Nenhum marcado vale para toda a fatura, inclusive excedentes."),
        )
        self.sections = (
            (gettext("Desconto"), ("code", "kind", "percent", "amount", "currency", "days")),
            (gettext("Duração"), ("months_mode", "months")),
            (gettext("Restrições"), ("restricted_organization", "max_redemptions", "valid_until", "applies_to")),
        )

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        value, currency = 0, ""
        if kind == "percent":
            text = data.get("percent")
            if not text:
                if "percent" not in self.errors:
                    self.add_error("percent", gettext("Informe o percentual, como 20."))
            else:
                try:
                    number = _decimal(
                        text, places=2, message=gettext("Use um número de 0,01 a 100, com até duas casas, como 12,5.")
                    )
                except ValidationError as error:
                    self.add_error("percent", error)
                else:
                    if not Decimal("0.01") <= number <= 100:
                        self.add_error("percent", gettext("Use um número de 0,01 a 100, como 20."))
                    else:
                        value = int(number * 100)  # Basis points.
        elif kind == "fixed":
            try:
                currency = _currency(data.get("currency"))
            except ValidationError as error:
                self.add_error("currency", error)
            if not data.get("amount") and "amount" not in self.errors:
                self.add_error("amount", gettext("Informe o valor do desconto."))
            value = _amount(self, "amount", currency) or 0
        elif kind == "trial_extension":
            if data.get("days") is None and "days" not in self.errors:
                self.add_error("days", gettext("Informe de 1 a 365 dias."))
            value = data.get("days") or 0
        if kind in self.DISCOUNT_KINDS:
            mode = data.get("months_mode")
            if not mode:
                if "months_mode" not in self.errors:
                    self.add_error("months_mode", gettext("Escolha por quanto tempo o desconto vale."))
            elif kind == "free_cycles" and mode != "months":
                self.add_error("months_mode", gettext("Meses grátis dizem quantos meses cobrem: escolha alguns meses."))
            elif mode == "months" and not data.get("months") and "months" not in self.errors:
                self.add_error("months", gettext("Informe por quantos meses, de 1 a 120."))
        data["value"], data["currency_code"] = value, currency
        return data

    def field_map(self):
        kind = (self.cleaned_data or {}).get("kind") if hasattr(self, "cleaned_data") else None
        return {
            "value": self.VALUE_FIELDS.get(kind or "", "kind"),
            "duration": "months_mode",
            "duration_cycles": "months",
        }

    def terms(self):
        data = self.cleaned_data
        if data["kind"] not in self.DISCOUNT_KINDS:
            duration, cycles = "once", None  # A trial extension is used when redeemed.
        elif data.get("months_mode") == "forever":
            duration, cycles = "forever", None
        else:
            duration, cycles = "repeating", data.get("months")
        return {
            "code": data["code"],
            "kind": data["kind"],
            "value": data["value"],
            "currency": data["currency_code"],
            "duration": duration,
            "duration_cycles": cycles,
            "applies_to": list(data.get("applies_to") or []),
            "max_redemptions": data.get("max_redemptions"),
            # The last day it may be used: it stops at 0h UTC of the next one.
            "valid_until": day_start(data["valid_until"] + timedelta(days=1)) if data.get("valid_until") else None,
            "restricted_organization": data.get("restricted_organization") or None,
        }


MODE_CARDS = {
    "descriptions": {
        "test": _("Chaves de teste: nenhuma cobrança é real."),
        "live": _("Chaves de produção: cobra de verdade."),
    },
    "icons": {"test": "shield", "live": "credit-card"},
}


def _currency_list(text):
    codes = [code.strip().upper() for code in str(text or "").replace(";", ",").split(",") if code.strip()]
    for code in codes:
        _currency(code)
    if len(set(codes)) != len(codes):
        raise ValidationError(gettext("Moeda repetida."))
    return codes


class ProviderAccountForm(forms.Form):
    """A provider account: create (``account=None``) or edit. Secrets never go back to the page."""

    provider = forms.ChoiceField(label=_("Provedor"))
    label = forms.CharField(label=_("Nome"), max_length=100)
    mode = forms.ChoiceField(
        label=_("Modo"),
        choices=(("test", _("Teste")), ("live", _("Produção"))),
        initial="test",
        widget=ChoiceCards(**MODE_CARDS),
    )
    currencies = forms.CharField(
        label=_("Moedas"),
        required=False,
        max_length=200,
        help_text=_("Códigos separados por vírgula, como BRL, USD. Vazio aceita todas."),
        widget=forms.TextInput(
            attrs={"placeholder": "BRL, USD", "autocapitalize": "characters", "autocomplete": "off"}
        ),
    )
    api_key = forms.CharField(label=_("Chave da API"), max_length=500, widget=SecretInput(purpose="service"))
    webhook_secret = forms.CharField(
        label=_("Segredo do webhook"), max_length=500, widget=SecretInput(purpose="service")
    )
    enabled = forms.BooleanField(label=_("Habilitada"), required=False, initial=True)
    is_default = forms.BooleanField(label=_("Conta padrão"), required=False)
    revision = forms.IntegerField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, providers=(), account=None, **kwargs):
        self.account = account
        if account is not None:
            kwargs.setdefault(
                "initial",
                {
                    "label": account.label,
                    "mode": account.mode,
                    "currencies": ", ".join(account.currencies or ()),
                    "enabled": account.enabled,
                    "is_default": account.is_default,
                    "revision": account.revision,
                },
            )
            kwargs.setdefault("auto_id", f"provider_{account.pk}_%s")
        else:
            kwargs.setdefault("auto_id", "provider_new_%s")
        super().__init__(*args, **kwargs)
        if account is None:
            choices = [(provider.code, provider.label or provider.code) for provider in providers]
            self.fields["provider"].choices = choices
            if 2 <= len(choices) <= 5:
                self.fields["provider"].widget = ChoiceCards(choices=choices)
            if choices:
                self.fields["provider"].initial = choices[0][0]
            identity = ("provider", "label")
        else:
            del self.fields["provider"]
            for name in ("api_key", "webhook_secret"):
                self.fields[name].required = False
                self.fields[name].label = (
                    gettext("Nova chave da API") if name == "api_key" else gettext("Novo segredo do webhook")
                )
                self.fields[name].help_text = gettext("Vazio mantém o atual.")
            identity = ("label",)
        self.sections = (
            (gettext("Conta"), (*identity, "mode", "currencies")),
            (gettext("Credenciais"), ("api_key", "webhook_secret")),
            (gettext("Uso"), ("enabled", "is_default")),
        )

    def clean_currencies(self):
        return _currency_list(self.cleaned_data.get("currencies"))

    def terms(self):
        data = self.cleaned_data
        return {
            "provider": self.account.provider if self.account is not None else data["provider"],
            "label": data["label"],
            "mode": data["mode"],
            "currencies": data["currencies"],
            "enabled": data["enabled"],
            "is_default": data["is_default"],
            "api_key": data.get("api_key") or "",
            "webhook_secret": data.get("webhook_secret") or "",
            "expected_revision": data.get("revision") if self.account is not None else None,
        }


# One organization --------------------------------------------------------------------------------


class ExtendAccessForm(forms.Form):
    sections = ((None, ("until", "reason")),)

    until = forms.DateField(
        label=_("Manter ativa até"),
        required=False,
        widget=DATE,
        help_text=_("Vazio encerra a prorrogação."),
    )
    reason = forms.CharField(label=_("Motivo"), max_length=500)
    # The billing account read by the page; none before the organization's first account.
    revision = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("auto_id", "extend_%s")
        super().__init__(*args, **kwargs)


class CourtesyForm(forms.Form):
    sections = ((None, ("bundle", "reason")),)

    bundle = forms.ChoiceField(label=_("Pacote base concedido sem custo"))
    reason = forms.CharField(label=_("Motivo"), max_length=500)

    def __init__(self, *args, bundles=(), **kwargs):
        kwargs.setdefault("auto_id", "courtesy_%s")
        super().__init__(*args, **kwargs)
        self.fields["bundle"].choices = [(str(bundle.pk), f"{bundle.label} · {bundle.code}") for bundle in bundles]


class BillingDayForm(forms.Form):
    """The billing day of one organization (#1036), with the subscription's revision and a reason."""

    sections = ((None, ("day", "reason")),)

    day = forms.IntegerField(
        label=_("Dia da fatura"),
        min_value=1,
        max_value=31,
        help_text=_("Vale a partir da próxima fatura; o período entre elas é cobrado proporcionalmente."),
    )
    reason = forms.CharField(label=_("Motivo"), max_length=500)
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("auto_id", "billing_day_%s")
        super().__init__(*args, **kwargs)
