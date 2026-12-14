"""Form controls of the interface (#944), public to apps (``skeleton.system.import_boundary``).

Every control is a plain HTML control first: radio cards are radios, every ``<select>`` becomes a
field one types in to filter its options (#996) while the select stays the control sent, the
reveal button only flips ``type=password``, and conditional fields are
always submitted and validated by the server. ``site.js`` adds the behaviour progressively, and
the page works the same without JavaScript (docs/ui-design.md, "Formulários").
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.html import conditional_escape
from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext_lazy as _

from skeleton.common import money
from skeleton.web.live_search import LiveOption

__all__ = [
    "ChoiceCards",
    "LiveChoiceField",
    "LiveMultipleChoiceField",
    "LiveSearch",
    "LiveSearchMultiple",
    "MissingPrerequisite",
    "MoneyField",
    "MoneyInput",
    "SearchSelect",
    "SearchSelectMultiple",
    "SecretInput",
    "require_prerequisite",
    "show_when",
]


class ChoiceCards(forms.RadioSelect):
    """Radio cards for a choice among two to five options (#950): icon, title and one-line text.

    ``descriptions`` and ``icons`` map each value (as text) to the line that helps to decide and
    to an icon name of ``components/icon.html``. The group is a ``fieldset`` (``use_fieldset``),
    each card a ``label`` around its radio, so keyboard and screen readers get a radio group.
    """

    template_name = "skeleton/web/widgets/choice_cards.html"
    option_template_name = "skeleton/web/widgets/choice_card_option.html"

    def __init__(
        self,
        attrs: dict[str, Any] | None = None,
        choices: Iterable[Any] = (),
        *,
        descriptions: Mapping[str, Any] | None = None,
        icons: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(attrs, choices)
        self.descriptions = dict(descriptions or {})
        self.icons = dict(icons or {})

    def __deepcopy__(self, memo: dict[int, Any]) -> ChoiceCards:
        copy = super().__deepcopy__(memo)
        copy.descriptions = dict(self.descriptions)
        copy.icons = dict(self.icons)
        return copy

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):  # type: ignore[no-untyped-def]
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        key = "" if value is None else str(value)
        option["description"] = self.descriptions.get(key, "")
        option["icon"] = self.icons.get(key, "")
        return option


class SecretInput(forms.PasswordInput):
    """A secret that is never sent back to the page (#952), with the right ``autocomplete``.

    ``purpose``: ``"service"`` for a credential that is not the person's own (database role,
    SMTP, provider keys: the browser must neither fill nor save it), ``"new"`` for a new password
    of the person and ``"current"`` for the password they type to sign in. ``site.js`` adds the
    show/hide button from ``data-reveal``.
    """

    AUTOCOMPLETE = {"service": "off", "new": "new-password", "current": "current-password"}

    def __init__(self, attrs: dict[str, Any] | None = None, *, purpose: str = "service") -> None:
        if purpose not in self.AUTOCOMPLETE:
            raise ValueError("SecretInput purpose must be service, new or current.")
        base = {
            "autocomplete": self.AUTOCOMPLETE[purpose],
            "spellcheck": "false",
            "autocapitalize": "none",
            "data-reveal": "",
            "data-reveal-show": _("Mostrar"),
            "data-reveal-hide": _("Ocultar"),
        }
        if purpose == "service":
            # Password managers that ignore autocomplete=off honour these.
            base.update({"data-1p-ignore": "", "data-lpignore": "true"})
        super().__init__({**base, **(attrs or {})}, render_value=False)


def _searchable(attrs: dict[str, Any] | None) -> dict[str, Any]:
    return {"data-combobox": "", **(attrs or {})}


def _plain(value: Any) -> str:
    """``stringformat:'s'``: a plain ``str``, so a ``SafeString`` value is escaped like any other."""
    return "%s" % value  # noqa: UP031 - str() and format() would keep a SafeString unescaped.


def _attrs(attrs: Mapping[str, Any]) -> str:
    """``django/forms/widgets/attrs.html`` in Python: ``False`` left out, ``True`` bare, the rest ``="…"``."""
    parts = []
    for name, value in attrs.items():
        if value is False:
            continue
        parts.append(" " + conditional_escape(name))
        if value is not True:
            parts.append('="' + conditional_escape(_plain(value)) + '"')
    return "".join(parts)


class _OptionsInPython:
    """Draw a ``select`` and its options in Python (#1167), byte for byte what Django's templates draw.

    Django renders one template per option: the 600 time zones took about 11 ms against 1.6 ms here,
    measured on a development machine, and the gap grows with the load of the server.
    Here every name, value, label and group is escaped as the templates do (``conditional_escape``;
    a value goes through ``%s`` first, like ``stringformat:'s'``). A subclass with other templates
    keeps Django's rendering.
    """

    template_name: str
    option_template_name: str

    def render(self, name: str, value: Any, attrs: dict[str, Any] | None = None, renderer: Any = None) -> SafeString:
        if (
            self.template_name != forms.Select.template_name
            or self.option_template_name != forms.Select.option_template_name
        ):
            return super().render(name, value, attrs, renderer)  # type: ignore[misc]
        widget = self.get_context(name, value, attrs)["widget"]  # type: ignore[attr-defined]
        parts = ['<select name="', conditional_escape(widget["name"]), '"', _attrs(widget["attrs"]), ">"]
        for group_name, group_choices, _index in widget["optgroups"]:
            if group_name:
                parts.append('\n  <optgroup label="' + conditional_escape(group_name) + '">')
            for option in group_choices:
                parts.append('\n  <option value="' + conditional_escape(_plain(option["value"])) + '"')
                parts.append(_attrs(option["attrs"]) + ">" + conditional_escape(option["label"]) + "</option>\n")
            if group_name:
                parts.append("\n  </optgroup>")
        parts.append("\n</select>")
        return mark_safe("".join(parts))  # noqa: S308 - every part above is escaped


class SearchSelect(_OptionsInPython, forms.Select):
    """A ``select`` marked as a long list (#953), its options drawn in Python (#1167).

    Every ``select`` is searchable in the field itself (#996), so this widget only marks the list as
    long: ``form_layout`` gives the field the room left on its row. Use it for any list long enough
    to cost: the HTML is the one ``forms.Select`` draws, without one template per option.
    """

    def __init__(self, attrs: dict[str, Any] | None = None, choices: Iterable[Any] = ()) -> None:
        super().__init__(_searchable(attrs), choices)


class SearchSelectMultiple(_OptionsInPython, forms.SelectMultiple):
    """The multiple choice of ``SearchSelect``."""

    def __init__(self, attrs: dict[str, Any] | None = None, choices: Iterable[Any] = ()) -> None:
        super().__init__(_searchable(attrs), choices)


class _LiveOptions:
    """A ``select`` whose options come from the server while the person types (#1348).

    ``data-combobox-source`` turns the combobox of #996 into its server mode (``site.js``): the term
    goes by ``POST`` with the CSRF token to ``source``, a route of the app answered by
    ``skeleton.web.live_search.live_search_response``. The ``select`` holds only the current choices
    and the suggestions the field gives (``LiveChoiceField``); a choice found by the search becomes
    one of its options. ``details`` (value -> detail line) is drawn as ``data-detail``.
    """

    def __init__(self, attrs: dict[str, Any] | None = None, *, source: str = "", choices: Iterable[Any] = ()) -> None:
        super().__init__(attrs, choices)  # type: ignore[call-arg]
        self.source = source
        self.details: dict[str, str] = {}

    def get_context(self, name: str, value: Any, attrs: dict[str, Any] | None) -> dict[str, Any]:
        context = super().get_context(name, value, attrs)  # type: ignore[misc]
        if self.source:
            context["widget"]["attrs"]["data-combobox-source"] = str(self.source)
        return context

    def create_option(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        option = super().create_option(*args, **kwargs)  # type: ignore[misc]
        detail = self.details.get(_plain(option["value"]))
        if detail:
            option["attrs"] = {**option["attrs"], "data-detail": detail}
        return option


class LiveSearch(_LiveOptions, forms.Select):
    """One choice searched on the server (#1348); see ``LiveChoiceField``."""


class LiveSearchMultiple(_LiveOptions, forms.SelectMultiple):
    """Several choices searched on the server (#1348); see ``LiveMultipleChoiceField``."""


Resolver = Callable[[Sequence[str]], Iterable[LiveOption]]
Suggester = Callable[[], Iterable[LiveOption]]


class _LiveBoundField(forms.BoundField):
    """Fill the widget with the current choices (and the suggestions) right before drawing it."""

    def as_widget(self, widget: Any = None, attrs: Any = None, only_initial: bool = False) -> SafeString:
        self.field.prepare_widget(self.value())  # type: ignore[attr-defined]
        return super().as_widget(widget, attrs, only_initial)


class _LiveField(forms.Field):
    """What both live fields share: the source, ``resolve`` and the suggestions.

    ``resolve(values)`` receives the values sent (or the initial ones) and returns the
    ``LiveOption`` of each one **the actor may choose**, through the app's services: a value it does
    not return is refused, and is not drawn. It is called once per form for the values it needs.
    ``suggest()``, optional, gives options shown before anything is typed (the most recent, the
    favourites), at most a handful.
    """

    default_error_messages = {"invalid_choice": _("Escolha uma opção da lista.")}

    def __init__(
        self,
        *,
        source: str,
        resolve: Resolver,
        suggest: Suggester | None = None,
        placeholder: str | None = None,
        **kwargs: Any,
    ) -> None:
        self.resolve = resolve
        self.suggest = suggest
        self.placeholder = placeholder
        self._resolved: dict[str, LiveOption] = {}
        super().__init__(**kwargs)
        self.widget.source = source

    def __deepcopy__(self, memo: dict[int, Any]) -> Any:
        result = super().__deepcopy__(memo)
        result._resolved = {}
        return result

    def get_bound_field(self, form: forms.BaseForm, field_name: str) -> forms.BoundField:
        return _LiveBoundField(form, self, field_name)

    def options_for(self, values: Iterable[str]) -> list[LiveOption]:
        """The options of ``values`` the actor may choose, in the order given (one call to ``resolve``)."""
        wanted = [value for value in dict.fromkeys(str(value) for value in values) if value]
        missing = [value for value in wanted if value not in self._resolved]
        if missing:
            for option in self.resolve(missing):
                if str(option.value) in missing:
                    self._resolved[str(option.value)] = option
        return [self._resolved[value] for value in wanted if value in self._resolved]

    def _values(self, value: Any) -> list[str]:
        if value in self.empty_values:
            return []
        items = value if isinstance(value, (list, tuple)) else [value]
        return [str(item).strip() for item in items if item not in self.empty_values and str(item).strip()]

    def prepare_widget(self, value: Any) -> None:
        chosen = self.options_for(self._values(value))
        seen = {option.value for option in chosen}
        suggested = [option for option in (self.suggest() if self.suggest else ()) if option.value not in seen]
        options = [*chosen, *suggested]
        choices: list[tuple[str, str]] = [(option.value, option.label) for option in options]
        if not isinstance(self.widget, forms.SelectMultiple):
            choices.insert(0, ("", self.placeholder or _("Digite para buscar")))
        self.widget.choices = choices
        self.widget.details = {option.value: option.detail for option in options if option.detail}


class LiveChoiceField(_LiveField):
    """One choice whose options are searched on the server (#1348). The cleaned value is the ``str`` value.

    ``source`` is the URL of the app's search route (``live_search_response``); ``resolve`` checks
    the value sent (see ``_LiveField``). Without JavaScript the field is a ``select`` of the current
    choice and the suggestions.
    """

    widget = LiveSearch

    def to_python(self, value: Any) -> str:
        return "" if value in self.empty_values else str(value).strip()

    def validate(self, value: str) -> None:
        super().validate(value)
        if value and not self.options_for([value]):
            raise ValidationError(self.error_messages["invalid_choice"], code="invalid_choice")


class LiveMultipleChoiceField(_LiveField):
    """Several choices whose options are searched on the server (#1348): a list of ``str`` values, in
    the order sent and without repeats. ``max_choices`` limits how many."""

    widget = LiveSearchMultiple
    default_error_messages = {
        "invalid_list": _("Envie uma lista de valores."),
        "max_choices": _("Escolha no máximo %(max)d opções."),
    }

    def __init__(self, *, max_choices: int | None = None, **kwargs: Any) -> None:
        self.max_choices = max_choices
        super().__init__(**kwargs)

    def to_python(self, value: Any) -> list[str]:
        if value in self.empty_values:
            return []
        if not isinstance(value, (list, tuple)):
            raise ValidationError(self.error_messages["invalid_list"], code="invalid_list")
        return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))

    def validate(self, value: list[str]) -> None:
        if self.required and not value:
            raise ValidationError(self.error_messages["required"], code="required")
        if self.max_choices is not None and len(value) > self.max_choices:
            raise ValidationError(
                self.error_messages["max_choices"], code="max_choices", params={"max": self.max_choices}
            )
        if len(self.options_for(value)) != len(value):
            raise ValidationError(self.error_messages["invalid_choice"], code="invalid_choice")

    def has_changed(self, initial: Any, data: Any) -> bool:
        if self.disabled:
            return False
        return set(self._values(initial)) != set(self._values(data))


def show_when(field: forms.Field, controller: str, *values: str) -> forms.Field:
    """Show ``field`` only while the field ``controller`` has one of ``values`` (#953).

    Only presentation: the field is always submitted, and the form's ``clean`` decides what it
    means for each choice. Without JavaScript the field stays visible, so its help text should
    say when it applies.
    """
    if not controller or not values:
        raise ValueError("show_when needs the controlling field and at least one value.")
    field.widget.attrs["data-show-when"] = controller + "=" + "|".join(values)
    return field


@dataclass(frozen=True, slots=True)
class MissingPrerequisite:
    """Notice shown in place of a required choice field with no available options (#1107).

    Set ``action_url`` only after verifying server-side that the current actor may open the
    destination; when ``action_url`` is empty, ``ask`` explains whom to contact instead.
    """

    missing: Any
    action_url: str = ""
    action_label: Any = ""
    ask: Any = ""


def require_prerequisite(field: forms.Field, prerequisite: MissingPrerequisite | None) -> forms.Field:
    """Attach (or clear) a ``MissingPrerequisite`` notice on a form field (#1107)."""
    if prerequisite is not None and not isinstance(prerequisite, MissingPrerequisite):
        raise TypeError("prerequisite must be a MissingPrerequisite instance or None.")
    field.missing_prerequisite = prerequisite  # type: ignore[attr-defined]
    return field


class MoneyInput(forms.TextInput):
    """An amount typed with comma for cents (#954): numeric keyboard and ``0,00`` as the example."""

    def __init__(self, attrs: dict[str, Any] | None = None) -> None:
        super().__init__({"inputmode": "decimal", "autocomplete": "off", "placeholder": "0,00", **(attrs or {})})


class MoneyField(forms.Field):
    """An amount of ``currency`` cleaned to an ``int`` of the minor unit (``skeleton.common.money``).

    Accepts ``1.234,56``, ``1234,56`` and ``1234.56``; shows the initial value as ``1.234,56``.
    ``min_value`` (minor units) refuses smaller amounts; ``None`` allows negatives.
    """

    widget = MoneyInput
    default_error_messages = {"min_value": _("Informe um valor de pelo menos %(minimum)s.")}

    def __init__(self, *, currency: str, min_value: int | None = 0, **kwargs: Any) -> None:
        self.currency = money.validate_currency(currency)
        self.min_value = min_value
        super().__init__(**kwargs)

    def prepare_value(self, value: Any) -> Any:
        if type(value) is int:
            return money.format_localized(value, self.currency)
        return value

    def to_python(self, value: Any) -> int | None:
        if value in self.empty_values or (isinstance(value, str) and not value.strip()):
            return None
        if type(value) is int:
            return value
        try:
            return money.parse_localized(str(value), self.currency)
        except ValidationError as error:
            raise forms.ValidationError(error.messages) from None

    def validate(self, value: Any) -> None:
        super().validate(value)
        if value is not None and self.min_value is not None and value < self.min_value:
            raise forms.ValidationError(
                self.error_messages["min_value"],
                code="min_value",
                params={"minimum": money.format_localized(self.min_value, self.currency)},
            )
