"""The core's own step of the setup wizard: invite the team, several people at once (#1486).

``/o/<org>/setup/team/`` comes after the steps of the apps, only while some app has steps, and only
for who may invite. Each line is one invitation by the same service as "Convidar pessoa"
(``issue_invitation``: role this person may give, seats, one pending invitation per address), in its
own savepoint: the page says who was invited and keeps the lines that were refused, each with the
reason. Addresses travel only in the body of the ``POST``: never in a URL nor in a log.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django import forms
from django.contrib import messages
from django.db import transaction
from django.forms import BaseFormSet, formset_factory
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_http_methods

from skeleton.access import overview
from skeleton.access.capabilities import APPS_MANAGE, INVITATIONS_MANAGE, require_capability
from skeleton.web.people_forms import chosen, ordered_roles
from skeleton.web.people_views import FAILURES, _invitation_choices
from skeleton.web.setup_wizard import TEAM_STEP, setup_step_context
from skeleton.web.views import form_error, member_limit_meter, tenant_page

__all__ = ["setup_team"]

MAX_LINES = 20
FIRST_LINES = 2


class TeamLineForm(forms.Form):
    """One person: the address and the role. A line left blank is no invitation."""

    email = forms.EmailField(
        label=gettext_lazy("E-mail"),
        max_length=254,
        widget=forms.EmailInput(
            attrs={"placeholder": "nome@empresa.com.br", "autocomplete": "off", "spellcheck": "false"}
        ),
    )
    role = forms.ChoiceField(label=gettext_lazy("Papel"))
    sections = ((None, (("email", 7), ("role", 5))),)

    def __init__(self, *args: Any, roles: Sequence[Any], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.role_options = roles
        self.fields["role"].choices = [  # type: ignore[attr-defined]
            ("", gettext("Selecione")),
            *((str(role.pk), role.name) for role in roles),
        ]


class TeamFormSet(BaseFormSet):
    def initial_form_count(self) -> int:
        return 0  # Every line may be left blank, also one that came back with what was typed.

    def filled(self) -> list[Any]:
        return [form for form in self.forms if form.has_changed()]

    def clean(self) -> None:
        if any(self.errors):
            return
        seen: set[str] = set()
        for form in self.filled():
            address = form.cleaned_data["email"].strip().casefold()
            if address in seen:
                form.add_error("email", gettext("Este e-mail está em outra linha."))
            seen.add(address)
        if not seen:
            raise forms.ValidationError(gettext("Escreva ao menos um e-mail, ou deixe para depois."))


def _lines(roles: Sequence[Any], data: Any = None, *, extra: int = FIRST_LINES, initial: Any = None) -> Any:
    factory = formset_factory(
        TeamLineForm,
        formset=TeamFormSet,
        extra=extra,
        max_num=MAX_LINES,
        absolute_max=MAX_LINES,
        validate_max=True,
    )
    return factory(data, prefix="team", form_kwargs={"roles": roles}, initial=initial)


def _typed(request: Any) -> list[dict[str, str]]:
    """What is written in the lines, without the blank ones and without validating yet."""
    data = request.POST.copy()
    total = data.get("team-TOTAL_FORMS", "")
    count = min(int(total), MAX_LINES) if total.isdecimal() and len(total) < 4 else FIRST_LINES
    typed = [
        {"email": data.get(f"team-{index}-email", ""), "role": data.get(f"team-{index}-role", "")}
        for index in range(count)
    ]
    return [line for line in typed if line["email"] or line["role"]]


def _invite(request: Any, formset: Any) -> list[str]:
    """One invitation for each filled line; the ones refused get the error on their own line."""
    from skeleton.tenancy.invitations import former_member, issue_invitation

    sent = []
    for form in formset.filled():
        try:
            with transaction.atomic():
                known = former_member(form.cleaned_data["email"], user=request.user)
                if known is not None and known.is_active and known.deleted_at is None:
                    form.add_error("email", gettext("Esta pessoa já faz parte da organização."))
                    continue
                if known is not None:
                    form.add_error("email", gettext("Esta pessoa já fez parte da organização. Convide por Pessoas."))
                    continue
                role = chosen(form.role_options, [form.cleaned_data["role"]])[0]
                invitation = issue_invitation(
                    user=request.user, email=form.cleaned_data["email"], role=role, request=request
                )
        except FAILURES as exc:
            form_error(form, exc)
        else:
            sent.append(invitation.email)
    return sent


@tenant_page(capability=APPS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def setup_team(request: Any, organization_id: Any) -> Any:
    require_capability(request.user, INVITATIONS_MANAGE)
    frame = setup_step_context(request, organization_id, TEAM_STEP)
    if isinstance(frame, HttpResponseRedirect):
        return frame
    roles = ordered_roles(_invitation_choices(request.user)[0])
    status, refused = 200, []
    if request.method != "POST":
        formset = _lines(roles)
    elif "add" in request.POST:
        kept = _typed(request)
        formset = _lines(roles, extra=min(len(kept) + 1, MAX_LINES), initial=kept)
    else:
        formset = _lines(roles, request.POST)
        status = 400
        if formset.is_valid():
            sent = _invite(request, formset)
            refused = [form for form in formset.filled() if form.errors]
            if sent:
                status = 200  # An answer of 400 undoes the request: what was sent would be lost.
                text = ngettext("Convite enviado para %(people)s.", "Convites enviados para %(people)s.", len(sent))
                messages.success(request, text % {"people": overview.join_words(sent)})
            if not refused:
                return redirect(frame["wizard_next_url"])
    return render(
        request,
        "skeleton/web/setup_team.html",
        {
            **frame,
            "formset": formset,
            # After a partial answer only the refused lines come back: the others were already invited.
            "lines": refused or list(formset.forms),
            "can_add": len(formset.forms) < MAX_LINES,
            "meter": member_limit_meter(organization_id),
        },
        status=status,
    )
