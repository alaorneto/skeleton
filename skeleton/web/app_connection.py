"""How an app is connected to its provider, on the app's page (#1486): state, steps, address and key.

Everything comes from what the core already keeps: whether each secret of the organization is set
(never the value), the address of each declared webhook and when a provider last called it. The
address carries no secret: the app's verifier decides whether a call is accepted
(``docs/webhooks.md``). It says what is stored, never that the provider accepted the key, which only
the app can know. A secret of the whole instance belongs to the platform and never appears here.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy

from skeleton.system.app_secrets import MAX_SECRET_LENGTH, ORGANIZATION, secret_states, secrets_version

from .form_widgets import SecretInput

__all__ = ["AppSecretsForm", "app_connection", "organization_secrets"]


def organization_secrets(manifest: Any) -> list[Any]:
    """The secrets the organization writes; one of the instance is the platform's (#1208)."""
    return [field for field in manifest.secret_fields if field.scope == ORGANIZATION]


def printable_secret(value: str) -> None:
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise forms.ValidationError(gettext("Use só caracteres imprimíveis."))


class AppSecretsForm(forms.Form):
    """The secrets of the app, never sent back, with the version of what is stored."""

    version = forms.CharField(max_length=64, widget=forms.HiddenInput)

    def __init__(self, *args: Any, secrets: list[Any], stored: dict[str, bool], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.names = [secret.name for secret in secrets]
        for secret in secrets:
            keeps = gettext("Já gravada. Em branco, continua a mesma.") if stored.get(secret.name) else ""
            self.fields[f"secret_{secret.name}"] = forms.CharField(
                label=secret.label,
                help_text=" ".join(part for part in (secret.help_text, keeps) if part),
                required=False,
                strip=False,
                max_length=MAX_SECRET_LENGTH,
                widget=SecretInput(),
                validators=[printable_secret],
            )
        self.sections = ((None, tuple(f"secret_{name}" for name in self.names)),)

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if not self.errors and not any(self.values().values()):
            raise forms.ValidationError(gettext_lazy("Escreva a chave antes de salvar."))
        return cleaned

    def values(self) -> dict[str, str]:
        return {name: self.cleaned_data.get(f"secret_{name}") or "" for name in self.names}


def _webhook_address(request: Any, organization_id: Any, app_label: str, code: str) -> str:
    """The address on the main host of the instance: the organization's own one may be turned off."""
    path = reverse(
        "integrations:inbound-webhook",
        kwargs={"organization_id": organization_id, "app_label": app_label, "code": code},
    )
    origin = (getattr(settings, "SKELETON_PUBLIC_URL", "") or "").strip().rstrip("/")
    return origin + path if origin else request.build_absolute_uri(path)


def _last_call(app_label: str, code: str) -> Any:
    from skeleton.integrations.inbound.models import InboundDelivery

    rows = InboundDelivery.objects.filter(app_label=app_label, code=code).order_by("-created_at")
    return rows.values_list("created_at", flat=True).first()


def _steps(manifest: Any) -> list[dict[str, Any]]:
    """The declared steps, and one more for each webhook or secret of the organization none points to."""
    steps = [
        {"title": step.title, "detail": step.detail, "webhook": step.webhook, "secret": step.secret}
        for step in manifest.connection_steps
    ]
    webhooks = {step["webhook"] for step in steps}
    keys = {step["secret"] for step in steps}
    for webhook in manifest.inbound_webhooks:
        if webhook.code not in webhooks:
            title = gettext("Cole este endereço no painel do provedor")
            steps.append({"title": title, "detail": webhook.label, "webhook": webhook.code, "secret": ""})
    for secret in organization_secrets(manifest):
        if secret.name not in keys:
            title = gettext("Grave aqui: %(secret)s") % {"secret": secret.label}
            detail = gettext("Fica guardada cifrada e não aparece de novo.")
            steps.append({"title": title, "detail": detail, "webhook": "", "secret": secret.name})
    return steps


def app_connection(request: Any, organization_id: Any, manifest: Any, form: Any = None) -> dict[str, Any] | None:
    """The connection block of the page of an app, or None for one that connects to nothing."""
    secrets = organization_secrets(manifest)
    if not (secrets or manifest.inbound_webhooks or manifest.connection_steps):
        return None
    stored = secret_states(manifest.app_label) if secrets else {}
    missing = [secret.label for secret in secrets if not stored[secret.name]]
    calls = {webhook.code: _last_call(manifest.app_label, webhook.code) for webhook in manifest.inbound_webhooks}
    received = max((moment for moment in calls.values() if moment), default=None)
    steps = _steps(manifest)
    for step in steps:
        if step["webhook"]:
            step["address"] = _webhook_address(request, organization_id, manifest.app_label, step["webhook"])
            step["received"] = calls[step["webhook"]]
        step["done"] = bool(stored.get(step["secret"]) or step.get("received"))
    if missing:
        state = ("pending", gettext("Falta a chave"))
    elif received:
        state = ("active", gettext("Recebendo avisos"))
    elif secrets:
        state = ("active", gettext("Chave gravada"))
    else:
        state = ("pending", gettext("Sem avisos ainda"))
    if secrets and form is None:
        form = AppSecretsForm(initial={"version": secrets_version(manifest.app_label)}, secrets=secrets, stored=stored)
    return {
        "state": state,
        "missing": missing,
        "received": received,
        "steps": steps,
        "form": form,
        "stored": bool(stored) and not missing,
    }
