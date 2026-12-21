"""The forms of /platform/updates/ (#822): upload, plan, source, publisher and confirmation.

``skeleton.web.platform.updates`` re-exports every name, which stays the import path (#929).
"""

import re

from django import forms
from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.utils.translation import gettext, gettext_lazy

from skeleton.system.releases import (
    GITHUB_REPOSITORY,
    PUBLISHER_ID,
    PublicKeyRefused,
    public_key_fingerprint,
)
from skeleton.web.form_widgets import ChoiceCards, show_when

from .updates_text import _text


class UploadForm(forms.Form):
    package = forms.FileField(
        label=gettext_lazy("Pacote assinado (.skapp)"),
        help_text=gettext_lazy(
            "Pacote de componente (app ou núcleo) ou pacote de release, assinado por um publicador autorizado. "
            "O agente verifica assinatura e conteúdo antes de liberar o digest."
        ),
    )


PACKAGE_ACTIONS = ("install", "update", "reinstall", "core_update")


class SetPlanForm(forms.Form):
    """A plan chosen from the catalogue (#1092): a kind and its identifiers, never a set or a digest.

    The agent computes the set from its verified indexes; this form only keeps the shape closed.
    """

    FIELDS = {
        "core_step": ("version", "source_id", "scope"),
        "app_install": ("component_id", "version", "source_id"),
        "apps_update_all": (),
        "suite_install": ("suite_id", "version", "source_id"),
        "suite_update": ("suite_id", "version", "source_id"),
        "suite_uninstall": ("suite_id",),
    }
    # The optional members chosen and the dropped members kept alone (#1140): app ids, checked by the agent.
    LISTS = {"suite_install": ("optional",), "suite_update": ("optional", "keep")}

    kind = forms.ChoiceField(choices=[(kind, kind) for kind in FIELDS])
    version = forms.CharField(required=False, max_length=128)
    source_id = forms.CharField(required=False, max_length=128)
    scope = forms.ChoiceField(required=False, choices=(("", ""), ("required", "required"), ("all", "all")))
    component_id = forms.CharField(required=False, max_length=128)
    suite_id = forms.CharField(required=False, max_length=128)
    optional = forms.MultipleChoiceField(required=False)
    keep = forms.MultipleChoiceField(required=False)
    # The page sends the optional list even when no box is ticked, so "none" differs from "as installed".
    optional_sent = forms.BooleanField(required=False)
    target = forms.CharField(required=False, max_length=64)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("optional", "keep"):
            values = self.data.getlist(name) if hasattr(self.data, "getlist") else self.data.get(name) or []
            self.fields[name].choices = [(value, value) for value in values if isinstance(value, str)][:64]

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        if kind in self.FIELDS and any(not cleaned.get(name) for name in self.FIELDS[kind]):
            raise forms.ValidationError(gettext("Escolha incompleta."))
        if any(len(value) > 128 for name in ("optional", "keep") for value in cleaned.get(name) or ()):
            raise forms.ValidationError(gettext("Escolha incompleta."))
        return cleaned

    def selection(self):
        """``{kind, **identifiers}`` for ``request_set_preview``; only the fields of the kind."""
        kind = self.cleaned_data["kind"]
        selection = {"kind": kind, **{name: self.cleaned_data[name] for name in self.FIELDS[kind]}}
        for name in self.LISTS.get(kind, ()):
            values = self.cleaned_data.get(name) or []
            if values or (name == "optional" and self.cleaned_data.get("optional_sent")):
                selection[name] = sorted(values)
        return selection


class PlanForm(forms.Form):
    """The operation comes first; only the field it uses shows (packages, or the apps to take out)."""

    action = forms.ChoiceField(
        label=gettext_lazy("Operação"),
        choices=(
            ("install", gettext_lazy("Instalar")),
            ("update", gettext_lazy("Atualizar")),
            ("uninstall", gettext_lazy("Desinstalar código")),
            ("reinstall", gettext_lazy("Reinstalar código")),
            ("core_update", gettext_lazy("Atualizar núcleo")),
        ),
        widget=ChoiceCards(
            descriptions={
                "install": gettext_lazy("Uma app nova, de um pacote enviado ou buscado."),
                "update": gettext_lazy("Uma versão nova de apps já instaladas."),
                "uninstall": gettext_lazy("Retira o código de apps; os dados ficam."),
                "reinstall": gettext_lazy("Devolve o código de uma app retirada."),
                "core_update": gettext_lazy("Uma versão nova do núcleo."),
            },
            icons={
                "install": "arrow-down-tray",
                "update": "arrow-up-circle",
                "uninstall": "archive",
                "reinstall": "restore",
                "core_update": "server-stack",
            },
        ),
    )
    artifacts = show_when(
        forms.CharField(
            label=gettext_lazy("Digests dos pacotes"),
            required=False,
            widget=forms.Textarea(attrs={"rows": 2, "spellcheck": "false", "autocomplete": "off"}),
            help_text=gettext_lazy(
                "Menos na desinstalação: os SHA-256 devolvidos pelo envio ou pela busca de versões; separe por "
                "espaço ou vírgula para atualizar em conjunto."
            ),
        ),
        "action",
        *PACKAGE_ACTIONS,
    )
    app_ids = show_when(
        forms.CharField(
            label=gettext_lazy("IDs das apps a desinstalar"),
            required=False,
            help_text=gettext_lazy("Só na desinstalação. Dados e migrations históricas são preservados."),
        ),
        "action",
        "uninstall",
    )

    def clean_artifacts(self):
        values = self.cleaned_data["artifacts"].replace(",", " ").split()
        if len(values) > 32 or any(not re.fullmatch("[0-9a-f]{64}", value) for value in values):
            raise forms.ValidationError(gettext("Use digests SHA-256 retornados pelo upload."))
        return list(dict.fromkeys(values))

    def clean_app_ids(self):
        values = self.cleaned_data["app_ids"].replace(",", " ").split()
        if len(values) > 32 or any(not re.fullmatch("[a-zA-Z0-9_.-]{1,100}", value) for value in values):
            raise forms.ValidationError(gettext("ID de app inválido."))
        return list(dict.fromkeys(values))

    def clean(self):
        values = super().clean()
        if "artifacts" in self.errors or "app_ids" in self.errors:
            return values
        if values.get("action") == "uninstall":
            if values.get("artifacts"):
                self.add_error("artifacts", gettext("Desinstalação exige IDs de apps, sem pacotes."))
            if not values.get("app_ids"):
                self.add_error("app_ids", gettext("Desinstalação exige IDs de apps, sem pacotes."))
        elif values.get("action"):
            if values.get("app_ids"):
                self.add_error("app_ids", gettext("Instalação/atualização exige pacotes, sem IDs de retirada."))
            if not values.get("artifacts"):
                self.add_error("artifacts", gettext("Instalação/atualização exige pacotes, sem IDs de retirada."))
        return values


# One catalogue suggestion chosen on the plan page (#1155): ``component|version|source|upgrade``.
SUGGESTION_VALUE = re.compile(
    r"(?P<component_id>[A-Za-z0-9][A-Za-z0-9._+-]{0,127})\|(?P<version>[A-Za-z0-9][A-Za-z0-9._+-]{0,63})"
    r"\|(?P<source_id>[a-z][a-z0-9-]{0,31})\|(?P<upgrade>[01])"
)
MAX_SUGGESTIONS = 20


class SuggestionsRefused(ValueError):
    """A batch of suggestions that must not reach the agent; ``str()`` is the operator text."""


def suggestion_value(suggestion, upgrade):
    """The checkbox value of one suggestion, the inverse of :func:`parse_suggestions`."""
    return "|".join(
        (suggestion["component_id"], suggestion["version"], suggestion["source_id"], "1" if upgrade else "0")
    )


def selectable_problems(problems):
    """Problems whose suggestions carry their checkbox ``value`` and a preselection (#1155).

    The first suggestion of each problem comes checked unless another problem already checked one
    for the same component, so the default selection is always a valid batch.
    """
    chosen = set()
    result = []
    for problem in problems:
        suggestions = []
        checked_here = False
        for suggestion in problem.get("suggestions") or ():
            try:
                value = suggestion_value(suggestion, problem.get("upgrade"))
            except (KeyError, TypeError):
                continue
            if not SUGGESTION_VALUE.fullmatch(value):
                continue
            checked = not checked_here and suggestion["component_id"] not in chosen
            if checked:
                chosen.add(suggestion["component_id"])
                checked_here = True
            suggestions.append({**suggestion, "value": value, "checked": checked})
        result.append({**problem, "suggestions": suggestions})
    return result


def parse_suggestions(values):
    """The posted suggestions as ``[{component_id, version, source_id, upgrade}]``, or a refusal.

    Exact repetitions (two problems offering the same release) count once; two different releases
    of one component in one batch are refused, as are an empty or oversized batch and any value
    outside the closed shape.
    """
    if not values:
        raise SuggestionsRefused(gettext("Marque ao menos uma sugestão para incluir no plano."))
    if len(values) > MAX_SUGGESTIONS:
        raise SuggestionsRefused(gettext("Inclua no máximo %(count)d sugestões por vez.") % {"count": MAX_SUGGESTIONS})
    chosen = {}
    for value in values:
        match = SUGGESTION_VALUE.fullmatch(value) if isinstance(value, str) else None
        if match is None:
            raise SuggestionsRefused(gettext("Identificação de release inválida."))
        item = {**match.groupdict(), "upgrade": match["upgrade"] == "1"}
        previous = chosen.get(item["component_id"])
        if previous is not None and previous != item:
            raise SuggestionsRefused(
                gettext("Escolha uma única versão de %(component)s.") % {"component": item["component_id"]}
            )
        chosen[item["component_id"]] = item
    return list(chosen.values())


DIGEST_VALUE = re.compile(r"[0-9a-f]{64}")
CONFIRM_PREFIX = 12
# One divergent digest already accepted for a set (#1139): ``component|version|digest``.
ACCEPTED_VALUE = re.compile(
    r"(?P<component_id>[A-Za-z0-9][A-Za-z0-9._+-]{0,127})\|(?P<version>[A-Za-z0-9][A-Za-z0-9._+-]{0,63})\|(?P<digest>[0-9a-f]{64})"
)


class DigestAcceptForm(forms.Form):
    """The administrator's acceptance of one divergent catalogue digest (#1139).

    Everything but ``confirm`` comes back from the confirmation page and is untrusted: the agent
    downloads again and goes on only when the bytes have exactly ``found_digest``. ``retry`` says
    what continues after it: a fetch (optionally into a plan being assembled) or a catalogue set.
    """

    retry = forms.ChoiceField(choices=(("fetch", "fetch"), ("set", "set")))
    component_id = forms.CharField(max_length=128)
    version = forms.CharField(max_length=64)
    source_id = forms.RegexField(regex=r"\A[a-z][a-z0-9-]{0,31}\Z")
    publisher = forms.CharField(required=False, max_length=100)
    expected_digest = forms.RegexField(regex=r"\A[0-9a-f]{64}\Z")
    found_digest = forms.RegexField(regex=r"\A[0-9a-f]{64}\Z")
    confirm = forms.CharField(
        label=gettext_lazy("Primeiros 12 caracteres do digest encontrado"),
        max_length=64,
        widget=forms.TextInput(attrs={"autocomplete": "off", "spellcheck": "false", "class": "font-mono"}),
    )
    # A fetch into a plan being assembled (#1155) keeps the plan's action and digests.
    action = forms.CharField(required=False, max_length=16)
    artifacts = forms.CharField(required=False, max_length=32 * 65)
    # A catalogue set (#1091): its kind and identifiers, and the digests accepted before.
    set_kind = forms.ChoiceField(required=False, choices=[("", "")] + [(kind, kind) for kind in SetPlanForm.FIELDS])
    set_version = forms.CharField(required=False, max_length=128)
    set_source_id = forms.CharField(required=False, max_length=128)
    set_scope = forms.CharField(required=False, max_length=16)
    set_component_id = forms.CharField(required=False, max_length=128)
    set_suite_id = forms.CharField(required=False, max_length=128)
    # A suite plan's lists (#1140): app ids separated by spaces; set_optional_sent tells "none" from "as installed".
    set_optional = forms.CharField(required=False, max_length=64 * 129)
    set_keep = forms.CharField(required=False, max_length=64 * 129)
    set_optional_sent = forms.BooleanField(required=False)
    accepted = forms.CharField(required=False, max_length=32 * 260)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != "confirm":
                field.widget = forms.HiddenInput()

    def clean_confirm(self):
        return self.cleaned_data["confirm"].strip().lower()

    def clean(self):
        cleaned = super().clean()
        found = cleaned.get("found_digest")
        if found and cleaned.get("confirm") != found[:CONFIRM_PREFIX]:
            self.add_error("confirm", gettext("Digite exatamente os 12 primeiros caracteres do digest encontrado."))
        if found and found == cleaned.get("expected_digest"):
            raise forms.ValidationError(gettext("Os dois digests são iguais: não há divergência a aceitar."))
        if cleaned.get("retry") == "set":
            kind = cleaned.get("set_kind")
            if kind not in SetPlanForm.FIELDS or any(
                not cleaned.get(f"set_{name}") for name in SetPlanForm.FIELDS[kind]
            ):
                raise forms.ValidationError(gettext("Escolha incompleta."))
        values = (cleaned.get("accepted") or "").split()
        if len(values) > 31 or any(not ACCEPTED_VALUE.fullmatch(value) for value in values):
            raise forms.ValidationError(gettext("Digests aceitos inválidos."))
        return cleaned

    def selection(self):
        """The set to ask again, as ``request_set_preview`` takes it."""
        kind = self.cleaned_data["set_kind"]
        selection = {"kind": kind, **{name: self.cleaned_data[f"set_{name}"] for name in SetPlanForm.FIELDS[kind]}}
        for name in SetPlanForm.LISTS.get(kind, ()):
            values = (self.cleaned_data.get(f"set_{name}") or "").split()
            if values or (name == "optional" and self.cleaned_data.get("set_optional_sent")):
                selection[name] = sorted(set(values))
        return selection

    def accepted_digests(self):
        """The digests accepted before, with the one accepted now: ``[{component_id, version, digest}]``."""
        accepted = {}
        for value in (self.cleaned_data.get("accepted") or "").split():
            match = ACCEPTED_VALUE.fullmatch(value)
            accepted[match["component_id"]] = match.groupdict()
        data = self.cleaned_data
        accepted[data["component_id"]] = {
            "component_id": data["component_id"],
            "version": data["version"],
            "digest": data["found_digest"],
        }
        return list(accepted.values())


def digest_conflict(details):
    """The overridable divergent-digest detail of an agent refusal (#1139), or ``None``."""
    for detail in details or ():
        if (
            isinstance(detail, dict)
            and detail.get("code") == "catalogue_artifact_hash_conflict"
            and detail.get("overridable") is True
            and all(isinstance(detail.get(key), str) for key in ("component", "version", "source_id"))
            and DIGEST_VALUE.fullmatch(detail.get("expected_digest") or "")
            and DIGEST_VALUE.fullmatch(detail.get("found_digest") or "")
        ):
            return detail
    return None


def plan_heading(values, artifact):
    """ "Atualizar Notas para 1.4.0": the heading of a prefilled plan (#823); the action otherwise."""
    manifest = artifact.get("manifest") if isinstance(artifact, dict) else None
    manifest = manifest if isinstance(manifest, dict) else {}
    version = _text(manifest.get("version"), 64)
    if isinstance(artifact, dict) and artifact.get("kind") == "release":
        core = artifact.get("core") if isinstance(artifact.get("core"), dict) else {}
        version = _text((core.get("manifest") or {}).get("version"), 64) or version
    name = _text(manifest.get("name"), 200) or _text(manifest.get("app_id"), 200)
    action = values["action"]
    if action == "core_update" and version:
        return gettext("Atualizar o núcleo para %(version)s") % {"version": version}
    if action == "update" and name and version:
        return gettext("Atualizar %(name)s para %(version)s") % {"name": name, "version": version}
    if action == "install" and name and version:
        return gettext("Instalar %(name)s %(version)s") % {"name": name, "version": version}
    if action == "uninstall" and values["app_ids"]:
        return gettext("Retirar o código de %(apps)s") % {"apps": values["app_ids"].replace(" ", ", ")}
    return values["action_label"]


def _plan_values(form):
    """``{action, action_label, artifacts, app_ids}`` of a plan form, bound or prefilled (#823)."""
    if form.is_bound:
        raw = {name: form.data.get(name, "") for name in ("action", "artifacts", "app_ids")}
    else:
        raw = {name: form.initial.get(name, "") for name in ("action", "artifacts", "app_ids")}
    values = {
        name: " ".join(value) if isinstance(value, (list, tuple)) else str(value or "") for name, value in raw.items()
    }
    values["action_label"] = dict(form.fields["action"].choices).get(values["action"], values["action"])
    return values


class SourceForm(forms.Form):
    """A GitHub repository the agent consults (#499); keys and tokens stay in the agent file."""

    source_id = forms.RegexField(r"^[a-z][a-z0-9-]{0,31}$", label=gettext_lazy("Identificador"), max_length=32)
    repository = forms.CharField(label=gettext_lazy("Repositório do GitHub (dono/nome)"), max_length=140)
    publisher = forms.ChoiceField(label=gettext_lazy("Publicador (chave aprovada no servidor)"), choices=())
    # The only channel published: said as text on the page, not a select of one option (#958).
    channel = forms.ChoiceField(choices=(("stable", "stable"),), initial="stable", widget=forms.HiddenInput)
    private = forms.BooleanField(label=gettext_lazy("Repositório privado"), required=False)
    # Write-only (#1043): never filled back, never shown; empty keeps the token the source has.
    token = show_when(
        forms.CharField(
            label=gettext_lazy("Token de leitura desta fonte"),
            required=False,
            max_length=512,
            strip=True,
            widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "off", "spellcheck": "false"}),
            help_text=gettext_lazy(
                "Só para repositório privado: um token fine-grained do GitHub com Contents: Read-only, só neste "
                "repositório. Fica guardado pelo agente e nunca é mostrado. Em branco, mantém o token atual ou usa "
                "o padrão do servidor."
            ),
        ),
        "private",
        "on",
    )
    remove_token = forms.BooleanField(
        label=gettext_lazy("Remover o token desta fonte (passa a usar o padrão do servidor, se houver)"),
        required=False,
    )

    def __init__(self, *args, publishers=(), private_available=False, has_token=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["publisher"].choices = [(publisher, publisher) for publisher in publishers]
        if not private_available:
            del self.fields["private"]
            del self.fields["token"]
        if not has_token:
            del self.fields["remove_token"]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("token") and not cleaned.get("private"):
            self.add_error("token", gettext("O token só vale para repositório privado: marque a opção acima."))
        if cleaned.get("token") and cleaned.get("remove_token"):
            self.add_error("remove_token", gettext("Informe um token novo ou remova o atual, não os dois."))
        if cleaned.get("token") and (
            not cleaned["token"].isascii() or any(character.isspace() for character in cleaned["token"])
        ):
            self.add_error("token", gettext("Token inválido: cole o token sem espaços."))
        return cleaned

    def clean_repository(self):
        value = self.cleaned_data["repository"].strip()
        if "://" in value or value.lower().startswith(("github.com/", "www.github.com/")):
            raise forms.ValidationError(gettext("Informe só dono/nome, sem https://github.com/."))
        if not GITHUB_REPOSITORY.fullmatch(value):
            raise forms.ValidationError(gettext("Repositório inválido: use dono/nome."))
        return value


class KeyTextarea(forms.Textarea):
    """A key field that is never filled back: what was pasted (perhaps a private key) is not echoed."""

    def format_value(self, value):
        return None


# What the page says of a key it refuses (#1042); the agent refuses the same keys with the same codes.
KEY_REFUSALS = {
    "publisher_key_private": gettext_lazy(
        "Esta é uma chave privada. Ela nunca deve sair do publicador: cole só a chave pública (BEGIN PUBLIC KEY)."
    ),
    "publisher_key_not_ed25519": gettext_lazy("A chave não é Ed25519, o único tipo que assina pacotes."),
    "invalid_publisher_key": gettext_lazy("Chave pública inválida: cole o PEM completo, de BEGIN a END."),
    "publisher_fingerprint_mismatch": gettext_lazy(
        "A impressão digital confirmada não é a desta chave. Comece o cadastro de novo."
    ),
}


class PublisherForm(forms.Form):
    """An app publisher (#1042): its id and Ed25519 public key; the page then shows the fingerprint."""

    publisher_id = forms.CharField(
        label=gettext_lazy("Identificador do publicador"),
        max_length=64,
        help_text=gettext_lazy("O mesmo id que o publicador grava nos pacotes, por exemplo acme."),
    )
    public_key = forms.CharField(
        label=gettext_lazy("Chave pública Ed25519 (PEM)"),
        max_length=4096,
        widget=KeyTextarea(attrs={"rows": 5, "autocomplete": "off", "spellcheck": "false"}),
        help_text=gettext_lazy("Cole o conteúdo de BEGIN PUBLIC KEY a END PUBLIC KEY. Nunca a chave privada."),
    )

    def __init__(self, *args, reserved=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.reserved = set(reserved)

    def clean_publisher_id(self):
        value = self.cleaned_data["publisher_id"].strip()
        if not PUBLISHER_ID.fullmatch(value):
            raise forms.ValidationError(
                gettext("Identificador inválido: letras minúsculas, números, ponto, hífen ou sublinhado, até 64.")
            )
        if value in self.reserved:
            raise forms.ValidationError(
                gettext("Este publicador já está aprovado no arquivo do agente e não pode ser cadastrado aqui.")
            )
        return value

    def clean_public_key(self):
        try:
            pem, fingerprint = public_key_fingerprint(self.cleaned_data["public_key"])
        except PublicKeyRefused as exc:
            raise forms.ValidationError(KEY_REFUSALS[exc.code]) from None
        self.fingerprint = fingerprint
        return pem


class PublisherConfirmForm(forms.Form):
    """The second step: the same key, its fingerprint and the administrator's explicit check."""

    publisher_id = forms.CharField(max_length=64, widget=forms.HiddenInput)
    public_key = forms.CharField(max_length=4096, widget=forms.HiddenInput)
    fingerprint = forms.RegexField(r"^[0-9a-f]{64}$", widget=forms.HiddenInput)
    checked = forms.BooleanField(
        label=gettext_lazy("Conferi esta impressão digital com a que o publicador divulga por outro canal"),
    )

    def clean_publisher_id(self):
        value = self.cleaned_data["publisher_id"]
        if not PUBLISHER_ID.fullmatch(value):
            raise forms.ValidationError(gettext("Identificador inválido."))
        return value

    def clean(self):
        cleaned = super().clean()
        try:
            pem, fingerprint = public_key_fingerprint(cleaned.get("public_key") or "")
        except PublicKeyRefused as exc:
            raise forms.ValidationError(KEY_REFUSALS[exc.code]) from None
        if fingerprint != cleaned.get("fingerprint"):
            raise forms.ValidationError(KEY_REFUSALS["publisher_fingerprint_mismatch"])
        cleaned["public_key"] = pem
        return cleaned


class ApprovalForm(forms.Form):
    """The approval on the preview page (#1492): the digest of the plan shown, and how to run it."""

    plan_digest = forms.RegexField(regex=r"\A[0-9a-f]{64}\Z", widget=forms.HiddenInput)
    force_window = forms.BooleanField(
        required=False,
        label=gettext_lazy("Forçar janela de manutenção"),
        help_text=gettext_lazy(
            "O plano pode trocar o release nó a nó, sem tirar o site do ar. Marque para parar todos os nós juntos."
        ),
    )

    def __init__(self, *args, rolling=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not rolling:
            del self.fields["force_window"]  # Only a rolling-eligible plan in a cluster offers the choice (#682).


class ConfirmationForm(ApprovalForm):
    """The approval of a plan already kept: also the revision of its row (CAS)."""

    plan_digest = forms.CharField(widget=forms.HiddenInput)
    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class RecoveryForm(forms.Form):
    """The recovery of a failed operation from the page (#1005)."""

    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    action = forms.ChoiceField(
        label=gettext_lazy("O que fazer"),
        choices=(
            ("restore", gettext_lazy("Restaurar o backup e voltar à versão anterior")),
            ("abort", gettext_lazy("Voltar à versão anterior sem restaurar (o banco não mudou)")),
            ("complete", gettext_lazy("Concluir a atualização depois de corrigir a causa")),
        ),
    )
    acknowledge_new_writes = forms.BooleanField(
        required=False,
        label=gettext_lazy("Sei que o que foi gravado depois da liberação do tráfego pode se perder"),
        help_text=gettext_lazy("Só é exigido quando o tráfego já tinha voltado antes da falha."),
    )


class BoundedPackageUpload(FileUploadHandler):
    def __init__(self, request):
        super().__init__(request)
        self.total = 0
        self.exceeded = False

    def receive_data_chunk(self, raw_data, start):
        self.total += len(raw_data)
        if self.total > getattr(settings, "SKELETON_PACKAGE_MAX_BYTES", 128 * 1024 * 1024):
            self.exceeded = True
            raise StopUpload(connection_reset=True)
        return raw_data

    def file_complete(self, file_size):
        return None


CHECK_INTERVAL_CHOICES = (
    ("0", gettext_lazy("Desligada")),
    ("3600", gettext_lazy("A cada hora")),
    ("21600", gettext_lazy("A cada 6 horas")),
    ("43200", gettext_lazy("A cada 12 horas")),
    ("86400", gettext_lazy("Uma vez por dia")),
    ("604800", gettext_lazy("Uma vez por semana")),
)


class AgentSettingForm(forms.Form):
    """One operational setting of the agent (#1238); the agent checks the value again, this keeps the shape.

    ``reset`` gives the key back to ``agent.json``. Each key has its own fields; the others are ignored.
    """

    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    reset = forms.BooleanField(required=False, widget=forms.HiddenInput)
    auto_rollback = forms.TypedChoiceField(
        required=False,
        label=gettext_lazy("Rollback automático"),
        choices=(("true", gettext_lazy("Ligado")), ("false", gettext_lazy("Desligado"))),
        coerce=lambda value: value == "true",
    )
    update_check_interval = forms.TypedChoiceField(
        required=False, label=gettext_lazy("Verificação de atualizações"), choices=CHECK_INTERVAL_CHOICES, coerce=int
    )
    rehearsal_max_mb = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=1024 * 1024,
        label=gettext_lazy("Limite do ensaio de migração (MB)"),
        help_text=gettext_lazy("Acima desse tamanho de tabelas, a prévia diz que o ensaio foi pulado."),
    )
    recovery_paths = forms.CharField(
        required=False,
        label=gettext_lazy("Pastas recuperáveis"),
        widget=forms.Textarea(attrs={"rows": 4, "spellcheck": "false"}),
        help_text=gettext_lazy(
            "Uma pasta por linha, com o caminho completo no servidor. Entram no backup antes de cada atualização "
            "e são restauradas com ele. Pastas do agente, das versões e do sistema são recusadas."
        ),
    )
    backup_mode = forms.ChoiceField(
        required=False,
        label=gettext_lazy("Backup antes da atualização"),
        choices=(
            ("pg_dump", gettext_lazy("Interno: o agente copia o banco antes de migrar")),
            ("external", gettext_lazy("Externo: a infraestrutura mantém backup contínuo do banco")),
        ),
    )
    acknowledge_continuous_backup = forms.BooleanField(
        required=False,
        label=gettext_lazy("Confirmo que o banco tem backup contínuo com recuperação a um ponto no tempo."),
    )
    restore_point = forms.BooleanField(
        required=False,
        label=gettext_lazy("Marcar um ponto de restauração no banco antes de migrar"),
    )

    def __init__(self, *args, key, **kwargs):
        super().__init__(*args, **kwargs)
        self.key = key

    def clean(self):
        data = super().clean()
        if data.get("reset"):
            data["value"] = None
            return data
        key = self.key
        if key == "auto_rollback":
            data["value"] = data.get("auto_rollback")
        elif key == "update_check_interval":
            data["value"] = data.get("update_check_interval")
        elif key == "rehearsal_max_bytes":
            data["value"] = data["rehearsal_max_mb"] * 1024 * 1024 if data.get("rehearsal_max_mb") else None
        elif key == "recovery_paths":
            lines = [line.strip() for line in (data.get("recovery_paths") or "").splitlines() if line.strip()]
            if len(lines) > 16:
                raise forms.ValidationError(gettext("Informe no máximo 16 pastas."))
            data["value"] = lines
        elif key == "backup":
            mode = data.get("backup_mode")
            if mode not in ("pg_dump", "external"):
                raise forms.ValidationError(gettext("Escolha o modo de backup."))
            value = {"mode": mode, "restore_point": bool(data.get("restore_point"))}
            if mode == "external":
                if not data.get("acknowledge_continuous_backup"):
                    raise forms.ValidationError(
                        gettext("O backup externo exige confirmar que o banco tem backup contínuo.")
                    )
                value["acknowledge_continuous_backup"] = True
            data["value"] = value
        if data.get("value") is None and key != "recovery_paths":
            raise forms.ValidationError(gettext("Informe um valor."))
        return data
