"""The package form of /platform/packages/ (#1035): content, allowance and price on one form.

A package (``skeleton.system.product_packages``) is a base package or an add-on; its apps are
chosen from the installed apps that are not libraries nor members of a suite, never typed, and
its suites (#1142) from the installed suites, each optional member chosen apart. With billing on, the same
form sets the price of the package in the instance currency (``skeleton.billing.packages``):
the base package has a monthly price and, optional, the price of each member and of each MB
above the allowance (the MB price in millionths of the minor unit, up to six decimal places);
an add-on has only the monthly price. Usage meters are an optional part of the price. Amounts
are cleaned to ``int`` (``skeleton.common.money``, never ``float``), and every refusal comes
back on its field.
"""

from __future__ import annotations

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from skeleton.common import money
from skeleton.system import product_packages
from skeleton.web.form_widgets import ChoiceCards, MoneyInput, show_when

from .billing_forms import USAGE_MODES, AmountField, _currency, _field_key, _multiple, sellable_apps

BASE, ADDON = product_packages.BASE, product_packages.ADDON
MB_PRICE_PLACES = 6  # "R$ 0,0005": six decimal places at most (#1031, decision 7).
CODE_ATTRS = {"autocapitalize": "none", "spellcheck": "false", "autocomplete": "off"}
KIND_CARDS = ChoiceCards(
    descriptions={
        BASE: _("O pacote que a organização assina; uma organização tem um só."),
        ADDON: _("Acrescenta apps, usuários ou MB a um pacote base."),
    },
    icons={BASE: "rectangle-stack", ADDON: "plus"},
)


def billing_on() -> bool:
    return bool(getattr(settings, "SKELETON_BILLING_ENABLED", False))


def default_currency() -> str:
    return money.validate_currency(str(getattr(settings, "SKELETON_BILLING_DEFAULT_CURRENCY", "BRL") or "BRL"))


def _minor(form, name, currency):
    """An amount typed by a person, in minor units (``0`` allowed), or ``None`` when empty."""
    text = form.cleaned_data.get(name)
    if not text or name in form.errors:
        return None
    try:
        amount = money.parse_localized(text, currency)
    except ValidationError as error:
        form.add_error(name, error.messages)
        return None
    if amount < 0 or amount > 10**15:
        form.add_error(name, gettext("Informe um valor de zero para cima, como 49,90."))
        return None
    return amount


def _micros(form, name, currency):
    text = form.cleaned_data.get(name)
    if not text or name in form.errors:
        return None
    try:
        return money.parse_micros(text, currency, max_places=MB_PRICE_PLACES)
    except ValidationError as error:
        form.add_error(name, error.messages)
        return None


# Suites of a package (#1142) ----------------------------------------------------------------------------------

SUITE_PREFIX = "suite:"
OPTIONAL_PREFIX = "optional:"


def suite_choices(bundle=None):
    """``suite:<id>`` for each installed suite and ``optional:<id>:<app_id>`` for its optional members.

    A suite the package cites that is no longer installed stays offered (so saving keeps it) and
    says so; it brings no app.
    """
    from skeleton.system.app_registry import all_suites, get_app, suite_member_labels

    choices = []
    installed = set()
    for suite in all_suites():
        installed.add(suite.suite_id)
        choices.append((f"{SUITE_PREFIX}{suite.suite_id}", gettext("Suíte %(name)s") % {"name": suite.name}))
        labels = suite_member_labels(suite)
        for app_id in suite.optional:
            name = get_app(labels[app_id]).label if app_id in labels else app_id
            choices.append(
                (
                    f"{OPTIONAL_PREFIX}{suite.suite_id}:{app_id}",
                    gettext("%(suite)s › %(app)s (opcional)") % {"suite": suite.name, "app": name},
                )
            )
    for item in getattr(bundle, "suites", None) or []:
        if item["suite_id"] in installed:
            continue
        choices.append(
            (f"{SUITE_PREFIX}{item['suite_id']}", gettext("%(suite)s (não instalada)") % {"suite": item["suite_id"]})
        )
        for app_id in item.get("optional") or ():
            choices.append((f"{OPTIONAL_PREFIX}{item['suite_id']}:{app_id}", f"{item['suite_id']} › {app_id}"))
    return choices


def suite_values(entries):
    """The form values of the stored ``suites``."""
    tokens = []
    for item in entries or []:
        tokens.append(f"{SUITE_PREFIX}{item['suite_id']}")
        tokens.extend(f"{OPTIONAL_PREFIX}{item['suite_id']}:{app_id}" for app_id in item.get("optional") or ())
    return tokens


def suites_from_values(tokens):
    """``[{suite_id, optional}]`` from the checked values; an optional member needs its suite checked."""
    suites = {token.removeprefix(SUITE_PREFIX): [] for token in tokens if token.startswith(SUITE_PREFIX)}
    for token in tokens:
        if token.startswith(OPTIONAL_PREFIX):
            suite_id, _, app_id = token.removeprefix(OPTIONAL_PREFIX).partition(":")
            if suite_id not in suites:
                raise ValidationError(gettext("Marque a suíte de cada opcional escolhido."))
            suites[suite_id].append(app_id)
    return [{"suite_id": suite_id, "optional": sorted(suites[suite_id])} for suite_id in sorted(suites)]


def package_apps_choices(bundle=None):
    """The apps a package lists on its own: not libraries nor members of a suite (#1150), except stored ones."""
    from skeleton.system.app_registry import suite_of

    kept = set(getattr(bundle, "apps", None) or ())
    return [(label, name) for label, name in sellable_apps() if label in kept or suite_of(label) is None]


# Usage meters of a price ----------------------------------------------------------------------------------


def usage_fields(form, meters, kind):
    """Add the terms of each registered usage meter to ``form``; returns their sections.

    ``kind`` is the package kind, or ``None`` on a new package (both apply). An add-on only
    includes an amount ("Franquia"): billing the overage is for the base package.
    """
    sections = []
    choices = USAGE_MODES if kind != ADDON else tuple(choice for choice in USAGE_MODES if choice[0] != "bill")
    descriptions = {
        "none": gettext("Este preço não dá direito ao medidor."),
        "block": gettext("Inclui uma quantidade e para ao atingi-la."),
        "bill": gettext("Só no pacote base: inclui uma quantidade e cobra o que passar dela."),
    }
    for meter in meters:
        key = f"usage-{_field_key(meter.code)}"
        mode = f"{key}-mode"
        form.fields[mode] = forms.ChoiceField(
            label=gettext("Termos"),
            choices=choices,
            initial="none",
            widget=ChoiceCards(
                descriptions={value: descriptions[value] for value, _label in choices},
                icons={"none": "close", "block": "lock", "bill": "credit-card"},
            ),
        )
        unit = str(meter.unit_label)
        form.fields[f"{key}-included"] = show_when(
            forms.IntegerField(
                label=gettext("Incluído (%(unit)s)") % {"unit": unit},
                required=False,
                min_value=0,
                initial=0,
                help_text=gettext("Só com franquia."),
            ),
            mode,
            "block",
            "bill",
        )
        names = [mode, f"{key}-included"]
        if kind != ADDON:
            form.fields[f"{key}-unit"] = show_when(
                forms.IntegerField(
                    label=gettext("Bloco de excedente"),
                    required=False,
                    min_value=1,
                    help_text=gettext("Só ao cobrar o excedente."),
                ),
                mode,
                "bill",
            )
            form.fields[f"{key}-unit_amount"] = show_when(
                AmountField(
                    label=gettext("Valor do bloco"), required=False, help_text=gettext("Só ao cobrar o excedente.")
                ),
                mode,
                "bill",
            )
            form.fields[f"{key}-hard_cap"] = show_when(
                forms.IntegerField(
                    label=gettext("Teto"),
                    required=False,
                    min_value=0,
                    help_text=gettext("Só ao cobrar o excedente. Vazio deixa crescer sem teto."),
                ),
                mode,
                "bill",
            )
            names += [f"{key}-unit", f"{key}-unit_amount", f"{key}-hard_cap"]
        sections.append((gettext("Uso: %(meter)s") % {"meter": meter.label}, tuple(names)))
    return sections


def usage_initial(meters, usage):
    """The form values of the ``usage`` terms of a price (the current version), meter by meter."""
    values = {}
    for meter in meters:
        terms = (usage or {}).get(meter.code)
        key = f"usage-{_field_key(meter.code)}"
        if not isinstance(terms, dict):
            continue
        values[f"{key}-mode"] = "bill" if terms.get("overage") == "bill" else "block"
        values[f"{key}-included"] = terms.get("included", 0)
        if terms.get("overage") == "bill":
            values[f"{key}-unit"] = terms.get("unit")
            values[f"{key}-hard_cap"] = terms.get("hard_cap")
            values["_unit_amounts"] = {**values.get("_unit_amounts", {}), key: terms.get("unit_amount")}
    return values


def usage_terms(form, meters, kind, currency):
    """The ``usage`` terms of the price from a cleaned form; problems go on their fields."""
    data = form.cleaned_data
    usage = {}
    for meter in meters:
        key = f"usage-{_field_key(meter.code)}"
        mode = data.get(f"{key}-mode") or "none"
        if mode == "none":
            continue
        included = data.get(f"{key}-included") or 0
        if mode == "block":
            usage[meter.code] = {"included": included}
            continue
        if kind == ADDON:
            form.add_error(f"{key}-mode", gettext("Cobrar o excedente só vale para o pacote base."))
            continue
        terms = {"included": included, "overage": "bill"}
        unit = data.get(f"{key}-unit")
        if not unit and f"{key}-unit" not in form.errors:
            form.add_error(f"{key}-unit", gettext("Informe o tamanho do bloco de excedente."))
        unit_amount = _minor(form, f"{key}-unit_amount", currency)
        if not unit_amount and f"{key}-unit_amount" not in form.errors:
            form.add_error(f"{key}-unit_amount", gettext("Informe o valor do bloco de excedente."))
        cap = data.get(f"{key}-hard_cap")
        if cap is not None:
            if cap < included:
                form.add_error(f"{key}-hard_cap", gettext("O teto não pode ser menor que o incluído."))
            terms["hard_cap"] = cap
        terms.update(unit=unit, unit_amount=unit_amount)
        usage[meter.code] = terms
    return usage


# Price fields, shared by the package form and the price in another currency ------------------------------


class PriceFields:
    """The price of a package: monthly amount, member and MB above the allowance, usage meters."""

    def add_price_fields(self, *, kind, meters, currency_field, current=None):
        """Add the price fields for ``kind`` (``None``: a new package, either kind); returns the sections."""
        self.meters = list(meters)
        self.price_kind = kind
        replacing = current is not None
        if currency_field == "fixed":
            self.fields["currency"] = forms.CharField(
                label=_("Moeda"),
                disabled=True,
                initial=default_currency(),
                help_text=_("A moeda da instância."),
            )
        else:
            self.fields["currency"] = forms.CharField(
                label=_("Moeda"),
                max_length=3,
                min_length=3,
                help_text=_("Código ISO 4217, como USD."),
                widget=forms.TextInput(
                    attrs={"autocapitalize": "characters", "spellcheck": "false", "autocomplete": "off"}
                ),
            )
        if replacing:
            help_text = gettext("Um valor novo cria outra versão; as organizações atuais ficam na delas.")
        elif currency_field == "fixed":
            help_text = gettext(
                "Zero é um pacote gratuito. Vazio: o pacote fica sem preço e não pode ser contratado com a "
                "cobrança ligada."
            )
        else:
            help_text = gettext("Zero é um pacote gratuito.")
        self.fields["unit_amount"] = AmountField(
            label=_("Preço mensal"), required=currency_field != "fixed", help_text=help_text
        )
        names = [("currency", 2), ("unit_amount", 3)]
        if kind != ADDON:
            self.fields["extra_member_amount"] = AmountField(
                label=_("Preço do usuário adicional"),
                required=False,
                help_text=_("Só no pacote base. Vazio: a organização não passa dos usuários incluídos."),
            )
            self.fields["extra_storage_mb"] = forms.CharField(
                label=_("Preço do MB adicional"),
                required=False,
                max_length=20,
                widget=MoneyInput(attrs={"placeholder": "0,0005"}),
                help_text=_("Só no pacote base. Até 6 casas, como 0,0005. Vazio: para no limite de MB."),
            )
            if kind is None:
                show_when(self.fields["extra_member_amount"], "kind", BASE)
                show_when(self.fields["extra_storage_mb"], "kind", BASE)
            names += [("extra_member_amount", 3), ("extra_storage_mb", 4)]
        sections = [(gettext("Preço"), tuple(names))]
        sections += usage_fields(self, self.meters, kind)
        return sections

    def price_initial(self, price):
        """The values of the price fields from ``price`` (a ``Price``), as a person types them back."""
        if price is None:
            return {}
        currency = price.currency
        values = {"currency": currency, "unit_amount": money.format_localized(price.unit_amount, currency)}
        if price.extra_member_amount is not None:
            values["extra_member_amount"] = money.format_localized(price.extra_member_amount, currency)
        if price.extra_storage_mb_micros is not None:
            values["extra_storage_mb"] = money.format_micros(price.extra_storage_mb_micros, currency)
        usage = usage_initial(self.meters, price.usage)
        for key, amount in usage.pop("_unit_amounts", {}).items():
            if amount is not None:
                usage[f"{key}-unit_amount"] = money.format_localized(amount, currency)
        return {**values, **usage}

    def clean_price(self, kind, currency):
        """The terms of ``set_package_price`` from the cleaned form, or ``None`` without a monthly price."""
        data = self.cleaned_data
        unit_amount = _minor(self, "unit_amount", currency)
        extra_member = extra_mb = None
        if kind == BASE:
            extra_member = _minor(self, "extra_member_amount", currency)
            extra_mb = _micros(self, "extra_storage_mb", currency)
        # An add-on has no price above the allowance: what a hidden field kept is ignored.
        usage = usage_terms(self, self.meters, kind, currency)
        if unit_amount is None:
            if "unit_amount" not in self.errors and (
                extra_member is not None or extra_mb is not None or usage or data.get("extra_storage_mb")
            ):
                self.add_error("unit_amount", gettext("Informe o preço mensal para definir o resto do preço."))
            return None
        return {
            "currency": currency,
            "unit_amount": unit_amount,
            "extra_member_amount": extra_member,
            "extra_storage_mb_micros": extra_mb,
            "usage": usage,
        }

    # What the billing service refuses, on the field it is about.
    PRICE_FIELD_MAP = {"extra_storage_mb_micros": "extra_storage_mb", "bundle": None}

    def price_field_map(self):
        mapping = dict(self.PRICE_FIELD_MAP)
        first = next((name for name in self.fields if name.startswith("usage-") and name.endswith("-mode")), None)
        mapping["usage"] = first
        return mapping


# The package form ------------------------------------------------------------------------------------------


class PackageForm(PriceFields, forms.Form):
    """Create (``bundle=None``) or edit a package; with billing on, its price in the instance currency."""

    kind = forms.ChoiceField(
        label=_("Tipo"),
        choices=((BASE, _("Pacote base")), (ADDON, _("Add-on"))),
        initial=BASE,
        widget=KIND_CARDS,
        help_text=_("Não muda depois de criado."),
    )
    label = forms.CharField(label=_("Nome"), max_length=200, widget=forms.TextInput(attrs={"placeholder": "Essencial"}))
    code = forms.SlugField(
        label=_("Código"),
        max_length=64,
        help_text=_("Letras minúsculas, dígitos e hífen. Não muda depois."),
        widget=forms.TextInput(attrs={"placeholder": "essencial", **CODE_ATTRS}),
    )
    description = forms.CharField(
        label=_("Descrição"), required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 3})
    )
    included_members = forms.IntegerField(
        label=_("Usuários incluídos"),
        required=False,
        min_value=0,
        max_value=product_packages.MAX_INCLUDED_MEMBERS,
        help_text=_("Vazio: sem limite de usuários."),
    )
    included_storage_mb = forms.IntegerField(
        label=_("MB incluídos"),
        required=False,
        min_value=0,
        max_value=product_packages.MAX_INCLUDED_STORAGE_BYTES // product_packages.MB,
        help_text=_("Vazio: usa o padrão da instância."),
    )
    addon_members = forms.IntegerField(
        label=_("Usuários a mais"),
        required=False,
        min_value=0,
        max_value=product_packages.MAX_INCLUDED_MEMBERS,
        help_text=_("Somados aos do pacote base. Vazio: nenhum."),
    )
    addon_storage_mb = forms.IntegerField(
        label=_("MB a mais"),
        required=False,
        min_value=0,
        max_value=product_packages.MAX_INCLUDED_STORAGE_BYTES // product_packages.MB,
        help_text=_("Somados aos do pacote base. Vazio: nenhum."),
    )
    position = forms.IntegerField(
        label=_("Ordem"), min_value=0, max_value=2_147_483_647, initial=0, help_text=_("Menor aparece primeiro.")
    )
    is_default = forms.BooleanField(
        label=_("Padrão para organizações novas"), required=False, help_text=_("Só um pacote base.")
    )
    signup_visible = forms.BooleanField(label=_("Oferecido no cadastro"), required=False)
    is_active = forms.BooleanField(label=_("Ativo"), required=False, initial=True)
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    # Service fields of the package → form fields, by kind.
    STORAGE = {BASE: "included_storage_mb", ADDON: "addon_storage_mb"}
    MEMBERS = {BASE: "included_members", ADDON: "addon_members"}

    def __init__(self, *args, bundle=None, billing=None, meters=(), current_price=None, **kwargs):
        kwargs.setdefault("auto_id", "package_%s")
        super().__init__(*args, **kwargs)
        self.bundle = bundle
        self.billing = billing_on() if billing is None else billing
        kind = bundle.kind if bundle is not None else None
        self.fields["apps"] = _multiple(
            package_apps_choices(bundle),
            label=gettext("Apps do pacote"),
            help_text=gettext("Bibliotecas entram com as apps que dependem delas; apps de suíte, pela suíte."),
        )
        suites = suite_choices(bundle)
        if suites:
            self.fields["suites"] = _multiple(
                suites,
                label=gettext("Suítes do pacote"),
                help_text=gettext(
                    "A suíte traz os membros obrigatórios da versão instalada; marque os opcionais que o pacote inclui."
                ),
            )
        if bundle is not None:
            # The code and kind of an existing package are read only: what is posted for them is ignored.
            self.fields["code"].disabled = True
            self.fields["kind"].disabled = True
            for name in (self.MEMBERS[ADDON if kind == BASE else BASE], self.STORAGE[ADDON if kind == BASE else BASE]):
                del self.fields[name]
            if kind == ADDON:
                del self.fields["is_default"]
        else:
            for name in ("included_members", "included_storage_mb", "is_default"):
                show_when(self.fields[name], "kind", BASE)
            for name in ("addon_members", "addon_storage_mb"):
                show_when(self.fields[name], "kind", ADDON)
        sections = [
            (gettext("Pacote"), ("kind", ("label", 8), ("code", 4), "description")),
            (gettext("Apps"), ("apps", "suites") if suites else ("apps",)),
            (
                gettext("Franquia"),
                (("included_members", 4), ("addon_members", 4), ("included_storage_mb", 4), ("addon_storage_mb", 4)),
            ),
        ]
        if self.billing:
            sections += self.add_price_fields(kind=kind, meters=meters, currency_field="fixed", current=current_price)
            # What the current price says, as a person types it back; the package's values win.
            self.initial = {**self.price_initial(current_price), **self.initial}
        sections.append((gettext("Oferta"), (("position", 3), "is_default", "signup_visible", "is_active")))
        self.sections = tuple(sections)

    def clean(self):
        data = super().clean()
        kind = data.get("kind") or (self.bundle.kind if self.bundle is not None else BASE)
        try:
            suites = suites_from_values(data.get("suites") or [])
        except ValidationError as error:
            self.add_error("suites", error)
            suites = []
        members = data.get(self.MEMBERS[kind])
        storage_mb = data.get(self.STORAGE[kind])
        data["package"] = {
            "code": data.get("code"),
            "kind": kind,
            "label": data.get("label"),
            "description": data.get("description") or "",
            "apps": sorted(data.get("apps") or []),
            "suites": suites,
            "position": data.get("position") or 0,
            "included_members": members,
            "included_storage_bytes": None if storage_mb is None else storage_mb * product_packages.MB,
            "is_default": bool(data.get("is_default")) and kind == BASE,
            "signup_visible": bool(data.get("signup_visible")),
            "is_active": bool(data.get("is_active")),
        }
        if kind == ADDON and not data["package"]["apps"] and not suites and not members and not storage_mb:
            for name in ("apps", "addon_members", "addon_storage_mb"):
                if name in self.errors:
                    break
            else:
                self.add_error("apps", gettext("O add-on precisa trazer apps, usuários ou MB."))
        data["price"] = self.clean_price(kind, default_currency()) if self.billing else None
        return data

    def field_map(self):
        """What ``save_bundle`` and ``set_package_price`` refuse, on the field of this form."""
        kind = (getattr(self, "cleaned_data", None) or {}).get("kind") or (
            self.bundle.kind if self.bundle is not None else BASE
        )
        return {
            **(self.price_field_map() if self.billing else {}),
            "included_members": self.MEMBERS[kind],
            "included_storage_bytes": self.STORAGE[kind],
        }


class PackagePriceForm(PriceFields, forms.Form):
    """The price of an existing package in another currency (a new version of that currency)."""

    def __init__(self, *args, bundle, meters=(), **kwargs):
        kwargs.setdefault("auto_id", "price_%s")
        super().__init__(*args, **kwargs)
        self.bundle = bundle
        self.sections = tuple(self.add_price_fields(kind=bundle.kind, meters=meters, currency_field="typed"))

    def clean_currency(self):
        return _currency(self.cleaned_data.get("currency"))

    def clean(self):
        data = super().clean()
        currency = data.get("currency")
        data["price"] = self.clean_price(self.bundle.kind, currency) if currency else None
        return data

    def field_map(self):
        return self.price_field_map()
