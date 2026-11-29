"""``/platform/identity-providers/``: the platform registers each organization's IdP (#30).

Explicit forms over ``skeleton.accounts.identity_providers``; no SocialApp editor. Identity
fields appear read-only after creation and are refused if posted. Secrets are write-only: an
empty field keeps the stored value, and nothing renders them back. Every mutation requires
CSRF and a recent authentication; "Testar" writes only ``last_check_*``.
"""

from __future__ import annotations

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.form_widgets import ChoiceCards, SearchSelect, SecretInput
from skeleton.web.views import form_error

from .guards import platform_page

__all__ = ["identity_provider_check", "identity_provider_create", "identity_provider_detail", "identity_providers"]

IMMUTABLE_POST_FIELDS = {
    "provider_id",
    "protocol",
    "bound_organization",
    "issuer",
    "entity_id",
    "client_id",
    "sp_entity_id",
}


def _textarea(rows=4):
    return forms.Textarea(attrs={"rows": rows, "spellcheck": "false", "autocomplete": "off"})


def _secret(label, help_text):
    # A credential of the provider, never the administrator's own password (#952).
    return forms.CharField(
        label=label, required=False, strip=False, widget=SecretInput(purpose="service"), help_text=help_text
    )


PEM_HELP = gettext_lazy("Público, em PEM: de -----BEGIN CERTIFICATE----- a -----END CERTIFICATE-----.")


def _certificate(value):
    """A public X.509 certificate in PEM (or its bare base64 body); anything else says what is expected."""
    import base64
    import binascii

    from cryptography import x509

    text = (value or "").strip()
    if not text:
        return ""
    try:
        if "-----BEGIN" in text:
            x509.load_pem_x509_certificate(text.encode())
        else:
            x509.load_der_x509_certificate(base64.b64decode("".join(text.split()), validate=True))
    except (ValueError, binascii.Error):
        raise forms.ValidationError(
            gettext(
                "Não é um certificado X.509. Cole o certificado público em PEM, de -----BEGIN CERTIFICATE----- "
                "a -----END CERTIFICATE-----."
            )
        ) from None
    return text


def _url(label, help_text=""):
    return forms.URLField(
        label=label,
        required=False,
        assume_scheme="https",
        help_text=help_text,
        widget=forms.URLInput(attrs={"placeholder": "https://", "autocomplete": "off"}),
    )


class _SamlOptions(forms.Form):
    idp_sso_url = _url(gettext_lazy("URL de SSO do IdP"))
    idp_slo_url = _url(gettext_lazy("URL de logout do IdP"))
    idp_metadata_url = _url(gettext_lazy("URL de metadata do IdP"))
    idp_x509cert = forms.CharField(
        label=gettext_lazy("Certificado do IdP"), required=False, widget=_textarea(), help_text=PEM_HELP
    )
    sp_x509cert = forms.CharField(
        label=gettext_lazy("Certificado do SP"), required=False, widget=_textarea(), help_text=PEM_HELP
    )

    def clean_idp_x509cert(self):
        return _certificate(self.cleaned_data.get("idp_x509cert"))

    def clean_sp_x509cert(self):
        return _certificate(self.cleaned_data.get("sp_x509cert"))

    def saml_settings(self):
        data = self.cleaned_data
        idp = {
            key: data[f"idp_{key}"].strip()
            for key in ("sso_url", "slo_url", "metadata_url", "x509cert")
            if data.get(f"idp_{key}")
        }
        sp = {"x509cert": data["sp_x509cert"].strip()} if data.get("sp_x509cert") else {}
        return {"idp": idp, "sp": sp, "attribute_mapping": {}}


class _LdapOptions(forms.Form):
    bind_dn = forms.CharField(
        label=gettext_lazy("DN da service account"),
        required=False,
        max_length=500,
        widget=forms.TextInput(
            attrs={"placeholder": "cn=skeleton,ou=servicos,dc=empresa,dc=com", "autocomplete": "off"}
        ),
    )
    user_filter = forms.CharField(
        label=gettext_lazy("Filtro de usuário"),
        required=False,
        max_length=500,
        initial="(uid={username})",
        help_text=gettext_lazy("Com exatamente um {username}; o valor digitado é escapado."),
    )
    id_attribute = forms.ChoiceField(
        label=gettext_lazy("Identificador estável"),
        required=False,
        initial="entryUUID",
        choices=(("entryUUID", "entryUUID"), ("objectGUID", "objectGUID")),
        widget=ChoiceCards(
            descriptions={
                "entryUUID": gettext_lazy("OpenLDAP e a maioria dos diretórios."),
                "objectGUID": gettext_lazy("Active Directory."),
            },
            icons={"entryUUID": "database", "objectGUID": "server"},
        ),
    )
    email_attribute = forms.CharField(label=gettext_lazy("Atributo de email"), required=False, initial="mail")
    required_group_dn = forms.CharField(
        label=gettext_lazy("Grupo exigido"),
        required=False,
        max_length=500,
        help_text=gettext_lazy("DN de um grupo: só quem está nele entra."),
    )
    start_tls = forms.BooleanField(
        label=gettext_lazy("Usar StartTLS"), required=False, help_text=gettext_lazy("Só com ldap://.")
    )
    ca_bundle = forms.CharField(
        label=gettext_lazy("Arquivo da CA"),
        required=False,
        max_length=500,
        help_text=gettext_lazy("Caminho no servidor."),
    )

    LDAP_FIELDS = (
        "bind_dn",
        "user_filter",
        "id_attribute",
        "email_attribute",
        "required_group_dn",
        "start_tls",
        "ca_bundle",
    )

    def clean_ca_bundle(self):
        from skeleton.accounts.ldap.client import validate_ca_bundle

        value = (self.cleaned_data.get("ca_bundle") or "").strip()
        if not value:
            return ""
        try:
            return validate_ca_bundle(value)
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from None

    def ldap_settings(self):
        data = self.cleaned_data
        options = {name: data[name] for name in self.LDAP_FIELDS if data.get(name) not in (None, "")}
        options["start_tls"] = bool(data.get("start_tls"))
        return options


SECTIONS = (
    (gettext_lazy("Identificação"), ("name", "provider_id", "bound_organization", "enabled")),
    (
        gettext_lazy("Conexão"),
        (
            "issuer",
            "directory",
            "start_tls",
            "ca_bundle",
            "entity_id",
            "idp_sso_url",
            "idp_slo_url",
            "idp_metadata_url",
            "idp_x509cert",
        ),
    ),
    (gettext_lazy("Credenciais"), ("client_id", "bind_dn", "secret", "sp_entity_id", "sp_x509cert", "private_key")),
    (gettext_lazy("Diretório"), ("user_filter", "id_attribute", "email_attribute", "required_group_dn")),
    (gettext_lazy("Login"), ("show_on_login", "trust_verified_email")),
)


class IdentityProviderCreateForm(_SamlOptions, _LdapOptions):
    """A new provider of one protocol, chosen before the form (``?protocol=``), in sections (#958)."""

    sections = SECTIONS

    protocol = forms.ChoiceField(
        choices=(("oidc", "OpenID Connect"), ("saml", "SAML 2.0"), ("ldap", "LDAP")), widget=forms.HiddenInput
    )
    directory = forms.CharField(
        label=gettext_lazy("Servidor e base"),
        required=False,
        max_length=500,
        help_text=gettext_lazy("ldaps://servidor/dc=empresa,dc=com (ou ldap:// com StartTLS). Não muda depois."),
        widget=forms.TextInput(
            attrs={"placeholder": "ldaps://ldap.empresa.com.br/dc=empresa,dc=com", "autocomplete": "off"}
        ),
    )
    provider_id = forms.RegexField(
        label=gettext_lazy("Identificador (provider_id)"),
        regex=r"^[a-z0-9][a-z0-9_-]{0,63}$",
        max_length=64,
        help_text=gettext_lazy("Minúsculas, dígitos, _ e -. Aparece na URL de login e não muda depois."),
        widget=forms.TextInput(attrs={"autocapitalize": "none", "spellcheck": "false", "autocomplete": "off"}),
    )
    name = forms.CharField(label=gettext_lazy("Nome exibido"), max_length=200)
    bound_organization = forms.ModelChoiceField(label=gettext_lazy("Organização"), queryset=None, widget=SearchSelect)
    issuer = forms.URLField(
        label=gettext_lazy("Issuer"),
        required=False,
        assume_scheme="https",
        help_text=gettext_lazy("URL do realm; a descoberta é lida dela. Não muda depois."),
        widget=forms.URLInput(attrs={"placeholder": "https://", "autocomplete": "off"}),
    )
    entity_id = forms.CharField(
        label=gettext_lazy("Entity ID do IdP"),
        required=False,
        max_length=500,
        help_text=gettext_lazy("Não muda depois."),
    )
    client_id = forms.CharField(
        label=gettext_lazy("Client ID"),
        max_length=255,
        help_text=gettext_lazy("Não muda depois. Em SAML, o slug usado na URL de login."),
    )
    sp_entity_id = forms.CharField(
        label=gettext_lazy("Entity ID do SP"),
        required=False,
        max_length=500,
        help_text=gettext_lazy("Não muda depois."),
    )
    secret = _secret(gettext_lazy("Segredo do cliente"), gettext_lazy("Guardado cifrado; não é mostrado de novo."))
    private_key = _secret(gettext_lazy("Chave privada do SP"), gettext_lazy("Guardada cifrada."))
    show_on_login = forms.BooleanField(label=gettext_lazy("Mostrar na tela de login"), required=False, initial=True)
    trust_verified_email = forms.BooleanField(
        label=gettext_lazy("Confiar no email verificado pelo provedor"),
        required=False,
        help_text=gettext_lazy(
            "Só quando o provedor atesta o email; sem isso, a confirmação local continua obrigatória."
        ),
    )

    def __init__(self, *args, protocol="oidc", **kwargs):
        from skeleton.tenancy.models import Organization

        super().__init__(*args, **kwargs)
        self.fields["protocol"].initial = protocol
        field = self.fields["bound_organization"]
        field.queryset = Organization.objects.filter(is_active=True).order_by("name")
        field.label_from_instance = lambda organization: f"{organization.name} ({organization.slug})"
        saml, ldap = tuple(_SamlOptions.base_fields), tuple(_LdapOptions.base_fields)
        hidden = {
            "oidc": ("entity_id", "sp_entity_id", "private_key", "directory", *saml, *ldap),
            "saml": ("issuer", "secret", "directory", *ldap),
            "ldap": ("issuer", "entity_id", "sp_entity_id", "private_key", "client_id", *saml),
        }
        for name in hidden[protocol]:
            self.fields.pop(name, None)
        if protocol == "ldap":
            self.fields["secret"].label = gettext("Senha da service account")

    def service_data(self):
        data = dict(self.cleaned_data)
        protocol = data["protocol"]
        values = {
            name: data[name]
            for name in (
                "protocol",
                "provider_id",
                "name",
                "bound_organization",
                "show_on_login",
                "trust_verified_email",
            )
        }
        if protocol != "ldap":
            values["client_id"] = data["client_id"]
        if protocol == "ldap":
            values.update(directory=data["directory"], secret=data["secret"], settings=self.ldap_settings())
        elif protocol == "oidc":
            values.update(issuer=data["issuer"], secret=data["secret"])
        else:
            values.update(
                entity_id=data["entity_id"],
                sp_entity_id=data["sp_entity_id"],
                private_key=data["private_key"],
                settings=self.saml_settings(),
            )
        return values


class IdentityProviderEditForm(_SamlOptions, _LdapOptions):
    """What changes after creation; the identity (id, organization, issuer, client) is read only."""

    sections = SECTIONS

    name = forms.CharField(label=gettext_lazy("Nome exibido"), max_length=200)
    enabled = forms.BooleanField(
        label=gettext_lazy("Ativo"), required=False, help_text=gettext_lazy("Desligado, ninguém entra por ele.")
    )
    show_on_login = forms.BooleanField(label=gettext_lazy("Mostrar na tela de login"), required=False)
    trust_verified_email = forms.BooleanField(
        label=gettext_lazy("Confiar no email verificado pelo provedor"), required=False
    )
    secret = _secret(gettext_lazy("Novo segredo do cliente"), gettext_lazy("Em branco mantém o atual."))
    private_key = _secret(gettext_lazy("Nova chave privada do SP"), gettext_lazy("Em branco mantém a atual."))
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def __init__(self, *args, protocol="oidc", **kwargs):
        super().__init__(*args, **kwargs)
        saml, ldap = tuple(_SamlOptions.base_fields), tuple(_LdapOptions.base_fields)
        drop = {
            "oidc": ("private_key", *saml, *ldap),
            "saml": ("secret", *ldap),
            "ldap": ("private_key", *saml),
        }[protocol]
        for name in drop:
            self.fields.pop(name, None)
        if protocol == "ldap":
            self.fields["secret"].label = gettext("Nova senha da service account")
        self.protocol = protocol

    def service_data(self):
        data = dict(self.cleaned_data)
        values = {name: data[name] for name in ("name", "enabled", "show_on_login", "trust_verified_email")}
        for secret in ("secret", "private_key"):
            if data.get(secret):
                values[secret] = data[secret]
        if self.protocol == "saml":
            values["settings"] = self.saml_settings()
        elif self.protocol == "ldap":
            values["settings"] = self.ldap_settings()
        return values


def _row(sysid):
    from skeleton.accounts.models import IdentityProvider

    row = IdentityProvider.objects.select_related("bound_organization").filter(pk=sysid).first()
    if row is None:
        raise Http404
    return row


def _edit_initial(row):
    idp = (row.settings or {}).get("idp", {})
    sp = (row.settings or {}).get("sp", {})
    return {
        "name": row.name,
        "enabled": row.enabled,
        "show_on_login": row.show_on_login,
        "trust_verified_email": row.trust_verified_email,
        "expected_revision": row.revision,
        **{f"idp_{key}": idp.get(key, "") for key in ("sso_url", "slo_url", "metadata_url", "x509cert")},
        "sp_x509cert": sp.get("x509cert", ""),
        **{name: (row.settings or {}).get(name, "") for name in _LdapOptions.LDAP_FIELDS if row.protocol == "ldap"},
    }


@platform_page
@require_safe
def identity_providers(request):
    from skeleton.accounts.models import IdentityProvider

    rows = IdentityProvider.objects.select_related("bound_organization").order_by("provider_id")
    return render(
        request,
        "skeleton/web/platform/identity_providers.html",
        {"platform_section": "identity-providers", "rows": rows},
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def identity_provider_create(request):
    from skeleton.accounts.identity_providers import create_identity_provider

    protocol = request.GET.get("protocol") or request.POST.get("protocol") or "oidc"
    if protocol not in ("oidc", "saml", "ldap"):
        raise Http404
    form = IdentityProviderCreateForm(request.POST if request.method == "POST" else None, protocol=protocol)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    row = create_identity_provider(actor=request.user, data=form.service_data())
            except ValidationError as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, f"Provedor {row.provider_id} cadastrado.")
                return redirect("platform:identity-provider", sysid=row.pk)
        else:
            status = 400
    return render(
        request,
        "skeleton/web/platform/form.html",
        {
            "platform_section": "identity-providers",
            "form": form,
            "title": "Novo provedor " + {"oidc": "OIDC", "saml": "SAML", "ldap": "LDAP"}[protocol],
            "eyebrow": "Provedores de identidade",
            "description": "A identidade (provider_id, organização, issuer ou entity ID e client ID) não muda depois. "
            "Segredos são guardados cifrados e não aparecem de novo.",
            "submit_label": "Cadastrar provedor",
            "cancel_url": reverse("platform:identity-providers"),
        },
        status=status,
    )


def _detail_page(request, row, form, *, status=200):
    return render(
        request,
        "skeleton/web/platform/identity_provider.html",
        {"platform_section": "identity-providers", "row": row, "form": form},
        status=status,
    )


@platform_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def identity_provider_detail(request, sysid):
    from skeleton.accounts.identity_providers import update_identity_provider

    row = _row(sysid)
    if request.method != "POST":
        return _detail_page(request, row, IdentityProviderEditForm(initial=_edit_initial(row), protocol=row.protocol))
    form = IdentityProviderEditForm(request.POST, protocol=row.protocol)
    if IMMUTABLE_POST_FIELDS & set(request.POST):
        form.is_valid()
        form.add_error(None, "A identidade do provedor não pode ser alterada; cadastre outro provedor.")
        return _detail_page(request, row, form, status=400)
    if not form.is_valid():
        return _detail_page(request, row, form, status=400)
    try:
        with transaction.atomic():
            row = update_identity_provider(
                actor=request.user,
                provider_id=row.pk,
                data=form.service_data(),
                expected_revision=form.cleaned_data["expected_revision"],
            )
    except (ValidationError, ConcurrentUpdate) as exc:
        status = form_error(form, exc)
        return _detail_page(request, _row(sysid), form, status=status)
    messages.success(request, "Provedor atualizado.")
    return redirect("platform:identity-provider", sysid=row.pk)


@platform_page
@require_POST
@transaction.atomic
def identity_provider_check(request, sysid):
    from skeleton.accounts.identity_providers import check_identity_provider

    row = _row(sysid)
    code = check_identity_provider(actor=request.user, provider_id=row.pk)
    if code == "ok":
        messages.success(request, gettext("Teste concluído: o provedor respondeu como esperado."))
    else:
        messages.error(request, gettext("Teste sem sucesso: %(code)s.") % {"code": code})
    return redirect(reverse("platform:identity-provider", kwargs={"sysid": row.pk}))
