"""Forms of the platform billing pages (#947): vouchers, provider accounts and accounts.

Amounts are typed the Brazilian way and cleaned to ``int`` minor units (``skeleton.common.money``,
never ``float``); percentages are parsed as ``Decimal``. Every field error is said on its field,
and what the service refuses comes back on the field it is about (``service_error``). The
packages' prices are set on the packages page (#1035), with the helpers kept here
(``AmountField``, ``_amount``, ``_multiple``, ``sellable_apps``, ``USAGE_MODES``).
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from decimal import Decimal, InvalidOperation

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from skeleton.common import money
from skeleton.web.form_widgets import ChoiceCards, MoneyInput, SearchSelectMultiple, SecretInput, show_when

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
    ("free_cycles", _("Ciclos grátis")),
    ("trial_extension", _("Mais dias de avaliação")),
)
VOUCHER_DURATIONS = (
    ("once", _("Uma renovação")),
    ("repeating", _("Algumas renovações")),
    ("forever", _("Sempre")),
)


class VoucherForm(forms.Form):
    # The service says "value" for the percent, the amount and the days alike.
    VALUE_FIELDS = {"percent": "percent", "fixed": "amount", "trial_extension": "days"}

    code = forms.CharField(
        label=_("Código"),
        max_length=40,
        min_length=3,
        help_text=_("De 3 a 40 letras, dígitos, _ ou -. Maiúsculas e minúsculas valem o mesmo."),
        widget=forms.TextInput(attrs={"placeholder": "PROMO25", **CODE_ATTRS}),
    )
    kind = forms.ChoiceField(
        label=_("Tipo"),
        choices=VOUCHER_KINDS,
        initial="percent",
        widget=ChoiceCards(
            descriptions={
                "percent": _("Desconto de uma parte do valor."),
                "fixed": _("Desconto de um valor numa moeda."),
                "free_cycles": _("Renovações sem cobrança."),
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
            help_text=_("Só no percentual. De 0,01 a 100, como 25 ou 12,5."),
            widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "25", "autocomplete": "off"}),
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
    duration = forms.ChoiceField(
        label=_("Duração"),
        choices=VOUCHER_DURATIONS,
        initial="once",
        widget=ChoiceCards(
            descriptions={
                "once": _("Vale na próxima renovação."),
                "repeating": _("Vale num número de renovações."),
                "forever": _("Vale em toda renovação."),
            },
            icons={"once": "check-circle", "repeating": "refresh", "forever": "bolt"},
        ),
        help_text=_("Ciclos grátis pedem algumas renovações."),
    )
    duration_cycles = show_when(
        forms.IntegerField(
            label=_("Renovações cobertas"),
            required=False,
            min_value=1,
            max_value=999,
            help_text=_("Só em algumas renovações."),
        ),
        "duration",
        "repeating",
    )
    max_redemptions = forms.IntegerField(
        label=_("Máximo de usos"), required=False, min_value=1, help_text=_("Vazio não limita.")
    )
    valid_until = forms.DateField(
        label=_("Expira em"),
        required=False,
        widget=DATE,
        help_text=_("Deixa de valer a partir deste dia (0h UTC). Vazio não expira."),
    )

    def __init__(self, *args, products=(), **kwargs):
        kwargs.setdefault("auto_id", "voucher_%s")
        super().__init__(*args, **kwargs)
        self.fields["applies_to"] = _multiple(
            [(product.code, f"{product.name} · {product.code}") for product in products],
            label=gettext("Produtos"),
            help_text=gettext("Nenhum marcado vale para todos."),
        )
        self.sections = (
            (gettext("Desconto"), ("code", "kind", "percent", "amount", "currency", "days")),
            (gettext("Duração"), ("duration", "duration_cycles")),
            (gettext("Onde vale"), ("applies_to", "max_redemptions", "valid_until")),
        )

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        value, currency = 0, ""
        if kind == "percent":
            text = data.get("percent")
            if not text:
                if "percent" not in self.errors:
                    self.add_error("percent", gettext("Informe o percentual, como 25."))
            else:
                try:
                    number = _decimal(
                        text, places=2, message=gettext("Use um número de 0,01 a 100, com até duas casas, como 12,5.")
                    )
                except ValidationError as error:
                    self.add_error("percent", error)
                else:
                    if not Decimal("0.01") <= number <= 100:
                        self.add_error("percent", gettext("Use um número de 0,01 a 100, como 25."))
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
        if kind == "free_cycles" and data.get("duration") != "repeating":
            self.add_error(
                "duration", gettext("Ciclos grátis dizem quantas renovações cobrem: escolha algumas renovações.")
            )
        if (
            data.get("duration") == "repeating"
            and not data.get("duration_cycles")
            and "duration_cycles" not in self.errors
        ):
            self.add_error("duration_cycles", gettext("Informe quantas renovações o voucher cobre."))
        data["value"], data["currency_code"] = value, currency
        return data

    def field_map(self):
        kind = (self.cleaned_data or {}).get("kind") if hasattr(self, "cleaned_data") else None
        return {"value": self.VALUE_FIELDS.get(kind or "", "kind")}

    def terms(self):
        data = self.cleaned_data
        repeating = data["duration"] == "repeating"
        return {
            "code": data["code"],
            "kind": data["kind"],
            "value": data["value"],
            "currency": data["currency_code"],
            "duration": data["duration"],
            "duration_cycles": data.get("duration_cycles") if repeating else None,
            "applies_to": list(data.get("applies_to") or []),
            "max_redemptions": data.get("max_redemptions"),
            "valid_until": day_start(data.get("valid_until")),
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
