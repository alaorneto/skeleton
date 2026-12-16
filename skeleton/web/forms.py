from django import forms
from django.db import models
from django.utils.translation import gettext, gettext_lazy

from skeleton.access.resources import dedicated_model
from skeleton.web import form_widgets


class ProfileForm(forms.Form):
    """The person's profile (#956): the name, then the preferences of the interface."""

    sections = (
        (gettext_lazy("Nome"), (("first_name", 6), ("last_name", 6), "display_name")),
        (gettext_lazy("Preferências"), ("timezone", "language", "color_scheme")),
    )

    first_name = forms.CharField(
        max_length=150,
        required=False,
        label=gettext_lazy("Nome"),
        widget=forms.TextInput(attrs={"autocomplete": "given-name"}),
    )
    last_name = forms.CharField(
        max_length=150,
        required=False,
        label=gettext_lazy("Sobrenome"),
        widget=forms.TextInput(attrs={"autocomplete": "family-name"}),
    )
    display_name = forms.CharField(
        max_length=150,
        required=False,
        label=gettext_lazy("Nome de exibição"),
        widget=forms.TextInput(attrs={"autocomplete": "nickname"}),
        help_text=gettext_lazy("Como você aparece para as outras pessoas. Em branco, aparecem o nome e o sobrenome."),
    )
    timezone = forms.ChoiceField(
        label=gettext_lazy("Fuso horário"),
        required=False,
        help_text=gettext_lazy("Padrão: o da organização ou o da instância."),
    )
    language = forms.ChoiceField(
        label=gettext_lazy("Idioma"),
        required=False,
        help_text=gettext_lazy("Padrão: o da organização ou o da instância."),
    )
    color_scheme = forms.ChoiceField(label=gettext_lazy("Tema"), required=False)
    user_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    profile_revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        from django.conf import settings

        from skeleton.accounts.models import ColorScheme
        from skeleton.common.timezones import time_zone_choices
        from skeleton.web.form_widgets import ChoiceCards, SearchSelect

        super().__init__(*args, **kwargs)
        # Each choice always sends a value ("Padrão" included): none of them is "(opcional)".
        timezone = self.fields["timezone"]
        timezone.widget = SearchSelect()
        timezone.choices = [("", gettext("Padrão")), *time_zone_choices()]  # Read once per process (#1167).
        timezone.marked_required = True
        language = self.fields["language"]
        language.choices = [("", gettext("Padrão")), *settings.LANGUAGES]
        language.marked_required = True
        if len(settings.LANGUAGES) < 2:  # Nothing to choose: the profile keeps its value, out of sight.
            language.widget = forms.HiddenInput()
        scheme = self.fields["color_scheme"]
        scheme.widget = ChoiceCards(
            descriptions={
                ColorScheme.SYSTEM: gettext("Claro ou escuro, como o seu dispositivo estiver."),
                ColorScheme.LIGHT: gettext("Fundo claro em qualquer horário."),
                ColorScheme.DARK: gettext("Fundo escuro, que cansa menos à noite."),
            },
            icons={ColorScheme.SYSTEM: "computer", ColorScheme.LIGHT: "sun", ColorScheme.DARK: "moon"},
        )
        scheme.choices = ColorScheme.choices
        scheme.marked_required = True


class ColorSchemeForm(forms.Form):
    """The quick switch of the user menu (#666): one of the three buttons and the profile revision."""

    color_scheme = forms.ChoiceField(required=False)
    expected_revision = forms.IntegerField(min_value=1)

    def __init__(self, *args, **kwargs):
        from skeleton.accounts.models import ColorScheme

        super().__init__(*args, **kwargs)
        self.fields["color_scheme"].choices = ColorScheme.choices


def _model_form_field(field):
    """Keep Django's constraints without ever constructing a relation select."""
    if field.is_relation:
        return forms.UUIDField(required=not field.blank, label=field.verbose_name, help_text=field.help_text)
    form_field = field.formfield()
    if form_field is None or isinstance(field, models.FileField):
        raise ValueError(f"Unsupported form field: {field.name}")
    for validator in field.validators:
        if validator not in form_field.validators:
            form_field.validators.append(validator)
    return form_field


def explicit_form(model, names, *, user, data=None, instance=None, revision=False, base=forms.Form):
    fields = {name: _model_form_field(model._meta.get_field(name)) for name in names}
    initial = {}
    if instance is not None:
        from skeleton.records.services import records_data

        projected = records_data([instance], names, user=user)[0]
        initial.update({name: projected.get(name) for name in names})
    if revision:
        fields["revision"] = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
        if instance is not None:
            initial["revision"] = instance.revision
    form_class = type("ExplicitRecordForm", (base,), fields)
    return form_class(data=data, initial=initial)


# Labels of the fields of the access resources: the core models keep Django's default verbose
# names, so the screens name them here, translatable (#174).
DEDICATED_LABELS = {
    "user": gettext_lazy("Pessoa"),
    "is_active": gettext_lazy("Ativo"),
    "code": gettext_lazy("Código"),
    "name": gettext_lazy("Nome"),
    "description": gettext_lazy("Descrição"),
    "email": gettext_lazy("E-mail"),
    "role": gettext_lazy("Papel"),
    "membership": gettext_lazy("Pessoa"),
    "group": gettext_lazy("Grupo"),
    "table": gettext_lazy("Tabela"),
    "action": gettext_lazy("Ação"),
    "record_sysid": gettext_lazy("Registro"),
}
DEDICATED_HELP = {
    ("memberships", "user"): gettext_lazy(
        "E-mail da conta de quem já fez parte da organização. Para trazer alguém novo, envie um convite."
    ),
    ("invitations", "email"): gettext_lazy("A pessoa recebe o convite neste endereço."),
    ("invitations", "name"): gettext_lazy(
        "Opcional. Aparece nas listas e vira o nome da conta que a pessoa criar pelo convite; ela pode mudar."
    ),
    ("invitations", "role"): gettext_lazy("Papel que a pessoa recebe ao aceitar o convite."),
    ("record-grants", "record_sysid"): gettext_lazy(
        "Digite parte do nome do registro, na tabela escolhida, ou cole o identificador (UUID) dele."
    ),
    ("record-grants", "membership"): gettext_lazy("Vale quando a concessão é para uma pessoa."),
    ("record-grants", "group"): gettext_lazy("Vale quando a concessão é para um grupo."),
    ("record-grants", "role"): gettext_lazy("Vale quando a concessão é para um papel."),
}
DEDICATED_PLACEHOLDERS = {
    ("memberships", "user"): "nome@empresa.com.br",
    ("invitations", "email"): "nome@empresa.com.br",
    ("invitations", "name"): "Ana Souza",
}
# Relations offered as a list of the organization's items (#948). The person of a new
# membership is not listed (there is no global identity list): it is typed by e-mail (#1076).
CHOICE_LIMIT = 500
SEARCH_THRESHOLD = 15
GRANTEES = ("membership", "group", "role")
GRANTEE_LABELS = {
    "membership": gettext_lazy("Pessoa"),
    "group": gettext_lazy("Grupo"),
    "role": gettext_lazy("Papel"),
}


def dedicated_label(model, name):
    return DEDICATED_LABELS.get(name) or model._meta.get_field(name).verbose_name


def relation_choices(model, name, *, user):
    """The options of a relation of an access resource, from the path that validates it (#948).

    ``coerce_fields`` resolves the submitted identifier with ``target_queryset``; the options come
    from that same queryset (the current organization, what the actor may administer), so the
    list never shows what the server would refuse. ``None`` when the list is too long to offer:
    the field then stays an identifier, validated the same way.
    """
    from django.core.exceptions import PermissionDenied

    from skeleton.records.references import label_field, target_queryset

    field = model._meta.get_field(name)
    try:
        queryset = target_queryset(field, user=user, source_model=model)
    except PermissionDenied:
        return []
    related = queryset.model
    if related._meta.label_lower == "sk_tenancy.membership":
        # A person by name and e-mail (#1076).
        from skeleton.web.people import person_label

        members = list(queryset.select_related("user__profile").order_by("user__email", "pk")[: CHOICE_LIMIT + 1])
        if len(members) > CHOICE_LIMIT:
            return None
        return [(str(member.pk), person_label(member.user)) for member in members]
    else:
        title = label_field(related)
        if title is None:
            return None
        rows = queryset.order_by(title, "pk").values_list("pk", title)
    rows = list(rows[: CHOICE_LIMIT + 1])
    if len(rows) > CHOICE_LIMIT:
        return None
    return [(str(pk), str(label) if label else str(pk)) for pk, label in rows]


def _choice_field(field, choices):
    widget = forms.Select if len(choices) <= SEARCH_THRESHOLD else form_widgets.SearchSelect
    return forms.TypedChoiceField(
        choices=[("", gettext("Selecione"))] + choices,
        coerce=str,
        empty_value=None,
        required=field.required,
        label=field.label,
        help_text=field.help_text,
        widget=widget,
    )


class RecordGrantForm(forms.Form):
    """A record grant goes to one person, group or role (#948): "Conceder a" and the field it asks for.

    The three targets stay fields of the form (without JavaScript all are shown); only the chosen
    one is kept, and it is required. The record is typed by its display name or its UUID (#1075):
    a name that finds one readable row of the chosen table becomes its UUID; several rows turn the
    field into the list of those rows to choose one; the service checks the row again on creation.
    ``include_read`` also grants "Ler" with "Atualizar" or "Excluir" (#1075).
    """

    user = None

    def clean(self):
        cleaned = super().clean()
        chosen = cleaned.pop("grantee", None)
        for name in GRANTEES:
            if name != chosen:
                cleaned.pop(name, None)
        if chosen in GRANTEES and not cleaned.get(chosen) and not self.has_error(chosen):
            self.add_error(chosen, gettext("Escolha a quem conceder o acesso."))
        if cleaned.get("action") == "read":
            cleaned["include_read"] = False
        self._resolve_record(cleaned)
        return cleaned

    def _resolve_record(self, cleaned):
        from uuid import UUID

        from django.core.exceptions import PermissionDenied, ValidationError

        from skeleton.access.record_targets import find_grant_records
        from skeleton.system.models import TableDefinition

        text = cleaned.get("record_sysid")
        table_id = cleaned.get("table")
        if not text or not table_id or self.has_error("record_sysid") or self.has_error("table"):
            return
        try:
            cleaned["record_sysid"] = str(UUID(str(text).strip()))
            return
        except ValueError:
            pass
        not_found = gettext("Nenhum registro com esse nome nesta tabela.")
        table = TableDefinition.objects.filter(pk=str(table_id), available=True).first()
        if table is None or self.user is None:
            self.add_error("record_sysid", not_found)
            return
        try:
            matches = find_grant_records(table, text, user=self.user)
        except ValidationError as error:
            self.add_error("record_sysid", error.messages)
            return
        except PermissionDenied:
            self.add_error("record_sysid", not_found)
            return
        if len(matches) == 1:
            cleaned["record_sysid"] = str(matches[0][0])
            return
        if not matches:
            self.add_error("record_sysid", not_found)
            return
        # Several rows share the name: the field becomes the list of them (searchable like any select).
        field = self.fields["record_sysid"]
        field.widget = form_widgets.SearchSelect(
            attrs=field.widget.attrs,
            choices=[("", gettext("Selecione"))] + [(str(pk), f"{label} · {str(pk)[:8]}") for pk, label in matches],
        )
        self.add_error("record_sysid", gettext("Mais de um registro tem esse nome. Escolha um na lista."))


def _offer_relations(form, model, fields, *, user):
    for name in fields:
        if name == "user" or not model._meta.get_field(name).is_relation:
            continue
        choices = relation_choices(model, name, user=user)
        if choices is not None:
            form.fields[name] = _choice_field(form.fields[name], choices)


def _record_grant_fields(form):
    form.fields["grantee"] = forms.ChoiceField(
        label=gettext_lazy("Conceder a"),
        choices=[(name, GRANTEE_LABELS[name]) for name in GRANTEES],
        initial="membership",
        widget=form_widgets.ChoiceCards(
            descriptions={
                "membership": gettext_lazy("Uma pessoa da organização."),
                "group": gettext_lazy("Todos os membros de um grupo."),
                "role": gettext_lazy("Quem tem o papel, agora ou depois."),
            },
            icons={"membership": "user", "group": "users", "role": "key"},
        ),
    )
    for name in GRANTEES:
        form.fields[name].required = False
        form_widgets.show_when(form.fields[name], "grantee", name)
    record = form.fields["record_sysid"]
    form.fields["record_sysid"] = forms.CharField(
        label=record.label,
        max_length=200,
        help_text=record.help_text,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false"}),
    )
    action = form.fields["action"]
    # Each action grants only itself (docs/access-control.md): "Atualizar" and "Excluir" do not
    # show the record, so the form offers "Ler" with them, checked (#1075).
    form.fields["action"] = forms.ChoiceField(
        label=action.label,
        choices=[(value, label) for value, label in action.choices if value != ""],
        initial="read",
        widget=form_widgets.ChoiceCards(
            descriptions={
                "read": gettext_lazy("Ver o registro."),
                "update": gettext_lazy("Alterar o registro. Para vê-lo, é preciso também Ler."),
                "delete": gettext_lazy("Excluir o registro. Para vê-lo, é preciso também Ler."),
            },
            icons={"read": "eye", "update": "pencil", "delete": "trash"},
        ),
    )
    form.fields["include_read"] = form_widgets.show_when(
        forms.BooleanField(
            label=gettext_lazy("Conceder também Ler"),
            required=False,
            initial=True,
            help_text=gettext_lazy(
                "Vale para Atualizar e Excluir: sem Ler, a pessoa não vê o registro nas telas para alterá-lo"
                " ou excluí-lo."
            ),
        ),
        "action",
        "update",
        "delete",
    )
    form.order_fields(["table", "record_sysid", "grantee", *GRANTEES, "action", "include_read"])


def dedicated_form(resource, *, user, data=None, instance=None):
    model, fields = dedicated_model(resource)
    if resource == "memberships" and instance is not None:
        fields = ("is_active",)
    base = RecordGrantForm if resource == "record-grants" and instance is None else forms.Form
    form = explicit_form(
        model, fields, user=user, data=data, instance=instance, revision=instance is not None, base=base
    )
    if resource == "memberships" and instance is None:
        # The account by e-mail (#1076); a UUID is still accepted. The view resolves it.
        form.fields["user"] = forms.CharField(
            max_length=254,
            widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false", "autocapitalize": "none"}),
        )
    for name in fields:
        form.fields[name].label = dedicated_label(model, name)
        help_text = DEDICATED_HELP.get((resource, name))
        if help_text:
            form.fields[name].help_text = help_text
        placeholder = DEDICATED_PLACEHOLDERS.get((resource, name))
        if placeholder:
            form.fields[name].widget.attrs["placeholder"] = placeholder
    if instance is None:
        if resource == "memberships":
            form.fields["user"].label = gettext_lazy("E-mail da pessoa")
        _offer_relations(form, model, fields, user=user)
        if resource == "record-grants":
            _record_grant_fields(form)
            form.user = user
    return form


CHANGE_PREFIX = "__change_"
# The signed draft of a new record whose formatted text has images (#1373); "__" never names a model field.
IMAGE_DRAFT = "__image_draft"


def _optional_change_required(initial):
    # Requiredness is conditional on an opt-in control, which native browser
    # validation cannot express without JS. Django still validates opted-in POSTs.
    return False


class RecordForm(forms.Form):
    def __init__(self, *args, write_only=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.write_only = tuple(write_only)
        self.unchanged = set()
        for name in self.write_only:
            self.fields[name].widget.use_required_attribute = _optional_change_required
            control = CHANGE_PREFIX + name
            self.fields[control] = forms.BooleanField(
                required=False,
                label=gettext("Alterar %(label)s") % {"label": self.fields[name].label},
                help_text=gettext("Desmarcado mantém o valor atual. Marque para substituir ou limpar."),
            )
            widget = self.fields[control].widget
            changing = self.is_bound and forms.BooleanField(required=False).clean(
                widget.value_from_datadict(self.data, self.files, control)
            )
            if not changing:
                self.unchanged.add(name)
                self.fields[name].required = False
            self.fields[name].initial = None
            self.initial.pop(name, None)

    def _clean_fields(self):
        # Skip validation as well as mutation of unchanged write-only fields.
        # Keep widgets editable for the explicit-change no-JS workflow.
        fields = self.fields
        self.fields = {name: field for name, field in fields.items() if name not in self.unchanged}
        try:
            super()._clean_fields()
        finally:
            self.fields = fields

    def clean(self):
        cleaned = super().clean()
        unknown = set(self.data) - (set(self.fields) | {"csrfmiddlewaretoken"})
        if unknown:
            raise forms.ValidationError(gettext("Campo não permitido."))
        for name in self.write_only:
            if not cleaned.get(CHANGE_PREFIX + name):
                cleaned.pop(name, None)
        return cleaned


def formatted_text_features(spec, name, item=None):
    """The Markdown features of a field of the declarative UI, or ``None`` when it is plain (#1181).

    The form, the detail and the list ask this one rule, so the editor and the display never
    disagree: ``markdown`` keeps its declared features; ``textarea`` and a ``TextField`` without a
    widget (or without a declared layout) are formatted text with every feature. Write-only fields
    (a secret never shown again), fields with choices and every other widget stay plain.
    """
    from skeleton.common.markdown import validate_features

    widget = item.widget if item is not None else None
    if widget == "markdown":
        return validate_features(item.markdown_features)
    if name not in spec.read_fields or widget not in (None, "textarea"):
        return None
    model_field = spec.model._meta.get_field(name)
    if model_field.is_relation or model_field.choices:
        return None
    if widget == "textarea" or isinstance(model_field, models.TextField):
        return validate_features(None)
    return None


def record_form(spec, *, user, data=None, instance=None, operation="edit"):
    from skeleton.records.services import records_data
    from skeleton.system.presentation import get_model_ui

    layout = get_model_ui(spec.model._meta.label_lower).form
    declared = {item.name: item for section in layout.sections for item in section.fields}
    fields = {}
    initial = {}
    readable = set(spec.read_fields)
    draft = None
    if instance is None and data is not None:
        draft = data.get(IMAGE_DRAFT) or None
    if instance is not None:
        projected = records_data([instance], tuple(name for name in spec.write_fields if name in readable), user=user)[
            0
        ]
        initial.update({name: projected.get(name) for name in spec.write_fields if name in readable})
    for name in spec.write_fields:
        model_field = spec.model._meta.get_field(name)
        field = _model_form_field(model_field)
        item = declared.get(name)
        features = formatted_text_features(spec, name, item)
        if features is not None:
            from .markdown_widget import MarkdownTextarea

            images = None
            if "image" in features:
                from skeleton.files.inline_images import upload_context

                images = upload_context(spec, name, user=user, record=instance, draft=draft)
                if images is not None and instance is None:
                    draft = images.draft  # One draft for every field of the form.
            # Keep what Django already set on the textarea (maxlength from the model field).
            field.widget = MarkdownTextarea(attrs=dict(field.widget.attrs), features=features, images=images)
        elif item is not None and item.widget == "textarea":
            field.widget = forms.Textarea(attrs=dict(field.widget.attrs))
        if item is not None:
            if item.label is not None:
                field.label = item.label
            if item.help_text is not None:
                field.help_text = item.help_text
            widgets = {
                "text": forms.TextInput,
                "number": forms.NumberInput,
                "checkbox": forms.CheckboxInput,
                "date": forms.DateInput,
                "datetime": forms.DateTimeInput,
                "time": forms.TimeInput,
                "uuid": forms.TextInput,
                "json": forms.Textarea,
                "reference": forms.TextInput,
            }
            if item.widget == "select":
                field.widget = forms.Select(choices=field.choices)
            elif item.widget not in (None, "markdown", "textarea"):
                field.widget = widgets[item.widget]()
            if item.widget == "date":
                field.widget.input_type = "date"
                field.widget.format = "%Y-%m-%d"
            elif item.widget == "datetime":
                field.widget.input_type = "datetime-local"
                field.widget.format = "%Y-%m-%dT%H:%M:%S"
                field.widget.attrs["step"] = "1"
            elif item.widget == "time":
                field.widget.input_type = "time"
                field.widget.format = "%H:%M:%S"
                field.widget.attrs["step"] = "1"
            if item.rows is not None:
                if not isinstance(field.widget, forms.Textarea):
                    raise forms.ValidationError("rows requires an editable textarea widget.")
                field.widget.attrs["rows"] = item.rows
                field.widget.attrs["data-crud-rows"] = item.rows
        fields[name] = field
    if instance is not None:
        fields["revision"] = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
        initial["revision"] = instance.revision
    elif draft is not None:
        fields[IMAGE_DRAFT] = forms.CharField(required=False, max_length=400, widget=forms.HiddenInput)
        initial[IMAGE_DRAFT] = draft
    write_only = tuple(name for name in spec.write_fields if name not in readable) if instance is not None else ()
    form_class = type("BusinessRecordForm", (RecordForm,), fields)
    return form_class(data=data, initial=initial, write_only=write_only)


def wire_values(cleaned):
    """Omit revision and change controls; unchanged write-only values are absent."""
    return {
        name: str(value.pk) if hasattr(value, "_meta") else value
        for name, value in cleaned.items()
        if name not in ("revision", IMAGE_DRAFT) and not name.startswith(CHANGE_PREFIX)
    }


def form_error(form, exc, *, field_map=None):
    """Attach a Django ``ValidationError`` (dict or list form) to a form (#910)."""
    if hasattr(exc, "error_dict"):
        mapping = field_map or {}
        for field, problems in exc.message_dict.items():
            target = mapping.get(field, field)
            form.add_error(target if target in form.fields else None, problems)
    else:
        form.add_error(None, exc.messages)


def validation_messages(exc):
    """Flatten a Django ``ValidationError`` (dict or list form) to user-facing messages (#910)."""
    if hasattr(exc, "error_dict"):
        return [message for items in exc.message_dict.values() for message in items]
    return list(exc.messages)
