"""Setting locks of one organization (#701) and the policy of new organizations (#703, #929)."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.views import form_error

from .guards import platform_page
from .helpers import _model

# --------------------------------------------------------------------------- setting locks (#701)


def _setting_display(setting, value):
    if setting.kind == "frozen":
        return gettext("enviado") if value else gettext("nenhum")
    if setting.kind == "bool":
        return gettext("sim") if value else gettext("não")
    if setting.kind == "text":
        from skeleton.tenancy.business_hours import format_holidays, format_hours

        return (format_hours if setting.key.endswith("business_hours") else format_holidays)(value) or "—"
    return "—" if value in (None, "") else str(value)


def _setting_locks_page(request, organization, *, form=None, error=None, status=200):
    from itertools import groupby

    from skeleton.tenancy.setting_locks import lockable_settings, settings_overview

    from .forms import SettingLockForm

    rows = settings_overview(actor=request.user, organization=organization)
    groups = [
        {
            "label": group,
            "rows": [
                {
                    "key": row.setting.key,
                    "label": row.setting.label,
                    "current": _setting_display(row.setting, row.current),
                    "lock": row.lock,
                    "locked": _setting_display(row.setting, row.lock.value) if row.lock else "",
                }
                for row in items
            ],
        }
        for group, items in groupby(rows, key=lambda row: row.setting.group)
    ]
    chosen = request.GET.get("key")
    lock = next((row.lock for row in rows if row.setting.key == chosen and row.lock), None)
    initial = {"key": chosen, "expected_revision": lock.revision if lock else 0}
    if lock is not None:
        initial["reason"] = lock.reason
    row = next((row for row in rows if row.setting.key == chosen), None)
    if row is not None and row.setting.kind in ("bool", "int", "str"):
        from .forms import form_value

        initial["value"] = form_value(row.setting.kind, lock.value if lock else row.current)
    return render(
        request,
        "skeleton/web/platform/organization_settings.html",
        {
            "platform_section": "organizations",
            "subject": organization,
            "groups": groups,
            "form": form or SettingLockForm(initial=initial, settings=lockable_settings()),
            "error": error,
        },
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_setting_locks(request, sysid):
    """Lock or unlock settings of one organization; the value is written to the organization."""
    from skeleton.tenancy.setting_locks import lock_setting, lockable_settings, parse_form_value, unlock_setting

    from .forms import SettingLockForm, SettingUnlockForm

    organization = get_object_or_404(_model("sk_tenancy.Organization").objects, pk=sysid)
    if request.method != "POST":
        return _setting_locks_page(request, organization)
    if request.POST.get("action") == "unlock":
        unlock = SettingUnlockForm(request.POST)
        if not unlock.is_valid():
            return _setting_locks_page(request, organization, error=gettext("Pedido inválido."), status=400)
        try:
            with transaction.atomic():
                unlock_setting(
                    actor=request.user,
                    organization=organization,
                    key=unlock.cleaned_data["key"],
                    expected_revision=unlock.cleaned_data["expected_revision"],
                )
        except ConcurrentUpdate:
            detail = gettext("A trava mudou desde que a página foi aberta. Revise antes de destravar.")
            return _setting_locks_page(request, organization, error=detail, status=409)
        messages.success(request, gettext("Configuração destravada: a organização pode mudá-la de novo."))
        return redirect("platform:organization-settings", sysid=organization.pk)
    settings = lockable_settings()
    form = SettingLockForm(request.POST, settings=settings)
    if not form.is_valid():
        return _setting_locks_page(request, organization, form=form, status=400)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            value = parse_form_value(settings[data["key"]], data["value"])
            lock_setting(
                actor=request.user,
                organization=organization,
                key=data["key"],
                value=value,
                reason=data["reason"],
                expected_revision=data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _setting_locks_page(request, organization, form=form, status=status)
    messages.success(request, gettext("Configuração travada."))
    return redirect("platform:organization-settings", sysid=organization.pk)


# --------------------------------------------------------------------------- policy of new organizations (#703)


def _policy_page(request, *, form=None, error=None, status=200):
    from skeleton.tenancy.provisioning import rule_targets, rules

    from .forms import ProvisioningRuleForm

    targets = rule_targets()
    rows = [
        {
            "rule": rule,
            "target": targets.get(rule.key),
            "value": "—" if rule.value in (None, "") else rule.value,
        }
        for rule in rules()
    ]
    chosen = request.GET.get("key")
    rule = next((row["rule"] for row in rows if row["rule"].key == chosen), None)
    initial = {"key": chosen, "expected_revision": rule.revision if rule else 0, "mode": "default"}
    if rule is not None:
        from .forms import form_value

        target = targets.get(rule.key)
        value = form_value(target.kind, rule.value) if target else rule.value
        initial.update(mode=rule.mode, value=value, locked=rule.locked, reason=rule.reason)
    return render(
        request,
        "skeleton/web/platform/organization_policy.html",
        {
            "platform_section": "organizations",
            "rows": rows,
            "form": form or ProvisioningRuleForm(initial=initial, targets=targets),
            "error": error,
        },
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def organization_policy(request):
    """The rules every new organization receives; ``action=apply`` queues one for the existing ones."""
    from skeleton.tenancy.provisioning import enqueue_apply, remove_rule, rule_targets, rules, save_rule
    from skeleton.tenancy.setting_locks import parse_form_value

    from .forms import ProvisioningRuleForm, ProvisioningRuleRemoveForm

    if request.method != "POST":
        return _policy_page(request)
    action = request.POST.get("action")
    if action in ("remove", "apply"):
        chosen = ProvisioningRuleRemoveForm(request.POST)
        if not chosen.is_valid():
            return _policy_page(request, error=gettext("Pedido inválido."), status=400)
        key, revision = chosen.cleaned_data["key"], chosen.cleaned_data["expected_revision"]
        try:
            with transaction.atomic():
                if action == "remove":
                    remove_rule(actor=request.user, key=key, expected_revision=revision)
                else:
                    rule = next((rule for rule in rules() if rule.key == key and rule.revision == revision), None)
                    if rule is None:
                        raise ConcurrentUpdate("Provisioning rule changed.")
                    enqueue_apply(actor=request.user, rule=rule)
        except ConcurrentUpdate:
            return _policy_page(request, error=gettext("A regra mudou. Atualize a página."), status=409)
        except ValidationError as exc:
            return _policy_page(request, error=" ".join(exc.messages), status=400)
        messages.success(
            request,
            gettext("Regra removida.")
            if action == "remove"
            else gettext("Aplicação às organizações existentes agendada."),
        )
        return redirect("platform:organization-policy")
    targets = rule_targets()
    form = ProvisioningRuleForm(request.POST, targets=targets)
    if not form.is_valid():
        return _policy_page(request, form=form, status=400)
    data = form.cleaned_data
    try:
        with transaction.atomic():
            target = targets[data["key"]]
            value = None
            if data["mode"] == "default" and (data["value"] or target.kind == "bool"):
                value = parse_form_value(target, data["value"])
            save_rule(
                actor=request.user,
                key=data["key"],
                mode=data["mode"],
                value=value,
                locked=data["locked"],
                reason=data["reason"],
                expected_revision=data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _policy_page(request, form=form, status=status)
    messages.success(request, gettext("Regra salva: vale para as organizações criadas a partir de agora."))
    return redirect("platform:organization-policy")
