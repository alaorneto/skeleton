"""The self-service signup of an organization (#715, #1039) at /organizations/new/: 404 while it is off.

The person chooses a base package and add-ons (cards, #956) and, with billing on, may type a
voucher; the summary below them is rendered by the server from ``skeleton.billing.quote`` (the
monthly total, the allowance, the prices above it, the discount and the first invoice). Without
JavaScript: the button "Atualizar resumo" (``action=preview``) only recomputes the page with
what was marked (200, nothing created), "Criar organização" (``action=create``) validates and
creates. Errors come back on their fields with 400 and what was typed.

``/organizations/new/start/?bundle=&addons=`` (#1474) is the "contract" button of a public page: it
keeps the codes offered now in the session and leads to the signup, through the account or the
login when the person has not signed in. The choice only marks the form: no price, no permission
and nothing created come from that address, which is why a plain link may use it.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html_join
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.tenancy import signup

from .form_widgets import ChoiceCards
from .slug_check import slug_check_attrs, slug_check_response

CHOICE_KEY = "organization_signup_choice"
PREVIEW = "preview"
CREATE = "create"


class AddonCards(ChoiceCards):
    """Cards with a checkbox each: any number of add-ons, the same look as the base package's cards."""

    allow_multiple_selected = True
    input_type = "checkbox"

    def use_required_attribute(self, initial: Any) -> bool:
        return False

    def value_omitted_from_data(self, data: Any, files: Any, name: str) -> bool:
        return False  # An unmarked checkbox is not sent: never "omitted".


class SignupForm(forms.Form):
    """Organization, base package, add-ons, voucher and terms (the last two only with billing on)."""

    name = forms.CharField(
        label=gettext_lazy("Nome da organização"),
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "Empresa Exemplo", "autocomplete": "organization"}),
    )
    slug = forms.SlugField(
        label=gettext_lazy("Identificador"),
        max_length=63,
        widget=forms.TextInput(
            attrs={"placeholder": "empresa-exemplo", "spellcheck": "false", "autocapitalize": "none"}
        ),
        help_text=gettext_lazy("Minúsculas, números e hífen."),
    )
    bundle = forms.ChoiceField(label=gettext_lazy("Escolha o pacote base"), choices=())
    addons = forms.MultipleChoiceField(label=gettext_lazy("Escolha os add-ons que quiser"), choices=(), required=False)
    voucher = forms.CharField(
        label=gettext_lazy("Código do voucher"),
        max_length=40,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false", "autocapitalize": "characters"}),
        help_text=gettext_lazy("O desconto aparece no resumo."),
    )
    accept_terms = forms.BooleanField(
        label=gettext_lazy("Aceito os termos de contratação"),
        required=False,
        help_text=gettext_lazy("Os valores e as datas são os do resumo."),
    )

    def __init__(self, *args, bundles=(), addons=(), billing=False, cards=None, **kwargs):
        super().__init__(*args, **kwargs)
        cards = cards or {}
        for name, items in (("bundle", bundles), ("addons", addons)):
            field = self.fields[name]
            field.choices = [(item.code, cards.get(item.code, (item.label, ""))[0]) for item in items]
            widget = ChoiceCards if name == "bundle" else AddonCards
            field.widget = widget(
                choices=field.choices,
                descriptions={item.code: cards.get(item.code, ("", ""))[1] for item in items},
                icons={item.code: "cube" for item in items},
            )
        if not addons:
            del self.fields["addons"]
        if not billing:
            del self.fields["voucher"]
            del self.fields["accept_terms"]
        # The sensible choice comes marked: the platform's default package, else the first one.
        default = default_bundle(bundles)
        if default is not None:
            self.fields["bundle"].initial = default.code
        slug_check_attrs(self.fields["slug"], url=reverse("web:organization-signup-slug"))
        self.sections = (
            (gettext("Organização"), (("name", 7), ("slug", 5))),
            (gettext("Pacotes"), ("bundle", "addons")),
            (gettext("Voucher e termos"), (("voucher", 6), "accept_terms")),
        )


def default_bundle(bundles):
    return next((item for item in bundles if item.is_default), bundles[0] if bundles else None)


def _members_limit(*packages) -> int | None:
    """How many members packages without their own allowance bring, from the per-app amounts (#696)."""
    from skeleton.common.limits import combine
    from skeleton.system.bundles import bundle_apps
    from skeleton.system.limits import MEMBERS, base_for
    from skeleton.system.models import AppAvailability

    amounts = [
        int((limits or {}).get(MEMBERS, 0) or 0)
        for limits in AppAvailability.objects.filter(
            app_label__in={label for package in packages for label in bundle_apps(package)}
        ).values_list("limits", flat=True)
    ]
    return combine(base_for(MEMBERS), [amount for amount in amounts if amount])


def _members_line(bundle) -> str:
    limit = _members_limit(bundle)
    if limit is None:
        return gettext("Usuários sem limite")
    return ngettext("%(count)s usuário", "%(count)s usuários", limit) % {"count": limit}


def _amount(amount: int, currency: str) -> str:
    from .templatetags.billing import price

    return str(price(amount, currency))


def _space(value: int) -> str:
    from .templatetags.billing import space

    return str(space(value))


def _card(bundle, price, *, currency: str, labels: dict[str, str]) -> tuple[str, str]:
    """``(title, text)`` of a package's card: its price per month, what it includes and its apps."""
    from skeleton.system.product_packages import bundle_apps

    base = bundle.kind == "base"
    title = bundle.label
    if currency:
        if price is None:
            title = gettext("%(name)s · sem preço") % {"name": bundle.label}
        else:
            pattern = (
                gettext("%(name)s · %(amount)s por mês") if base else gettext("%(name)s · mais %(amount)s por mês")
            )
            title = pattern % {"name": bundle.label, "amount": _amount(price.unit_amount, currency)}
    members, storage = bundle.included_members, bundle.included_storage_bytes
    includes = []
    if members:
        text = ngettext("%(count)s usuário", "%(count)s usuários", members)
        includes.append(text % {"count": members})
    elif base:
        includes.append(_members_line(bundle))
    if storage:
        includes.append(_space(storage))
    parts = [bundle.description.strip()] if bundle.description and bundle.description.strip() else []
    if includes:
        text = f" {gettext('e')} ".join(includes)
        parts.append(f"{text}." if base else gettext("Mais %(what)s.") % {"what": text})
    apps = [labels.get(label, label) for label in bundle_apps(bundle)]
    if apps:
        parts.append(f"{', '.join(apps)}.")
    extras = _extra_prices(price, currency) if base and currency else ""
    if extras:
        parts.append(extras)
    return title, format_html_join("", '<span class="block">{}</span>', ((part,) for part in parts))


def _extra_prices(price, currency: str) -> str:
    """What goes over the allowance costs, in one line; empty when the base package does not sell it."""
    from .templatetags.billing import price_gb

    found = []
    if getattr(price, "extra_member_amount", None) is not None:
        found.append(gettext("%(amount)s por usuário") % {"amount": _amount(price.extra_member_amount, currency)})
    if getattr(price, "extra_storage_mb_micros", None) is not None:
        found.append(gettext("%(amount)s por GB") % {"amount": price_gb(price.extra_storage_mb_micros, currency)})
    return gettext("O que passar: %(prices)s.") % {"prices": ", ".join(found)} if found else ""


def _allowance(members: int | None, storage_bytes: int | None) -> str:
    """The allowance of the chosen packages in one sentence."""
    people = (
        gettext("usuários sem limite")
        if members is None
        else ngettext("%(count)s usuário", "%(count)s usuários", members) % {"count": members}
    )
    storage = gettext("o espaço padrão da instalação") if storage_bytes is None else _space(storage_bytes)
    return gettext("Inclui %(people)s e %(storage)s.") % {"people": people, "storage": storage}


def _app_labels() -> dict[str, str]:
    from skeleton.system.app_registry import all_apps

    return {manifest.app_label: manifest.label or manifest.app_label for manifest in all_apps()}


def _chosen(form, bundles, addons):
    """The base package, the add-ons and the voucher marked on the page (offered ones only), for the summary."""
    data = form.data if form.is_bound else {}
    by_code = {item.code: item for item in bundles}
    if form.is_bound:
        marked = set(data.getlist("addons")) if hasattr(data, "getlist") else set()
        code = str(data.get("bundle", ""))
    else:  # What the public page chose (#1474), marked in the form.
        marked = set(form.initial.get("addons") or ())
        code = str(form.initial.get("bundle") or "")
    bundle = by_code.get(code) or default_bundle(bundles)
    chosen = [item for item in addons if item.code in marked]
    voucher = str(data.get("voucher", "") or "").strip()[:40]
    return bundle, chosen, voucher


def _summary(form, bundles, addons, *, billing: bool, currency: str):
    """The summary of what is marked: a ``Quote`` with billing on, the packages and allowance without it."""
    from skeleton.system.product_packages import Packages, included_members, included_storage_bytes

    bundle, chosen, voucher = _chosen(form, bundles, addons)
    if bundle is None:
        return None
    if not billing:
        packages = Packages(base=bundle, addons=tuple(chosen))
        storage = included_storage_bytes(packages)
        members = included_members(packages)
        return {
            "names": [bundle.label, *(item.label for item in chosen)],
            "included_members": members if members is not None else _members_limit(bundle, *chosen),
            "included_storage_bytes": storage,
        }
    from skeleton.billing.quote import quote

    now = timezone.now()
    try:
        return quote(base=bundle, addons=chosen, currency=currency, voucher_code=voucher, now=now)
    except ValidationError as refused:
        problems = refused.error_dict if hasattr(refused, "error_dict") else {None: refused.error_list}
        if form.is_bound:
            for field, errors in problems.items():
                if field not in form.errors:
                    form.add_error(field if field in form.fields else None, errors)
        if "voucher" in problems:
            return quote(base=bundle, addons=chosen, currency=currency, now=now)
        return None


def _stored_choice(request) -> dict[str, Any]:
    value = request.session.get(CHOICE_KEY)
    return value if isinstance(value, dict) else {}


@never_cache
@require_safe
def organization_signup_start(request):
    """Keep the package a public page offered and go on to the signup (#1474); public, creates nothing."""
    from allauth.account.adapter import get_adapter
    from django.contrib.auth.views import redirect_to_login
    from django.utils.http import urlencode

    from skeleton.tenancy.signup_offers import choice_of

    if not signup.enabled():
        raise Http404
    target = reverse("web:organization-signup")
    choice = choice_of(request.GET.get("bundle", ""), request.GET.getlist("addons"))
    if choice.bundle or choice.addons:
        request.session[CHOICE_KEY] = {"bundle": choice.bundle, "addons": list(choice.addons)}
    else:
        request.session.pop(CHOICE_KEY, None)
    if request.user.is_authenticated:
        return redirect(target)
    if get_adapter(request).is_open_for_signup(request):
        return redirect(f"{reverse('account_signup')}?{urlencode({'next': target})}")
    return redirect_to_login(target)


def continue_signup(request):
    """The way back to the signup for who has a choice in the session and has not seen it there yet.

    Confirming the email may end at the first page of the system instead of the signup. Once the
    person has seen the signup, the first page is a page again.
    """
    choice = _stored_choice(request)
    if not choice or choice.get("seen") or not signup.eligible(request.user):
        return None
    return redirect("web:organization-signup")


@login_required
@require_http_methods(["GET", "POST"])
def organization_signup(request):
    if not signup.enabled():
        raise Http404
    bundles = signup.signup_bundles()
    addons = signup.signup_addons()
    billing = signup.billing_enabled()
    currency = ""
    prices: dict[Any, Any] = {}
    if billing:
        from skeleton.billing.engine import default_currency
        from skeleton.billing.packages import current_price

        currency = default_currency()
        prices = {item.pk: current_price(item, currency) for item in [*bundles, *addons]}
    labels = _app_labels()
    cards = {
        item.code: _card(item, prices.get(item.pk), currency=currency, labels=labels) for item in [*bundles, *addons]
    }
    choice = _stored_choice(request)
    offered = {item.code for item in [*bundles, *addons]}
    initial: dict[str, Any] = {}
    if choice.get("bundle") in offered:
        initial["bundle"] = choice["bundle"]
    initial["addons"] = [code for code in choice.get("addons") or [] if code in offered]
    if choice and not choice.get("seen"):
        request.session[CHOICE_KEY] = {**choice, "seen": True}
    form = SignupForm(
        request.POST or None, bundles=bundles, addons=addons, billing=billing, cards=cards, initial=initial
    )
    status = 200
    unavailable = signup.unavailable_reason()
    action = request.POST.get("action", CREATE) if request.method == "POST" else ""
    if request.method == "POST" and unavailable is not None:
        status = 409
    elif action == PREVIEW:
        form.is_valid()
        # Only recompute: what the person has not finished typing is not an error yet.
        for name in [name for name in form.errors if name not in ("bundle", "addons", "voucher")]:
            del form.errors[name]
    elif request.method == "POST":
        if form.is_valid():
            data = form.cleaned_data
            try:
                result = signup.signup_organization(
                    user=request.user,
                    name=data["name"],
                    slug=data["slug"],
                    bundle_code=data["bundle"],
                    addon_codes=data.get("addons") or (),
                    voucher_code=data.get("voucher") or "",
                    accept_terms=bool(data.get("accept_terms")),
                )
            except PermissionDenied as exc:
                form.add_error(None, str(exc))
                status = 403
            except ValidationError as exc:
                from skeleton.web.forms import form_error

                form_error(form, exc)
                status = 400
            else:
                request.session.pop(CHOICE_KEY, None)
                home = reverse("web:dashboard", kwargs={"organization_id": result.organization.pk})
                if result.invoice_id is not None:
                    return _checkout(request, result, home)
                return redirect(home)
        else:
            status = 400
    summary = _summary(form, bundles, addons, billing=billing, currency=currency) if unavailable is None else None
    allowance = ""
    if summary is not None:
        members = summary["included_members"] if isinstance(summary, dict) else summary.included_members
        storage = summary["included_storage_bytes"] if isinstance(summary, dict) else summary.included_storage_bytes
        allowance = _allowance(members, storage)
    return render(
        request,
        "skeleton/web/signup.html",
        {
            "form": form,
            "bundles": bundles,
            "billing": billing,
            "summary": summary,
            "allowance": allowance,
            "unavailable": unavailable,
            "remaining": signup.remaining(request.user),
        },
        status=status,
    )


@login_required
@require_safe
def organization_signup_slug(request):
    """Whether the typed identifier is free (#765); closed like the signup page."""
    if not signup.enabled():
        raise Http404
    return slug_check_response(request)


def _checkout(request, result, home):
    """A first invoice to pay (no free months): the hosted checkout, opened after the commit."""
    from skeleton.service_api.billing import BillingService
    from skeleton.tenancy.context import tenant_context

    try:
        with tenant_context(organization_id=result.organization.pk, actor=request.user, source="http:signup"):
            link = BillingService().checkout(
                actor=request.user, invoice_id=result.invoice_id, return_url=request.build_absolute_uri(home)
            )
    except Exception:  # noqa: BLE001 - the organization exists; the person pays from the billing page.
        return redirect(home)
    return redirect(link.url)
