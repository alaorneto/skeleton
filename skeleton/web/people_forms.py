"""Forms of the people, group, role and record access screens (#1485).

The options come from the path that validates them (``target_queryset``): the current
organization and only what the actor may hand out. The services check everything again.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

from django import forms
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy

from skeleton.access import overview
from skeleton.web.form_widgets import ChoiceCards, LiveMultipleChoiceField, SearchSelect, SearchSelectMultiple
from skeleton.web.live_search import LiveOption

CARD_LIMIT = 8


def display_name(user: Any) -> str:
    """The person's name for a title or a sentence; without one, the e-mail."""
    from django.core.exceptions import ObjectDoesNotExist

    try:
        name = user.profile.display_name
    except ObjectDoesNotExist:
        name = ""
    return (name or "").strip() or user.get_full_name().strip() or user.email


def ordered_roles(roles: Iterable[Any]) -> list[Any]:
    """The organization's own roles first, then the ones of the system, "Membro" last."""
    return sorted(roles, key=lambda role: (role.is_builtin, role.code == "member", role.name.casefold()))


def all_roles() -> list[Any]:
    from skeleton.access.models import Role

    return ordered_roles(Role.objects.all())


def all_groups() -> list[Any]:
    from skeleton.access.models import AccessGroup

    return list(AccessGroup.objects.order_by("name", "pk"))


def role_field(roles: Sequence[Any], *, label: Any, required: bool = True, help_text: Any = "") -> forms.ChoiceField:
    """One role: cards with a line of what each allows while they fit, else a searchable list."""
    lines = overview.role_lines(roles)
    choices = [(str(role.pk), role.name) for role in roles]
    if len(roles) <= CARD_LIMIT:
        widget: forms.Widget = ChoiceCards(
            descriptions={str(role.pk): lines[role.pk] for role in roles},
            icons={str(role.pk): "shield" if role.is_builtin else "key" for role in roles},
        )
    else:
        choices = [("", gettext("Selecione")), *((value, f"{name} · {lines[UUID(value)]}") for value, name in choices)]
        widget = SearchSelect()
    return forms.ChoiceField(label=label, choices=choices, required=required, widget=widget, help_text=help_text)


def many_field(items: Sequence[Any], *, label: Any, help_text: Any = "") -> forms.MultipleChoiceField:
    return forms.MultipleChoiceField(
        label=label,
        choices=[(str(item.pk), item.name) for item in items],
        required=False,
        help_text=help_text,
        widget=SearchSelectMultiple(),
    )


def chosen(items: Iterable[Any], values: Iterable[str]) -> list[Any]:
    wanted = {str(value) for value in values if value}
    return [item for item in items if str(item.pk) in wanted]


class MemberAccessForm(forms.Form):
    """The roles and groups of a person; ``first`` asks for one role by cards when they have no access yet."""

    version = forms.CharField(max_length=64, widget=forms.HiddenInput)

    def __init__(self, *args: Any, first: bool = False, person: str = "", **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.role_options, self.group_options = all_roles(), all_groups()
        self.first = first
        if first:
            # "Membro" gives no access: it is what the person already has.
            offered = [role for role in self.role_options if not (role.is_builtin and role.code == "member")]
            self.fields["role"] = role_field(
                offered, label=gettext("O que %(person)s vai fazer") % {"person": person}, required=False
            )
        else:
            self.fields["roles"] = many_field(self.role_options, label=gettext_lazy("Papéis"))
        self.fields["groups"] = many_field(self.group_options, label=gettext_lazy("Grupos"))
        self.sections = ((None, ("role", "groups")) if first else (None, (("roles", 6), ("groups", 6))),)  # type: ignore[assignment]

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean() or {}
        if self.first and not self.errors and not cleaned.get("role") and not cleaned.get("groups"):
            self.add_error(None, gettext("Escolha um papel ou um grupo."))
        return cleaned

    def roles(self) -> list[Any]:
        values = [self.cleaned_data.get("role")] if self.first else self.cleaned_data["roles"]
        return chosen(self.role_options, [value for value in values if value])

    def groups(self) -> list[Any]:
        return chosen(self.group_options, self.cleaned_data["groups"])


class InvitationForm(forms.Form):
    """Who and with what access: a new person, a former member (``former``) or a new role (``replaces``)."""

    email = forms.EmailField(
        label=gettext_lazy("E-mail"),
        max_length=254,
        widget=forms.EmailInput(
            attrs={"placeholder": "nome@empresa.com.br", "autocomplete": "off", "spellcheck": "false"}
        ),
    )
    name = forms.CharField(
        label=gettext_lazy("Nome"),
        max_length=150,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )

    def __init__(
        self,
        *args: Any,
        roles: Sequence[Any],
        groups: Sequence[Any] | None,
        former: Any = None,
        replaces: Any = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.role_options, self.group_options = ordered_roles(roles), list(groups or ())
        self.fields["role"] = role_field(self.role_options, label=gettext_lazy("Papel"))
        access = ["role"]
        if self.group_options:
            help_text = "" if former else gettext("Valem quando a pessoa aceitar o convite.")
            self.fields["groups"] = many_field(self.group_options, label=gettext_lazy("Grupos"), help_text=help_text)
            access.append("groups")
        for name, record in (("member", former), ("replace", replaces)):
            if record is not None:
                self.fields[name] = forms.UUIDField(widget=forms.HiddenInput, initial=record.pk)
                self.fields["revision"] = forms.IntegerField(
                    min_value=1, widget=forms.HiddenInput, initial=record.revision
                )
        if former is not None or replaces is not None:
            # The person is settled: the address is text on the page, never a field to change.
            del self.fields["email"], self.fields["name"]
            self.sections: Any = ((gettext_lazy("O que a pessoa vai fazer"), tuple(access)),)
        else:
            self.sections = (
                (gettext_lazy("Quem é"), (("email", 7), ("name", 5))),
                (gettext_lazy("O que a pessoa vai fazer"), tuple(access)),
            )

    def role(self) -> Any:
        return chosen(self.role_options, [self.cleaned_data["role"]])[0]

    def groups(self) -> list[Any]:
        return chosen(self.group_options, self.cleaned_data.get("groups") or ())


def people_options(values: Iterable[str] | None = None, term: str = "") -> list[LiveOption]:
    """Active members as options, by identifier or by name and e-mail; the caller requires the capability."""
    from skeleton.system.search import search_people_rows

    rows = overview.active_members()
    if values is not None:
        identifiers = []
        for value in values:
            try:
                identifiers.append(UUID(str(value)))
            except ValueError:
                continue
        found = rows.filter(pk__in=identifiers)
    else:
        found = search_people_rows(rows, term, membership=True)[:21]
    return [
        LiveOption(str(member.pk), display_name(member.user), member.user.email if _named(member.user) else "")
        for member in found
    ]


def _named(user: Any) -> bool:
    return display_name(user) != user.email


def people_field(organization_id: Any, *, label: Any, required: bool, max_choices: int) -> LiveMultipleChoiceField:
    return LiveMultipleChoiceField(
        label=label,
        source=reverse("web:people-search", kwargs={"organization_id": organization_id}),
        resolve=lambda values: people_options(values),
        required=required,
        max_choices=max_choices,
        help_text=gettext_lazy("Digite o nome ou o e-mail."),
    )


class GroupForm(forms.Form):
    """A group with its roles and, when new, its people; the code comes from the name."""

    name = forms.CharField(label=gettext_lazy("Nome"), max_length=150)
    description = forms.CharField(
        label=gettext_lazy("Descrição"),
        max_length=300,
        required=False,
        help_text=gettext_lazy("Uma linha do que o grupo faz."),
    )

    def __init__(self, *args: Any, organization_id: Any, group: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.role_options = all_roles()
        self.fields["roles"] = many_field(
            self.role_options,
            label=gettext_lazy("Papéis do grupo"),
            help_text=gettext_lazy("Quem está no grupo recebe estes papéis."),
        )
        rows: list[Any] = [("name", 5), ("description", 7), "roles"]
        if group is None:
            self.fields["people"] = people_field(
                organization_id, label=gettext_lazy("Pessoas"), required=False, max_choices=50
            )
            rows.append("people")
        else:
            self.fields["version"] = forms.CharField(max_length=64, widget=forms.HiddenInput)
        self.sections = ((None, tuple(rows)),)

    def roles(self) -> list[Any]:
        return chosen(self.role_options, self.cleaned_data["roles"])


class GroupPeopleForm(forms.Form):
    """Who enters a group, up to 50 at a time."""

    def __init__(self, *args: Any, organization_id: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["people"] = people_field(
            organization_id, label=gettext_lazy("Pessoas"), required=True, max_choices=50
        )


class AppPeopleForm(forms.Form):
    """Who uses an app: one of its access profiles and up to 50 people (#1486).

    The value of each card is the managed group of the profile, only of this app.
    """

    def __init__(self, *args: Any, organization_id: Any, profiles: Sequence[Any], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.profiles = list(profiles)
        choices = [(str(profile.group.pk), profile.label) for profile in self.profiles]
        if len(self.profiles) <= CARD_LIMIT:
            widget: forms.Widget = ChoiceCards(
                descriptions={str(profile.group.pk): profile.description for profile in self.profiles},
                icons={str(profile.group.pk): "key" for profile in self.profiles},
            )
        else:
            choices.insert(0, ("", gettext("Selecione")))
            widget = SearchSelect()
        self.fields["profile"] = forms.ChoiceField(
            label=gettext_lazy("O que elas vão fazer"), choices=choices, widget=widget
        )
        self.fields["people"] = people_field(
            organization_id, label=gettext_lazy("Pessoas"), required=True, max_choices=50
        )
        self.sections = ((None, ("profile", "people")),)

    def profile(self) -> Any:
        return next(item for item in self.profiles if str(item.group.pk) == self.cleaned_data["profile"])


class RoleForm(forms.Form):
    """The name and the line of a role; its grid of permissions is read apart (``role_views``)."""

    name = forms.CharField(label=gettext_lazy("Nome"), max_length=150)
    description = forms.CharField(
        label=gettext_lazy("Descrição"),
        max_length=300,
        required=False,
        help_text=gettext_lazy("O que a pessoa faz, em uma linha. Aparece ao convidar."),
    )
    version = forms.CharField(max_length=64, widget=forms.HiddenInput)
    sections = ((None, (("name", 5), ("description", 7))),)


class HandOverForm(forms.Form):
    """Who takes the open tasks of a person; empty keeps them where they are."""

    def __init__(self, *args: Any, organization_id: Any, count: int, required: bool = False, **kwargs: Any) -> None:
        from skeleton.flows.catalog_views import options
        from skeleton.web.form_widgets import LiveChoiceField

        super().__init__(*args, **kwargs)
        label = gettext("Passar as %(count)s tarefas para") if count != 1 else gettext("Passar a tarefa para")
        self.fields["to_user_id"] = LiveChoiceField(
            label=label % {"count": count} if count != 1 else label,
            source=reverse("flows:search", args=[organization_id, "people"]),
            resolve=lambda values: options("people", values),
            required=required,
        )
        self.fields["tasks"] = forms.CharField(widget=forms.HiddenInput, required=False, max_length=4000)

    def items(self) -> list[tuple[UUID, int]]:
        """``(task, revision)`` as the page showed them; anything else in the field is ignored."""
        found = []
        for part in (self.cleaned_data.get("tasks") or "").split():
            task, _, revision = part.partition(":")
            try:
                found.append((UUID(task), int(revision)))
            except ValueError:
                continue
        return found


class RevisionForm(forms.Form):
    """Only the revision the confirmation page showed."""

    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)


class RevisionsForm(forms.Form):
    """Several revisions at once, ``<sysid>:<revision>`` separated by spaces."""

    revisions = forms.CharField(max_length=2000, widget=forms.HiddenInput)
