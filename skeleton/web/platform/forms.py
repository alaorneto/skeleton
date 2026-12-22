"""Explicit forms of the platform area; no ModelForm and no mass assignment of identity flags."""

from django import forms
from django.contrib.auth import password_validation
from django.utils.functional import lazy
from django.utils.safestring import SafeString
from django.utils.translation import gettext, gettext_lazy

from skeleton.accounts.models import User
from skeleton.web.form_widgets import ChoiceCards, SearchSelect, SecretInput, show_when

__all__ = [
    "AppAvailabilityForm",
    "AppGrantForm",
    "AppLimitsForm",
    "AppRevokeForm",
    "SettingLockForm",
    "SettingUnlockForm",
    "LimitOverrideForm",
    "LimitOverrideRemoveForm",
    "CatalogLabelForm",
    "OrganizationAdministratorForm",
    "OrganizationCreateForm",
    "OrganizationForm",
    "PlatformUserCreateForm",
    "PlatformUserForm",
]


_password_help = lazy(password_validation.password_validators_help_text_html, SafeString)

# Someone else's identity: the browser must not fill the administrator's own email or names.
OTHER_PERSON = {"autocomplete": "off", "data-1p-ignore": "", "data-lpignore": "true"}


class PlatformUserCreateForm(forms.Form):
    """A new identity (#952): the password is new (``new-password``) and its rules show before typing."""

    sections = (
        (gettext_lazy("Dados e acesso"), ("email", "first_name", "last_name")),
        (gettext_lazy("Senha inicial"), (("password1", 12), ("password2", 12))),
    )

    email = forms.EmailField(
        label=gettext_lazy("Email"),
        max_length=254,
        widget=forms.EmailInput(attrs={**OTHER_PERSON, "placeholder": "nome@empresa.com.br"}),
    )
    first_name = forms.CharField(
        label=gettext_lazy("Nome"), max_length=150, required=False, widget=forms.TextInput(attrs=OTHER_PERSON)
    )
    last_name = forms.CharField(
        label=gettext_lazy("Sobrenome"), max_length=150, required=False, widget=forms.TextInput(attrs=OTHER_PERSON)
    )
    password1 = forms.CharField(
        label=gettext_lazy("Senha"), strip=False, widget=SecretInput(purpose="new"), help_text=_password_help()
    )
    password2 = forms.CharField(
        label=gettext_lazy("Confirmação da senha"),
        strip=False,
        widget=SecretInput(purpose="new"),
        help_text=gettext_lazy("Digite a mesma senha de novo."),
    )

    def clean(self):
        data = super().clean()
        if data.get("password1") and data.get("password1") != data.get("password2"):
            self.add_error("password2", gettext("As senhas não coincidem."))
        return data


class RevisionForm(forms.Form):
    """Confirmation pages: carries only the revision the page displayed (#226)."""

    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class PlatformUserForm(forms.Form):
    first_name = forms.CharField(label=gettext_lazy("Nome"), max_length=150, required=False)
    last_name = forms.CharField(label=gettext_lazy("Sobrenome"), max_length=150, required=False)
    is_active = forms.BooleanField(
        label=gettext_lazy("Identidade ativa"),
        required=False,
        help_text=gettext_lazy("Desativar revoga as sessões e é recusado se deixar uma organização sem administrador."),
    )
    is_staff = forms.BooleanField(label=gettext_lazy("Equipe (staff)"), required=False)
    is_superuser = forms.BooleanField(
        label=gettext_lazy("Superusuário"),
        required=False,
        help_text=gettext_lazy(
            "Equipe e superusuário juntos dão acesso à administração da plataforma. "
            "Nenhum dos dois concede acesso aos dados de organizações."
        ),
    )
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


def add_required_rule_fields(form):
    """One field per ``required`` provisioning rule (#703); returns field name → rule target."""
    from skeleton.tenancy.provisioning import required_rules, rule_targets

    targets = rule_targets()
    fields = {}
    for index, rule in enumerate(required_rules()):
        target = targets[rule.key]
        name = f"setting_{index}"
        label = f"{target.group} · {target.label}"
        if target.kind == "bool":
            form.fields[name] = forms.BooleanField(label=label, required=False)
        elif target.kind == "int":
            form.fields[name] = forms.IntegerField(label=label)
        else:
            form.fields[name] = forms.CharField(label=label, max_length=2000)
        fields[name] = target
    return fields


YES_NO = (("sim", gettext_lazy("Sim")), ("não", gettext_lazy("Não")))


def _chosen_key(form):
    return (form.data.get("key") if form.is_bound else form.initial.get("key")) or ""


def typed_value_field(kind, *, label, help_text="", required=False):
    """The value of a setting by its kind (#958): radios for yes/no, a number, a text.

    The cleaned value is always text, read by ``skeleton.tenancy.setting_locks.parse_form_value``,
    which validates it again whatever the form sent.
    """
    if kind == "bool":
        return forms.ChoiceField(
            label=label, choices=YES_NO, required=required, widget=forms.RadioSelect, help_text=help_text
        )
    if kind == "int":
        return forms.CharField(
            label=label,
            required=required,
            max_length=20,
            widget=forms.NumberInput(attrs={"step": "1"}),
            help_text=help_text,
        )
    if kind == "text":
        return forms.CharField(
            label=label,
            required=required,
            max_length=2000,
            widget=forms.Textarea(attrs={"rows": 3}),
            help_text=help_text,
        )
    return forms.CharField(label=label, required=required, max_length=2000, help_text=help_text)


def form_value(kind, value):
    """A stored value as the typed field shows it (``True`` → ``sim``)."""
    if value is None:
        return ""
    if kind == "bool":
        return "sim" if value else "não"
    return value if isinstance(value, str) else str(value)


def _setting_choices(settings):
    return [(key, f"{setting.group} · {setting.label}") for key, setting in (settings or {}).items()]


class ProvisioningRuleForm(forms.Form):
    """A rule of the policy of new organizations (#703).

    With the setting chosen (``?key=`` on the page), the value takes the control of its kind.
    """

    key = forms.ChoiceField(label=gettext_lazy("Configuração"), choices=(), widget=SearchSelect)
    mode = forms.ChoiceField(
        label=gettext_lazy("Regra"),
        choices=(("default", gettext_lazy("Valor inicial")), ("required", gettext_lazy("Informado na criação"))),
        initial="default",
        widget=ChoiceCards(
            descriptions={
                "default": gettext_lazy("A organização nasce com este valor e pode mudá-lo, se não travar."),
                "required": gettext_lazy("Quem cria a organização informa o valor no formulário."),
            },
            icons={"default": "cog", "required": "pencil"},
        ),
    )
    value = forms.CharField(label=gettext_lazy("Valor inicial"), required=False, max_length=2000)
    locked = forms.BooleanField(label=gettext_lazy("Travar na organização"), required=False)
    reason = show_when(
        forms.CharField(
            label=gettext_lazy("Motivo da trava"),
            max_length=500,
            required=False,
            help_text=gettext_lazy("Só ao travar."),
        ),
        "locked",
        "on",
    )
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, targets=None, **kwargs):
        super().__init__(*args, **kwargs)
        targets = targets or {}
        self.fields["key"].choices = _setting_choices(targets)
        target = targets.get(_chosen_key(self))
        help_text = gettext("Só na regra de valor inicial.")
        if target is None:
            help_text += " " + gettext("Escolha a configuração para ver o campo do tipo dela; sim/não liga e desliga.")
        self.fields["value"] = show_when(
            typed_value_field(target.kind if target else "str", label=gettext("Valor inicial"), help_text=help_text),
            "mode",
            "default",
        )


class ProvisioningRuleRemoveForm(forms.Form):
    key = forms.CharField(max_length=200, widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class OrganizationCreateForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=200)
    slug = forms.SlugField(
        label=gettext_lazy("Identificador"),
        max_length=63,
        help_text=gettext_lazy("Aparece no endereço."),
    )
    # An email, not a list of every identity of the installation (#311).
    owner = forms.EmailField(
        label=gettext_lazy("Email de quem administra"),
        max_length=254,
        widget=forms.EmailInput(attrs={**OTHER_PERSON, "placeholder": "nome@empresa.com.br"}),
        help_text=gettext_lazy("Precisa ser de uma pessoa que já tem conta aqui."),
    )

    def __init__(self, *args, **kwargs):
        from django.urls import reverse

        from skeleton.files.models import StorageLocation
        from skeleton.web.slug_check import slug_check_attrs

        super().__init__(*args, **kwargs)
        slug_check_attrs(self.fields["slug"], url=reverse("platform:organization-slug"))
        self._add_packages()
        self.required_rules = add_required_rule_fields(self)
        locations = StorageLocation.objects.filter(is_active=True).order_by("label")
        if locations.exists():
            # Where the organization's files live (#706); it never sees this choice.
            self.fields["storage_location"] = forms.ModelChoiceField(
                label=gettext_lazy("Local de armazenamento"),
                queryset=locations,
                required=False,
                empty_label=gettext("Armazenamento da instância"),
                initial=locations.filter(is_default=True).first(),
            )
        packages = [name for name in ("base_package", "addons") if name in self.fields]
        known = {"name", "slug", "owner", *packages}
        others = [name for name in self.fields if name not in known]
        self.sections = [
            (gettext("Organização"), [("name", 8), ("slug", 4)]),
            *([(gettext("Pacote"), packages)] if packages else []),
            (gettext("Quem administra"), ["owner"]),
            *([(gettext("Configuração"), others)] if others else []),
        ]

    def _add_packages(self):
        """The base package and the add-ons to start with (#1491); no package published, no field."""
        from skeleton.system.models import AppBundle

        from .package_text import summaries

        active = list(AppBundle.objects.filter(is_active=True).order_by("position", "label"))
        texts = summaries(active)
        base = [row for row in active if row.kind == AppBundle.Kind.BASE]
        addons = [row for row in active if row.kind == AppBundle.Kind.ADDON]
        default = next((row for row in base if row.is_default), None)
        if base:
            choices = [(row.code, row.label) for row in base]
            if default is None:
                choices.insert(0, ("", gettext("Sem pacote")))
            few = 2 <= len(choices) <= 5
            described = {row.code: texts[row.pk] for row in base}
            self.fields["base_package"] = forms.TypedChoiceField(
                label=gettext_lazy("Pacote base"),
                choices=choices
                if few
                else [(code, f"{label} · {described[code]}") if code else (code, label) for code, label in choices],
                required=False,
                coerce={row.code: row for row in base}.get,
                empty_value=None,
                initial=default.code if default is not None else "",
                widget=ChoiceCards(descriptions=described) if few else forms.Select,
                help_text=gettext_lazy("Dá para trocar depois, na página da organização."),
            )
        if addons:
            by_code = {row.code: row for row in addons}
            self.fields["addons"] = forms.TypedMultipleChoiceField(
                label=gettext_lazy("Add-ons"),
                choices=[(row.code, f"{row.label} · {texts[row.pk]}") for row in addons],
                required=False,
                coerce=by_code.get,
                widget=forms.CheckboxSelectMultiple,
            )

    def provided_settings(self):
        """The values of the platform's required rules (#703), by key, typed by the setting kind."""
        from skeleton.tenancy.setting_locks import parse_form_value

        result = {}
        for name, target in self.required_rules.items():
            raw = self.cleaned_data.get(name)
            if target.kind == "bool":
                result[target.key] = bool(raw)
            else:
                result[target.key] = parse_form_value(target, str(raw if raw is not None else ""))
        return result

    def clean_slug(self):
        from skeleton.common.hostnames import slug_problem
        from skeleton.tenancy.services import slug_messages

        value = self.cleaned_data["slug"]
        problem = slug_problem(value)
        if problem is not None:
            raise forms.ValidationError(slug_messages()[problem])
        return value

    def clean_owner(self):
        from skeleton.accounts.services import normalized_email

        user = User.objects.filter(
            email=normalized_email(self.cleaned_data["owner"]), is_active=True, account_type="human"
        ).first()
        if user is None:
            raise forms.ValidationError(gettext_lazy("Não há conta ativa com este email."))
        return user


class OrganizationForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=200)
    slug = forms.SlugField(
        label=gettext_lazy("Identificador (slug)"),
        max_length=63,
        help_text=gettext_lazy(
            "Aparece no endereço próprio da organização: ao trocá-lo, o endereço antigo deixa de funcionar."
        ),
    )
    is_active = forms.BooleanField(
        label=gettext_lazy("Organização ativa"),
        required=False,
        help_text=gettext_lazy("Inativa, ninguém consegue abrir a organização."),
    )
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def __init__(self, *args, organization=None, **kwargs):
        from django.urls import reverse

        from skeleton.web.slug_check import slug_check_attrs

        super().__init__(*args, **kwargs)
        url = reverse("platform:organization-slug")
        if organization is not None:
            url = f"{url}?organization={organization.pk}"
        slug_check_attrs(self.fields["slug"], url=url, current=organization.slug if organization else "")


class OrganizationAdministratorForm(forms.Form):
    """Designate an administrator by email; ``replace`` lists only current direct administrators."""

    email = forms.EmailField(
        label=gettext_lazy("Email da pessoa"),
        max_length=254,
        widget=forms.EmailInput(attrs={**OTHER_PERSON, "placeholder": "nome@empresa.com.br"}),
        help_text=gettext_lazy("Identidade ativa que recebe o papel de administrador da organização."),
    )
    replace = forms.TypedChoiceField(
        label=gettext_lazy("Substituir"),
        required=False,
        empty_value=None,
        help_text=gettext_lazy("Opcional: retira o papel de administrador direto desta pessoa."),
    )
    expected_version = forms.CharField(max_length=64, widget=forms.HiddenInput)

    def __init__(self, *args, administrators=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["replace"].choices = [("", gettext("Ninguém (adicionar)"))] + [
            (str(admin.user_id), admin.email) for admin in administrators if admin.direct
        ]

    def clean_email(self):
        from skeleton.accounts.services import normalized_email

        email = normalized_email(self.cleaned_data["email"])
        user = User.objects.filter(email=email, is_active=True, account_type="human").first()
        if user is None:
            raise forms.ValidationError(gettext("Não há identidade ativa com este email."))
        return user

    def clean_replace(self):
        value = self.cleaned_data.get("replace")
        return User.objects.filter(pk=value).first() if value else None


class AppAvailabilityForm(forms.Form):
    """The availability mode of one installed app (#21); ``expected_revision=0`` before the first write."""

    mode = forms.ChoiceField(
        label=gettext_lazy("Disponibilidade"),
        choices=(
            ("all", gettext_lazy("Todas as organizações")),
            ("selected", gettext_lazy("Organizações selecionadas")),
        ),
        widget=ChoiceCards(
            descriptions={
                "all": gettext_lazy("Toda organização pode ativar a app."),
                "selected": gettext_lazy("Só as organizações concedidas abaixo."),
            },
            icons={"all": "globe", "selected": "building"},
        ),
        help_text=gettext_lazy("Disponibilizar não ativa: cada organização ainda escolhe se usa a app."),
    )
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


def _grantable_organizations(granted_ids):
    from skeleton.tenancy.models import Organization

    # The default manager hides soft-deleted organizations; inactive ones cannot be granted either.
    return Organization.objects.filter(is_active=True).exclude(pk__in=granted_ids).order_by("name", "slug")


class AppGrantForm(forms.Form):
    """Grant one more organization a ``selected`` app; the picker offers only active, ungranted ones."""

    organization = forms.ModelChoiceField(
        label=gettext_lazy("Organização"), queryset=None, empty_label=gettext_lazy("Escolha…"), widget=SearchSelect
    )

    def __init__(self, *args, granted_ids=frozenset(), **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["organization"]
        field.queryset = _grantable_organizations(granted_ids)
        field.label_from_instance = lambda organization: f"{organization.name} ({organization.slug})"
        field.error_messages["invalid_choice"] = gettext("Escolha uma organização ativa que ainda não tenha a app.")


class AppLimitsForm(forms.Form):
    """What one app adds to each organization limit (#696): one field per registered metric.

    Empty or 0 is no contribution. The field names never carry the metric code itself (an app
    metric has a dot): ``limit_<n>`` in the order of the sorted codes.
    """

    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        from skeleton.common.limits import registered_limit_metrics
        from skeleton.system.limits import MAX_APP_LIMIT, metric_label

        super().__init__(*args, **kwargs)
        self.metrics: dict[str, str] = {}
        for index, code in enumerate(sorted(registered_limit_metrics())):
            name = f"limit_{index}"
            self.metrics[name] = code
            self.fields[name] = forms.IntegerField(
                label=metric_label(code),
                required=False,
                min_value=0,
                max_value=MAX_APP_LIMIT,
                help_text=gettext("Vazio ou zero não acrescenta nada."),
            )

    @classmethod
    def for_limits(cls, limits, *, revision):
        form = cls(initial={"expected_revision": revision})
        for name, code in form.metrics.items():
            form.initial[name] = limits.get(code) or None
        return form

    def limits(self) -> dict[str, int]:
        return {code: self.cleaned_data[name] for name, code in self.metrics.items() if self.cleaned_data.get(name)}


class LimitOverrideForm(forms.Form):
    """The platform's adjustment of one organization limit (#697): bonus or fixed, with a reason."""

    metric = forms.ChoiceField(label=gettext_lazy("Métrica"), choices=())
    mode = forms.ChoiceField(
        label=gettext_lazy("Ajuste"),
        choices=(("bonus", gettext_lazy("Bônus")), ("fixed", gettext_lazy("Limite fixo"))),
        initial="bonus",
        widget=ChoiceCards(
            descriptions={
                "bonus": gettext_lazy("Soma ao limite calculado pelo plano e pelas apps."),
                "fixed": gettext_lazy("Substitui o limite calculado."),
            },
            icons={"bonus": "plus", "fixed": "lock"},
        ),
    )
    value = forms.IntegerField(
        label=gettext_lazy("Valor"),
        required=False,
        min_value=1,
        max_value=2_147_483_647,
        help_text=gettext_lazy("No limite fixo, vazio é ilimitado."),
    )
    reason = forms.CharField(label=gettext_lazy("Motivo"), max_length=500)
    expires_at = forms.DateTimeField(
        label=gettext_lazy("Válido até"),
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"],
        help_text=gettext_lazy("Vazio: sem prazo. Vencido, o ajuste deixa de valer sozinho."),
    )
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        from skeleton.common.limits import registered_limit_metrics
        from skeleton.system.limits import metric_label

        super().__init__(*args, **kwargs)
        self.fields["metric"].choices = [(code, metric_label(code)) for code in sorted(registered_limit_metrics())]

    def clean(self):
        data = super().clean()
        if data.get("mode") == "bonus" and data.get("value") is None:
            self.add_error("value", gettext("Informe quanto o bônus soma ao limite."))
        return data


class LimitOverrideRemoveForm(forms.Form):
    metric = forms.CharField(max_length=100, widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class SettingLockForm(forms.Form):
    """Lock one setting of one organization (#701): the key, the value and a reason.

    With the setting chosen (``?key=`` on the page), the value takes the control of its kind.
    """

    key = forms.ChoiceField(label=gettext_lazy("Configuração"), choices=(), widget=SearchSelect)
    value = forms.CharField(label=gettext_lazy("Valor"), required=False, max_length=2000)
    reason = forms.CharField(label=gettext_lazy("Motivo"), max_length=500)
    expected_revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)

    def __init__(self, *args, settings=None, **kwargs):
        super().__init__(*args, **kwargs)
        settings = settings or {}
        self.fields["key"].choices = _setting_choices(settings)
        setting = settings.get(_chosen_key(self))
        if setting is not None and setting.kind == "frozen":
            self.fields["value"].widget = forms.HiddenInput()
            self.fields["value"].help_text = ""
        elif setting is not None:
            self.fields["value"] = typed_value_field(setting.kind, label=gettext("Valor"))
        else:
            self.fields["value"].widget = forms.Textarea(attrs={"rows": 2})
            self.fields["value"].help_text = gettext(
                "Escolha a configuração na tabela para ver o campo do tipo dela; sim/não liga e desliga, "
                "vazio no logo e no ícone trava o atual."
            )


class SettingUnlockForm(forms.Form):
    key = forms.CharField(max_length=200, widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class AppRevokeForm(forms.Form):
    organization = forms.UUIDField(widget=forms.HiddenInput)
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class CatalogLabelForm(forms.Form):
    label = forms.CharField(label=gettext_lazy("Rótulo"), max_length=200)
    description = forms.CharField(
        label=gettext_lazy("Descrição"), required=False, widget=forms.Textarea(attrs={"rows": 3})
    )
    expected_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class StorageQuotaForm(forms.Form):
    """Storage quota of one organization (#61): the default setting, a limit or unlimited."""

    MiB = 1024 * 1024

    mode = forms.ChoiceField(
        label=gettext_lazy("Cota de armazenamento"),
        choices=(
            ("default", gettext_lazy("Padrão da instância")),
            ("limited", gettext_lazy("Limite próprio")),
            ("unlimited", gettext_lazy("Ilimitada")),
        ),
        widget=ChoiceCards(
            descriptions={
                "default": gettext_lazy("Segue a cota configurada na instância."),
                "limited": gettext_lazy("Um limite só desta organização."),
                "unlimited": gettext_lazy("Sem limite de espaço."),
            },
            icons={"default": "cog", "limited": "lock", "unlimited": "globe"},
        ),
    )
    quota_mib = show_when(
        forms.IntegerField(
            label=gettext_lazy("Limite (MiB)"),
            min_value=0,
            max_value=10**9,
            required=False,
            help_text=gettext_lazy("Só para limite próprio."),
        ),
        "mode",
        "limited",
    )
    expected_revision = forms.IntegerField(min_value=1, required=False, widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        if data.get("mode") == "limited" and data.get("quota_mib") is None:
            self.add_error("quota_mib", gettext("Informe o limite."))
        return data

    def quota_bytes(self):
        data = self.cleaned_data
        return data["quota_mib"] * self.MiB if data["mode"] == "limited" else None
