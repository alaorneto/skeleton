"""Pages of the process flows under ``/o/<org>/flows/``: task inbox, task, instances and history.

Thin over ``FlowService`` and usable without JavaScript. ``tenant_page`` maps the service
errors (missing or hidden: 404; forbidden: 403); a stale revision answers 409 and a form the
service refuses is shown again with its errors.
"""

import re

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from skeleton.flows.forms import MAX_COMMENT
from skeleton.service_api import errors
from skeleton.service_api.flows import FlowService
from skeleton.tenancy.aggregate import aggregate_route, user_context
from skeleton.web.confirm import Confirmation, confirmation_page, confirmation_step
from skeleton.web.form_widgets import ChoiceCards, SearchSelect
from skeleton.web.views import tenant_page

TEMPLATES = "skeleton/flows/"
SCOPES = {
    "mine": gettext_lazy("Minhas tarefas"),
    "available": gettext_lazy("Disponíveis para mim"),
    "all": gettext_lazy("Todas que posso ver"),
}
STALE = gettext_lazy("Os dados mudaram desde que a página foi aberta. Confira o estado atual e tente de novo.")


def _cursor_page(request, fetch):
    from urllib.parse import urlencode

    cursor = request.GET.get("cursor") or None
    page = fetch(cursor)
    next_url = None
    if page.next_cursor:
        # Keeps the other parameters (the task scope) and replaces only the cursor (#476).
        params = {name: value for name, value in request.GET.items() if name != "cursor"}
        next_url = "?" + urlencode({**params, "cursor": page.next_cursor})
    return {"items": page.items, "next_cursor": page.next_cursor, "next_url": next_url}


PEOPLE_LIMIT = 500
DATETIME_INPUT = "%Y-%m-%dT%H:%M"
CARD_LIMIT = 5  # Up to five options are radio cards; more are a select (docs/ui-design.md).
SEARCH_LIMIT = 10  # A select of more options gets the filter box.
# Width of a type on the 12-column grid when the layout cannot tell it from the control (#959).
TYPE_WIDTHS = {"date": 3}
_UNSET = object()
_LOCAL_DECIMAL = re.compile(r"[+-]?([1-9]\d{0,2}(\.\d{3})+|\d+)(,\d+)?")
_THOUSANDS = re.compile(r"[+-]?[1-9]\d{0,2}(\.\d{3})+")
_DOT_DECIMAL = re.compile(r"[+-]?\d+(\.\d+)?")


def _people(actor):
    """Active members as (sysid, name) for a person field, or ``None`` past the limit or on a refusal.

    Presentation only (#474): the flow service still validates the chosen person.
    """
    from skeleton.service_api.errors import ServiceError
    from skeleton.service_api.organizations import OrganizationService

    people, cursor = [], None
    try:
        while True:
            page = OrganizationService().members(actor=actor, cursor=cursor, page_size=100)
            people += [(str(person.sysid), person.display_name) for person in page.items]
            if len(people) > PEOPLE_LIMIT:
                return None
            cursor = page.next_cursor
            if not cursor:
                return people
    except ServiceError:
        return None


def _local_datetime(value):
    """The stored ISO text as a naive datetime in the current time zone, for datetime-local."""
    from datetime import datetime

    from django.utils import timezone

    try:
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return timezone.localtime(moment).replace(tzinfo=None) if timezone.is_aware(moment) else moment


class LocalizedDecimalField(forms.CharField):
    """A decimal typed the Brazilian way (#959): ``12,50`` and ``1.234,56``; ``1234.56`` when pasted.

    Cleans to the plain text the flow service reads (``"1234.56"``); the service still checks the
    number, its bounds and whether it is required.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("widget", forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}))
        super().__init__(**kwargs)

    def to_python(self, value):
        text = super().to_python(value).replace(" ", "").replace(" ", "")
        if not text:
            return text
        if _LOCAL_DECIMAL.fullmatch(text) and ("," in text or _THOUSANDS.fullmatch(text)):
            return text.replace(".", "").replace(",", ".")
        if _DOT_DECIMAL.fullmatch(text):
            return text
        raise forms.ValidationError(gettext("Use vírgula para os decimais e ponto para o milhar, como 1.234,56."))


def _localized_decimal(value):
    """The stored ``"1234.5"`` as the page shows it, ``"1234,5"``."""
    text = str(value)
    return text.replace(".", ",") if _DOT_DECIMAL.fullmatch(text) else text


def _choice_field(info, label, help_text):
    labels = tuple(getattr(info, "choice_labels", ()) or ()) or tuple(info.choices)
    options = list(zip(info.choices, labels, strict=False))
    if len(options) <= CARD_LIMIT:
        # A required choice has no empty card: nothing is chosen until the person picks one.
        empty = [] if info.required else [("", gettext("Não informar"))]
        return forms.ChoiceField(
            label=label, required=False, choices=[*empty, *options], help_text=help_text, widget=ChoiceCards
        )
    empty = ("", gettext("Escolha uma opção") if info.required else "—")
    widget = SearchSelect if len(options) > SEARCH_LIMIT else forms.Select
    return forms.ChoiceField(label=label, required=False, choices=[empty, *options], help_text=help_text, widget=widget)


def _person_field(label, help_text, people, value=None):
    if people is not None:
        choices = [("", gettext("Escolha uma pessoa")), *people]
        if value and str(value) not in {key for key, _ in people}:
            choices.append((str(value), gettext("Pessoa indisponível")))
        return forms.ChoiceField(
            label=label,
            required=False,
            choices=choices,
            widget=SearchSelect,
            help_text=help_text or gettext("Escolha uma pessoa da organização."),
        )
    return forms.CharField(
        label=label,
        required=False,
        help_text=help_text or gettext("Cole o identificador da pessoa. Você o encontra em Administração › Pessoas."),
    )


def _django_field(info, people=None):
    label, help_text = info.label, info.help_text
    if info.type == "bool":
        return forms.BooleanField(label=label, required=False, help_text=help_text)
    if info.type == "choice":
        return _choice_field(info, label, help_text)
    if info.type == "text":
        attrs = {"rows": 4, **({"maxlength": info.max_length} if info.max_length else {})}
        return forms.CharField(label=label, required=False, widget=forms.Textarea(attrs=attrs), help_text=help_text)
    if info.type == "datetime":
        # A date and time picker in the person's time zone; the service still receives ISO 8601.
        return forms.DateTimeField(
            label=label,
            required=False,
            help_text=help_text or gettext("Data e hora no seu fuso horário."),
            widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DATETIME_INPUT),
            input_formats=[DATETIME_INPUT, DATETIME_INPUT + ":%S"],
        )
    if info.type == "user":
        return _person_field(label, help_text, people, info.value)
    if info.type == "decimal":
        return LocalizedDecimalField(
            label=label, required=False, help_text=help_text or gettext("Use vírgula para os decimais, como 12,50.")
        )
    if info.type == "int":
        return forms.CharField(
            label=label, required=False, widget=forms.NumberInput(attrs={"inputmode": "numeric"}), help_text=help_text
        )
    if info.type == "date":
        return forms.CharField(
            label=label, required=False, widget=forms.DateInput(attrs={"type": "date"}), help_text=help_text
        )
    return forms.CharField(label=label, required=False, max_length=info.max_length or None, help_text=help_text)


def _entry(info):
    """A field of ``sections``: its name, with the declared width or the default of its type."""
    width = getattr(info, "width", 0) or TYPE_WIDTHS.get(info.type, 0)
    return (info.name, width) if width else info.name


def _sections_of(infos):
    """Groups of fields by their declared ``section``, in the order they first appear."""
    groups = {}
    for info in infos:
        groups.setdefault(getattr(info, "section", "") or "", []).append(info)
    return [(title or None, items) for title, items in groups.items()]


class TaskForm(forms.Form):
    """Presentation only: the declared fields as inputs; the service validates everything.

    ``groups`` is a list of ``(title, infos)``: the fields every action takes come first (by their
    ``section``), then a group for the fields of each action (#949). Without ``groups``, the
    fields go by their ``section``. The comment, sent with every action, comes last.
    """

    def __init__(self, *args, infos=(), actor=None, people=_UNSET, groups=None, **kwargs):
        super().__init__(*args, **kwargs)
        infos = list(infos)
        self.infos = {info.name: info for info in infos}
        if people is _UNSET:
            # One members lookup per form, however many person fields it has.
            people = _people(actor) if actor is not None and any(i.type == "user" for i in infos) else None
        self._people = people
        for info in infos:
            field = self.fields[info.name] = _django_field(info, self._people)
            if info.required:
                # The service validates; the page marks the field (components/form-field.html).
                field.widget.attrs["data-required"] = "1"
            if info.value is not None:
                if info.type == "datetime":
                    field.initial = _local_datetime(info.value)
                elif info.type == "decimal":
                    field.initial = _localized_decimal(info.value)
                else:
                    field.initial = info.value
        self.fields["comment"] = forms.CharField(
            label=gettext("Comentário"),
            required=False,
            widget=forms.Textarea(attrs={"rows": 3}),
            max_length=4000,
            help_text=gettext("Fica no histórico do processo."),
        )
        layout = groups if groups is not None else _sections_of(infos)
        self.sections = (
            *((title, tuple(_entry(info) for info in items)) for title, items in layout if items),
            (None, ("comment",)),
        )

    def service_data(self):
        """Raw values of the declared fields that were submitted, for the service to validate."""
        from datetime import datetime

        from django.utils import timezone

        values = []
        for name, info in self.infos.items():
            if info.type == "bool":
                values.append((name, bool(self.cleaned_data.get(name))))
            elif name in self.data:
                value = self.cleaned_data.get(name) or None
                if isinstance(value, datetime):
                    if timezone.is_naive(value):
                        value = timezone.make_aware(value, timezone.get_current_timezone())
                    value = value.isoformat()
                values.append((name, value))
        return tuple(values)

    def apply(self, error):
        for name, problems in error.errors.items():
            self.add_error(name if name in self.fields else None, list(problems))


class ReassignForm(forms.Form):
    """Hand the task to another member (#949): a person picked from a list, never a typed UUID."""

    prefix = "reassign"

    def __init__(self, *args, people=None, assignee_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        if people is not None:
            # The current assignee is not a choice: the service refuses it anyway.
            people = [(key, name) for key, name in people if key != str(assignee_id or "")]
        self.fields["to_user"] = _person_field(
            gettext("Pessoa"), gettext("Quem passa a ser responsável pela tarefa."), people
        )
        self.fields["to_user"].widget.attrs["data-required"] = "1"
        self.fields["comment"] = forms.CharField(
            label=gettext("Comentário"),
            required=False,
            widget=forms.Textarea(attrs={"rows": 3}),
            max_length=4000,
            help_text=gettext("Diga à pessoa o que falta fazer; fica no histórico."),
        )

    def apply(self, error):
        names = {"to_user_id": "to_user", "comment": "comment"}
        for name, problems in error.errors.items():
            self.add_error(names.get(name), list(problems))


def _revision(request):
    try:
        return int(request.POST.get("revision", ""))
    except ValueError:
        return 0


@aggregate_route
@login_required
@never_cache
@require_safe
def global_tasks(request, fragment=False, approvals=False):
    from skeleton.tenancy.context import memberships_for_user
    from skeleton.web.fragments import render_fragment

    from .inbox import across_organizations

    approvals = approvals or request.GET.get("approvals") == "1"
    with user_context(request, source="flows:inbox"):
        deferred = not fragment and len(memberships_for_user(request.user)) > 4
    rows = [] if deferred else across_organizations(request, approvals)
    context = dict(rows=rows, deferred=deferred, approvals=approvals, kind_chips=_kind_chips(approvals, ""))
    with user_context(request, source="flows:inbox"):
        if fragment:
            return render_fragment(
                request,
                TEMPLATES + "global_rows.html",
                context,
                title=gettext("Minhas tarefas"),
                back_url=reverse("flows:global-tasks"),
            )
        return render(request, TEMPLATES + "global_tasks.html", context)


def _scope_counts(user, *, approvals):
    """How many open tasks each of the first two scopes holds, in one statement."""
    from skeleton.common.db import count_together

    from .policies import actionable_tasks

    rows = actionable_tasks(user)
    if approvals:
        rows = rows.filter(kind="approval")
    mine, available = count_together(rows.filter(assignee__isnull=False), rows.filter(assignee__isnull=True))
    return {"mine": mine, "available": available}


@tenant_page()
def task_list(request, organization_id):
    """What waits for the person here (#1484): her own tasks, or the queues of her groups, late first."""
    scope = request.GET.get("scope", "mine")
    if scope not in SCOPES:
        scope = "mine"
    from .inbox import task_rows

    approvals = request.GET.get("approvals") == "1"
    page = _cursor_page(
        request,
        lambda cursor: FlowService().tasks(
            actor=request.user,
            scope=scope,
            cursor=cursor,
            approvals_only=approvals,
            order="recent" if scope == "all" else "due",
        ),
    )
    rows = task_rows(request.user, items=page["items"])
    counts = _scope_counts(request.user, approvals=approvals)
    # One selector for the scope: links with a single current option (#472).
    scope_options = [
        {
            "label": f"{label} · {counts[key]}" if key in counts else label,
            "url": "?scope=" + key + ("&approvals=1" if approvals else ""),
            "current": key == scope,
        }
        for key, label in SCOPES.items()
    ]
    return render(
        request,
        TEMPLATES + "tasks.html",
        {
            "organization_id": organization_id,
            "scope": scope,
            "scopes": SCOPES,
            "scope_options": scope_options,
            "kind_chips": _kind_chips(approvals, "?scope=" + scope),
            "rows": rows,
            "approvals": approvals,
            "page": page,
            **_section(request, "tasks"),
        },
    )


def _kind_chips(approvals, base):
    """The filter of the task lists: every task, or only the ones that ask for a decision."""
    joiner = "&" if base else "?"
    return [
        {"label": gettext("Todas"), "url": base or "?approvals=0", "current": not approvals},
        {"label": gettext("Só aprovações"), "url": f"{base}{joiner}approvals=1", "current": approvals},
    ]


def _people_labels(request, user_ids):
    """Names of the people of a page, one lookup (#475); unknown ids stay identifiers."""
    from skeleton.web.people import people_labels

    return people_labels(user_ids, actor=request.user)


def _section(request, name):
    """The flow tabs: the current screen and whether the operator tabs show (the instances rule)."""
    from .policies import is_flow_admin

    return {"flow_section": name, "can_operate": is_flow_admin(request.user)}


def _action_fields(detail, action_key):
    chosen = next((item for item in detail.actions if item.key == action_key), None)
    names = {field.name for field in detail.fields}
    extra = [field for field in (chosen.fields if chosen else ()) if field.name not in names]
    return [*detail.fields, *extra]


def _task_layout(detail):
    """The fields of a task and how they are grouped (#949).

    The fields of the step and those every action takes are common, grouped by ``section``;
    a field that only some actions take goes under the legend of those actions, so the person
    sees what the button she presses sends. The service still takes only the chosen action's.
    """
    step = {field.name for field in detail.fields}
    users = {}
    for action in detail.actions:
        for field in action.fields:
            if field.name not in step:
                users.setdefault(field.name, (field, []))[1].append(action)
    common = list(detail.fields)
    by_actions = {}
    for field, actions in users.values():
        if len(actions) == len(detail.actions):
            common.append(field)
        else:
            by_actions.setdefault(tuple(action.key for action in actions), (actions, []))[1].append(field)
    groups = _sections_of(common)
    for actions, fields in by_actions.values():
        names = gettext(" ou ").join(f"“{action.label or action.key}”" for action in actions)
        groups.append((gettext("Para %(actions)s") % {"actions": names}, fields))
    return [*common, *(field for _, fields in by_actions.values() for field in fields)], groups


def _task_facts(user, detail):
    """What the task page says beyond ``TaskDetail``, for a task already read through ``FlowService``:
    its step, the declared fields (labels only), who asked and when, and the name of its queue."""
    from . import presentation
    from .engine import specification_of
    from .models import FlowTask

    row = (
        FlowTask.objects.select_related("instance__definition", "candidate_group", "candidate_role")
        .defer("instance__sensitive_data")
        .get(pk=detail.task.sysid)
    )
    spec = specification_of(row.instance.definition)
    queue = row.candidate_group or row.candidate_role
    return {
        "row": row,
        "spec": spec,
        "fields": spec.data_fields(),
        "queue": queue.name if queue is not None and row.assignee_id is None else "",
        "state": presentation.task_state(row, user_id=user.pk),
        "due": presentation.due_words(row.due_at) if row.status == "open" else "",
        "asks": presentation.required_words(spec.step(row.step_key)),
        "description": spec.step(row.step_key).description,
        "starter_id": row.instance.starter_id,
        "started_at": row.instance.created_at,
    }


def _data_rows(values, known):
    """The process data with the labels the flow declares; an undeclared name stays as stored."""
    from .presentation import value_text

    rows = []
    for item in values:
        field = known.get(item.name)
        person = field is not None and field.type == "user" and bool(item.value)
        rows.append(
            {
                "label": (field.label or item.name) if field is not None else item.name,
                "value": item.value if person else value_text(field, item.value),
                "person": person,
            }
        )
    return rows


def _step_rows(page, starter):
    """The steps of a process with who did each one, for the short list beside the task."""
    from .presentation import day_words, joined

    rows = []
    for entry in page.items:
        if entry.kind not in ("start", "task", "approval", "service", "wait", "subflow"):
            continue  # Gateways, timers and joins only route the process.
        people = [action.person for action in entry.tasks if action.person]
        if entry.kind == "start":
            people = [starter] if starter else []
        elif not people and entry.status == "active" and entry.tasks:
            people = [gettext("Sem responsável")]
        when = day_words(entry.finished_at) if entry.finished_at else ""
        queued = entry.status == "active" and entry.tasks and not any(action.person for action in entry.tasks)
        rows.append(
            {
                "title": entry.label,
                "detail": joined([", ".join(dict.fromkeys(people)), when]),
                "badge": "queued" if queued else entry.status,
                "badge_domain": "tasks" if queued else "flows",
            }
        )
    return rows


def _danger_confirmation(request, organization_id, detail, action):
    """An action that cannot be undone is confirmed (#949): the page sends back what was typed.

    Nothing is applied yet: the confirmation POSTs the same values to the task, with ``confirmed``,
    and the task view validates them again, revision included.
    """
    hidden = {
        name: request.POST.getlist(name) for name in request.POST if name not in ("csrfmiddlewaretoken", "confirmed")
    }
    hidden["confirmed"] = "1"
    task = detail.task
    return Confirmation(
        title=action.label,
        subject=f"{task.step_label} · {task.flow_label}" + (f" {task.number}" if task.number else ""),
        eyebrow=gettext("Tarefa"),
        message=gettext("“%(action)s” conclui a tarefa e não pode ser desfeito.") % {"action": action.label},
        submit_label=action.label,
        cancel_url=reverse("flows:task", kwargs={"organization_id": organization_id, "sysid": task.sysid}),
        hidden=hidden,
        context={"organization_id": organization_id},
    )


@tenant_page()
@require_http_methods(["GET", "POST"])
@transaction.atomic
def task_detail(request, organization_id, sysid):
    service = FlowService()
    detail = service.task(actor=request.user, task_id=sysid)
    infos, groups = _task_layout(detail)
    task_kind = detail.task.kind
    operation = request.POST.get("operation", "") if request.method == "POST" else ""
    reassigning = operation == "reassign"
    # The reassignment opens from "Mais ações": in the side panel, or on this page without JavaScript.
    show_reassign = detail.can_reassign and request.GET.get("reassign") == "1"
    wants_people = show_reassign or reassigning or (detail.can_act and any(info.type == "user" for info in infos))
    people = _people(request.user) if wants_people else None  # One lookup for the page.
    form = TaskForm(
        request.POST if request.method == "POST" and not reassigning else None,
        infos=infos if detail.can_act else (),
        people=people,
        groups=groups if detail.can_act else None,
    )
    reassign_form = None
    if show_reassign or reassigning:
        reassign_form = ReassignForm(
            request.POST if reassigning else None, people=people, assignee_id=detail.task.assignee_id
        )
    status = 200
    chosen = next((action for action in detail.actions if action.key == operation), None)
    if (
        request.method == "POST"
        and chosen is not None
        and chosen.danger
        and request.POST.get("confirmed") != "1"
        and form.is_valid()
    ):
        return confirmation_page(request, _danger_confirmation(request, organization_id, detail, chosen))
    if request.method == "POST":
        try:
            with transaction.atomic():
                if operation == "claim":
                    service.claim_task(actor=request.user, task_id=sysid, expected_revision=_revision(request))
                elif operation == "release":
                    service.release_task(actor=request.user, task_id=sysid, expected_revision=_revision(request))
                elif reassigning:
                    if not reassign_form.is_valid():
                        raise errors.InvalidInput({})
                    chosen = reassign_form.cleaned_data["to_user"]
                    if not chosen:
                        raise errors.InvalidInput({"to_user_id": [gettext("Escolha a pessoa.")]})
                    service.reassign_task(
                        actor=request.user,
                        task_id=sysid,
                        expected_revision=_revision(request),
                        to_user_id=chosen,
                        comment=reassign_form.cleaned_data["comment"],
                    )
                elif not form.is_valid():
                    raise errors.InvalidInput({})
                elif operation in ("approved", "rejected"):
                    service.decide_task(
                        actor=request.user,
                        task_id=sysid,
                        expected_revision=_revision(request),
                        decision=operation,
                        data=form.service_data(),
                        comment=form.cleaned_data["comment"],
                    )
                else:
                    wanted = {field.name for field in _action_fields(detail, operation)}
                    service.complete_task(
                        actor=request.user,
                        task_id=sysid,
                        expected_revision=_revision(request),
                        action=operation,
                        data=tuple(item for item in form.service_data() if item[0] in wanted),
                        comment=form.cleaned_data["comment"],
                    )
        except errors.InvalidInput as error:
            # Each refusal on the card it came from: the reassignment has a form of its own.
            (reassign_form if reassigning else form).apply(error)
            status = 400
        except errors.Conflict as conflict:
            message = STALE if conflict.code == "stale_revision" else conflict.detail
            if request.POST.get("inbox") and conflict.code in ("stale_revision", "task_closed"):
                message = gettext("Esta tarefa mudou. Atualize a lista antes de decidir.")
            (reassign_form if reassigning else form).add_error(None, message)
            status = 409
        else:
            messages.success(request, _outcome_message(operation))
            back = _list_url(request, organization_id)
            # A task taken from a list opens at once; an approval stays there, with its buttons on the row.
            if back and (operation in ("approved", "rejected") or operation == "claim" and task_kind == "approval"):
                return redirect(back)
            if operation in ("claim", "release", "reassign"):
                return redirect("flows:task", organization_id=organization_id, sysid=sysid)
            return redirect("flows:tasks", organization_id=organization_id)
    facts = _task_facts(request.user, detail)
    data_rows = _data_rows(detail.data, facts["fields"])
    steps_page = service.steps(
        actor=request.user, instance_id=detail.task.instance_id, cursor=request.GET.get("steps") or None
    )
    people_names = _people_labels(
        request, (detail.task.assignee_id, facts["starter_id"], *(row["value"] for row in data_rows if row["person"]))
    )
    starter = people_names.get(str(facts["starter_id"]), "")
    return render(
        request,
        TEMPLATES + "task.html",
        {
            "steps_page": steps_page,
            "step_rows": _step_rows(steps_page, starter),
            "organization_id": organization_id,
            "detail": detail,
            "task": detail.task,
            "facts": facts,
            "starter": starter,
            "people": people_names,
            "form": form,
            "reassign_form": reassign_form,
            "data_rows": data_rows,
            # The first safe action is the primary one; a danger action is never primary (#949).
            "primary_action": next((action.key for action in detail.actions if not action.danger), ""),
            "has_danger": any(action.danger for action in detail.actions),
            "subject_comments": _subject_comments(request, detail.subject_table, detail.subject_id),
            "flow_section": "tasks",
        },
        status=status,
    )


def _outcome_message(operation):
    """What the person did, in words; any other operation is one of the task's own actions."""
    return {
        "approved": gettext("Aprovação registrada."),
        "rejected": gettext("Rejeição registrada."),
        "claim": gettext("Tarefa assumida. Ela saiu da fila e agora está com você."),
        "release": gettext("Tarefa devolvida à fila."),
        "reassign": gettext("Tarefa passada a outra pessoa. Ela foi avisada."),
    }.get(operation, gettext("Tarefa concluída."))


def _list_url(request, organization_id):
    """The list the action came from (``inbox``): a closed set of names, never an address."""
    from urllib.parse import urlencode

    inbox = request.POST.get("inbox")
    if inbox == "home":
        return reverse("web:dashboard", args=[organization_id])
    if inbox not in ("global", "local"):
        return ""
    params = {}
    if inbox == "local" and request.POST.get("scope") in SCOPES:
        params["scope"] = request.POST["scope"]
    if request.POST.get("approvals") == "1":
        params["approvals"] = "1"
    url = reverse("flows:global-tasks") if inbox == "global" else reverse("flows:tasks", args=[organization_id])
    return url + ("?" + urlencode(params) if params else "")


def _subject_comments(request, subject_table, subject_id):
    """The business record's comment panel (#421), only for who reads the record.

    The authorization is the record's own (``readable_target``), as on the record page: who
    only has the task, without reading the record, sees no panel; a table without
    ``CommentPolicy`` shows none either.
    """
    from django.http import Http404

    from skeleton.comments.services import readable_target
    from skeleton.comments.views import panel_context
    from skeleton.system.registry import get_spec

    try:
        spec = get_spec(subject_table)
    except (KeyError, LookupError):
        return None
    if spec is None or getattr(spec, "comments", None) is None or not spec.expose_api:
        return None
    try:
        record = readable_target(spec, subject_id, user=request.user)
    except Http404:
        return None
    panel = panel_context(spec, record, user=request.user, next_url=request.path)
    if panel is None:
        return None
    return {"comments": panel, "table_key": subject_table, "record": {"sysid": record.pk}}


def _version(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


class HandOverForm(forms.Form):
    """Who takes a stopped task (#1487); ``reassign_task`` decides whether the person can."""

    sections = ((None, ("to_user_id", "comment")),)

    def __init__(self, *args, organization_id, **kwargs):
        from skeleton.web.form_widgets import LiveChoiceField

        from .catalog_views import options

        super().__init__(*args, **kwargs)
        self.fields["to_user_id"] = LiveChoiceField(
            label=gettext_lazy("Quem vai fazer"),
            source=reverse("flows:search", args=[organization_id, "people"]),
            resolve=lambda values: options("people", values),
        )
        self.fields["comment"] = forms.CharField(
            label=gettext_lazy("Recado"),
            required=False,
            max_length=MAX_COMMENT,
            widget=forms.Textarea(attrs={"rows": 3}),
            help_text=gettext_lazy("Fica no histórico do processo."),
        )


def _stopped(panel):
    """One list of what is stopped: without an assignee first, then failed and late, each item once."""
    late = {row.sysid for row in panel.overdue}
    rows = [
        {"task": row, "reasons": ["unassigned", *(["overdue"] if row.sysid in late else [])]}
        for row in panel.unassigned
    ]
    rows += [{"instance": row, "reasons": ["failed"]} for row in panel.failed]
    seen = {row.sysid for row in panel.unassigned}
    return rows + [{"task": row, "reasons": ["overdue"]} for row in panel.overdue if row.sysid not in seen]


def _reassign(request, organization_id, panel):
    """The assignment of the task in ``?task=``: ``(task, form, status, response)``."""
    wanted = request.GET.get("task")
    if not wanted:
        if request.method == "POST":
            raise Http404
        return None, None, 200, None
    listed = {str(row.sysid): row for row in (*panel.unassigned, *panel.overdue, *panel.due_soon)}
    task = listed.get(wanted)
    if task is None:  # Decided or handed over since the list was drawn.
        messages.info(request, gettext("Esta tarefa não está mais parada."))
        return None, None, 200, redirect("flows:operations", organization_id=organization_id)
    if request.method != "POST":
        return task, HandOverForm(organization_id=organization_id), 200, None
    form = HandOverForm(request.POST, organization_id=organization_id)
    if not form.is_valid():
        return task, form, 400, None
    try:
        with transaction.atomic():
            FlowService().reassign_task(
                actor=request.user,
                task_id=task.sysid,
                expected_revision=_revision(request),
                to_user_id=form.cleaned_data["to_user_id"],
                comment=form.cleaned_data["comment"],
            )
    except errors.Conflict as conflict:
        form.add_error(None, STALE if conflict.code == "stale_revision" else conflict.detail)
        return task, form, 409, None
    except errors.InvalidInput as error:
        form.add_error("to_user_id", error.detail)
        return task, form, 400, None
    messages.success(request, gettext("Tarefa entregue. A pessoa foi avisada."))
    return task, form, 302, redirect("flows:operations", organization_id=organization_id)


@tenant_page()
@require_http_methods(["GET", "POST"])
def operations(request, organization_id):
    """Operations panel (#408, #1487): what is stopped, and the action that moves each item."""
    from .operations import LIST_LIMIT, overview

    flow_key = (request.GET.get("flow_key") or "").strip()[:100]
    flow_version = _version(request.GET.get("version"))
    panel = overview(request.user, flow_key=flow_key, flow_version=flow_version)
    task, form, status, response = _reassign(request, organization_id, panel)
    if response is not None:
        return response
    labels = {row.flow_key: row.flow_label for rows in (panel.failed, panel.unassigned, panel.overdue, panel.due_soon) for row in rows}  # fmt: skip
    counts = panel.counts
    return render(
        request,
        TEMPLATES + "operations.html",
        {
            "organization_id": organization_id,
            "panel": panel,
            "stopped": _stopped(panel),
            "truncated": max(counts.failed, counts.unassigned, counts.overdue, counts.due_soon) > LIST_LIMIT,
            "limit": LIST_LIMIT,
            "task": task,
            "form": form,
            "revision": _revision(request) if request.method == "POST" else getattr(task, "revision", 0),
            "people": _people_labels(
                request, (row.assignee_id for rows in (panel.unassigned, panel.overdue, panel.due_soon) for row in rows)
            ),
            "flows": [(key, labels.get(key) or _flow_label(key)) for key in panel.flow_keys],
            "flow_key": flow_key,
            "flow_version": flow_version or "",
        },
        status=status,
    )


def _flow_label(key):
    """The name of a flow nothing listed names: a code flow by its registration, else its key."""
    from .registry import all_flows

    return next((spec.label for spec in all_flows() if spec.key == key), key)


def _draft_paths(specification):
    """What was read of the paths, for the JSON editor; tolerant of a half-written specification."""
    from . import wording
    from .spec import FlowSpec

    try:
        spec = FlowSpec.from_json({**specification, "version": 1})
        names = {step.key: wording.step_name(step) for step in spec.steps}
        return [
            {
                "source": item.source,
                "source_name": names.get(item.source, ""),
                "target": item.target,
                "target_name": names.get(item.target, ""),
                "when": wording.when_words(item, spec),
            }
            for item in spec.transitions
        ]
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return []


def _draft_page(request, organization_id, *, item, text="", errors=(), status=200):
    import json

    from . import wording
    from .registry import registered_names

    names = registered_names()
    titles = {
        "handlers": gettext("Etapas automáticas"),
        "conditions": gettext("Condições"),
        "assignments": gettext("Regras de quem faz"),
    }
    return render(
        request,
        TEMPLATES + "draft.html",
        {
            "organization_id": organization_id,
            "draft": item,
            "text": text or json.dumps(item.specification, indent=2, ensure_ascii=False),
            "errors": list(errors),
            "missing": wording.missing(item.problems, item.specification),
            "paths": _draft_paths(item.specification),
            "next_version": (item.published_version or 0) + 1,
            "registered": [
                {"title": title, "names": [name for name, owner in names[kind] if owner == item.app_label]}
                for kind, title in titles.items()
            ],
        },
        status=status,
    )


def _parse_specification(text):
    import json

    try:
        value = json.loads(text or "")
    except ValueError as error:
        return None, [gettext("JSON inválido: %(error)s") % {"error": error}]
    return value, []


def _draft_messages(error):
    if hasattr(error, "message_dict"):
        found = error.message_dict.get("specification")
        if found:
            return found
    return error.messages


@tenant_page()
@require_http_methods(["GET", "POST"])
@transaction.atomic
def draft_list(request, organization_id):
    """Flows authored as data (#415): the drafts, and a new one from a pasted specification."""
    from django.core.exceptions import ValidationError

    from . import definitions

    errors, text = [], ""
    if request.method == "POST":
        text = request.POST.get("specification", "")
        specification, errors = _parse_specification(text)
        if not errors:
            try:
                with transaction.atomic():  # A refused write rolls back to here; the page still renders.
                    created = definitions.save_draft(request.user, specification=specification)
            except ValidationError as error:
                errors = _draft_messages(error)
            else:
                return redirect("flows:draft", organization_id=organization_id, sysid=created.sysid)
    drafts = definitions.drafts(request.user)
    published = definitions.unchanged(drafts)
    return render(
        request,
        TEMPLATES + "drafts.html",
        {
            "organization_id": organization_id,
            "rows": [_draft_row(item, published=item.sysid in published) for item in drafts],
            "errors": errors,
            "text": text,
        },
        status=400 if request.method == "POST" else 200,
    )


def _draft_row(item, *, published):
    """A draft in the list: what it lacks, in plain words, and what can be done with it now."""
    from skeleton.system.app_registry import get_app

    from . import wording

    try:
        app = str(get_app(item.app_label).label)
    except KeyError:
        app = item.app_label
    missing = wording.missing(item.problems, item.specification)
    count = ngettext("Falta %(count)s coisa", "Faltam %(count)s coisas", len(missing)) % {"count": len(missing)}
    state = "incomplete" if missing else "published" if published else "ready"
    return {"draft": item, "app": app, "missing": missing, "count": count, "state": state}


@tenant_page()
@require_http_methods(["GET", "POST"])
@transaction.atomic
def draft_detail(request, organization_id, sysid):
    from django.core.exceptions import ValidationError
    from django.http import Http404

    from skeleton.common.exceptions import ConcurrentUpdate

    from . import definitions
    from .models import FlowDraft

    try:
        item = definitions.draft(request.user, sysid)
    except FlowDraft.DoesNotExist:
        raise Http404 from None
    if request.method == "GET":
        return _draft_page(request, organization_id, item=item)
    revision = _revision(request)
    text = request.POST.get("specification", "")
    publishing = request.POST.get("intent") == "publish"
    specification, errors = _parse_specification(text)
    if errors:
        return _draft_page(request, organization_id, item=item, text=text, errors=errors, status=400)
    try:
        # "Publicar" publishes what is on the screen (#959): the edited text is saved first.
        if not publishing or specification != item.specification:
            with transaction.atomic():
                saved = definitions.save_draft(
                    request.user, specification=specification, draft_id=sysid, expected_revision=revision
                )
            revision = saved.revision
        if publishing:
            try:
                with transaction.atomic():  # A refused publication rolls back to here; the save stays.
                    published = definitions.publish_draft(request.user, draft_id=sysid, expected_revision=revision)
            except ValidationError:
                # The text is saved (an error status would roll it back): the page lists what blocks it.
                messages.error(request, gettext("Rascunho salvo; a versão não foi publicada."))
                return redirect("flows:draft", organization_id=organization_id, sysid=sysid)
            messages.success(
                request, gettext("Versão %(version)s publicada.") % {"version": published.published_version}
            )
            return redirect("flows:draft", organization_id=organization_id, sysid=sysid)
    except ConcurrentUpdate:
        return _draft_page(request, organization_id, item=item, text=text, errors=[STALE], status=409)
    except ValidationError as error:
        return _draft_page(request, organization_id, item=item, text=text, errors=_draft_messages(error), status=400)
    messages.success(request, gettext("Rascunho salvo."))
    return redirect("flows:draft", organization_id=organization_id, sysid=sysid)


class AbsenceForm(forms.Form):
    """The person's own absence (#1484): from when, until when and who covers; the service decides."""

    sections = ((None, (("starts_at", 6), ("ends_at", 6), "substitute")),)

    def __init__(self, *args, people=None, actor_id=None, **kwargs):
        super().__init__(*args, **kwargs)
        for name, label in (("starts_at", gettext("De")), ("ends_at", gettext("Até"))):
            self.fields[name] = forms.DateTimeField(
                label=label,
                widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format=DATETIME_INPUT),
                input_formats=[DATETIME_INPUT, DATETIME_INPUT + ":%S"],
            )
        if people is not None:
            people = [(key, name) for key, name in people if key != str(actor_id)]
        self.fields["substitute"] = _person_field(
            gettext("Quem cobre"), gettext("As tarefas novas vão para esta pessoa durante o período."), people
        )
        self.fields["substitute"].required = True

    def apply(self, error):
        known = {"starts_at": "starts_at", "ends_at": "ends_at", "substitute": "substitute"}
        for name, problems in getattr(error, "message_dict", {None: error.messages}).items():
            self.add_error(known.get(name), problems)


@tenant_page()
@require_http_methods(["GET", "POST"])
@transaction.atomic
def my_absences(request, organization_id):
    """The person's own absences (#1484): only hers, whoever she is; everyone's are in Configuração › Fluxos."""
    from django.core.exceptions import ValidationError
    from django.utils import timezone

    from .absences import absences, register_absence

    posted = request.method == "POST"
    form = AbsenceForm(request.POST if posted else None, people=_people(request.user), actor_id=request.user.pk)
    if posted and form.is_valid():
        try:
            with transaction.atomic():
                register_absence(
                    request.user,
                    user_id=request.user.pk,
                    substitute_id=form.cleaned_data["substitute"],
                    starts_at=form.cleaned_data["starts_at"],
                    ends_at=form.cleaned_data["ends_at"],
                )
        except ValidationError as error:
            form.apply(error)
        else:
            messages.success(request, gettext("Ausência registrada. As tarefas novas do período vão para quem cobre."))
            return redirect("flows:my-absences", organization_id=organization_id)
    now = timezone.now()
    own = [row for row in absences(request.user) if row.user_id == request.user.pk and row.ends_at > now]
    return render(
        request,
        TEMPLATES + "my_absences.html",
        {
            "organization_id": organization_id,
            "form": form,
            "rows": [(row, "scheduled" if row.starts_at > now else "current") for row in own],
            "people": _people_labels(request, [row.substitute_id for row in own]),
            **_section(request, "tasks"),
        },
        status=400 if posted else 200,
    )


@tenant_page()
@require_POST
def my_absence_remove(request, organization_id, sysid):
    from skeleton.common.exceptions import ConcurrentUpdate

    from .absences import absences, remove_absence
    from .models import FlowAbsence

    if not any(row.sysid == sysid and row.user_id == request.user.pk for row in absences(request.user)):
        raise Http404  # Another person's, another organization's or already removed: the same answer.
    try:
        remove_absence(request.user, absence_id=sysid, expected_revision=_revision(request))
    except FlowAbsence.DoesNotExist:
        raise Http404 from None
    except ConcurrentUpdate:
        messages.error(request, STALE)
    else:
        messages.success(request, gettext("Ausência removida. As tarefas novas voltam a chegar a você."))
    return redirect("flows:my-absences", organization_id=organization_id)


def _instance_rows(items):
    """The rows of the list of processes, with what tells one from another; no query per row."""
    from .engine import specification_of
    from .models import FlowDefinition
    from .presentation import summary

    versions = {(item.flow_key, item.flow_version) for item in items}
    specs = {
        (row.key, row.version): specification_of(row)
        for row in FlowDefinition.objects.filter(key__in={key for key, _ in versions})
        if (row.key, row.version) in versions
    }
    return [
        {
            "instance": item,
            "summary": summary(
                specs[(item.flow_key, item.flow_version)], {value.name: value.value for value in item.data}
            ),
            "steps": [step.label for step in item.active_steps],
        }
        for item in items
    ]


@tenant_page()
def instance_list(request, organization_id):
    """The processes the person follows: the ones she reads, started or takes part in."""
    page = _cursor_page(request, lambda cursor: FlowService().instances(actor=request.user, cursor=cursor))
    return render(
        request,
        TEMPLATES + "instances.html",
        {
            "organization_id": organization_id,
            "page": page,
            "rows": _instance_rows(page["items"]),
            **_section(request, "instances"),
        },
    )


def _current_steps(user, instance_id, spec, *, admin):
    """Where the process is, with whom and since when (#1484), for an instance already read."""
    from skeleton.service_api.flows import LIVE_RUNS, _names

    from .models import FlowStepRun, FlowTask
    from .presentation import due_words
    from .responsibilities import occupied_queues

    runs = list(FlowStepRun.objects.filter(instance_id=instance_id, status__in=LIVE_RUNS).order_by("sequence"))
    if not runs:
        return []
    opened = list(
        FlowTask.objects.filter(step_run__in=runs, status="open")
        .select_related("candidate_group", "candidate_role")
        .order_by("slot")
    )
    names = _names(user, [task.assignee_id for task in opened])
    occupied = occupied_queues(opened)
    found = []
    for run in runs:
        who, missing = [], None
        for task in (item for item in opened if item.step_run_id == run.pk):
            queue = task.candidate_group or task.candidate_role
            if task.assignee_id in names:
                who.append(names[task.assignee_id])
            elif queue is not None and queue.pk in occupied:
                who.append(gettext("a fila de %(queue)s") % {"queue": queue.name})
            else:
                missing = task.pk
        due = min((task.due_at for task in opened if task.step_run_id == run.pk and task.due_at), default=None)
        found.append(
            {
                "label": spec.step(run.step_key).title if spec.has_step(run.step_key) else gettext("Etapa"),
                "who": ", ".join(dict.fromkeys(who)),
                "since": run.created_at,
                "due": due_words(due) if due else "",
                "missing": missing,
                "reassign": missing if admin else None,
            }
        )
    return found


def _subject_link(request, organization_id, table_key, sysid):
    """The business record of the process, only for who reads it now: its name and its page."""
    from skeleton.access.policies import authorized_queryset
    from skeleton.system.registry import get_spec

    try:
        spec = get_spec(table_key)
        if not spec.expose_api:
            return None
        record = authorized_queryset(spec.model, user=request.user, action="read").filter(pk=sysid).first()
    except (KeyError, LookupError, PermissionDenied):
        return None
    if record is None:
        return None
    return {"label": str(record), "url": reverse("web:record", args=[organization_id, table_key, sysid])}


def _history_rows(items):
    """The history in words, the newest first; codes and identifiers stay in the API."""
    from . import presentation

    routing = {"gateway", "join", "step_completed"}  # The step that follows already tells it.
    rows = []
    for entry in reversed(items):
        if entry.kind in routing:
            continue
        details = {item.name: item.value for item in entry.detail}
        result = presentation.RESULTS.get(str(details.get("decision", "")), "")
        rows.append(
            {
                "title": presentation.history_title(entry.kind, entry.step_label),
                "at": entry.occurred_at,
                "actor_id": entry.actor_id,
                "detail": presentation.joined([result, entry.comment]),
            }
        )
    return rows


@tenant_page()
def instance_detail(request, organization_id, sysid):
    """One process: where it is, with whom and since when, then its steps, data and history."""
    service = FlowService()
    instance = service.instance(actor=request.user, instance_id=sysid)
    history = service.history(actor=request.user, instance_id=sysid, page_size=100)
    steps_page = service.steps(actor=request.user, instance_id=sysid, cursor=request.GET.get("steps") or None)
    from .diagram import for_instance
    from .engine import specification_of
    from .models import FlowDefinition
    from .policies import is_flow_admin

    admin = is_flow_admin(request.user)
    # Read through FlowService above: the instance, and so its frozen flow, is visible to the person.
    spec = specification_of(FlowDefinition.objects.get(key=instance.flow_key, version=instance.flow_version))
    data_rows = _data_rows(instance.data, spec.data_fields())
    people = _people_labels(
        request,
        (
            instance.starter_id,
            *(entry.actor_id for entry in history.items),
            *(row["value"] for row in data_rows if row["person"]),
        ),
    )
    return render(
        request,
        TEMPLATES + "instance.html",
        {
            "steps_page": steps_page,
            "organization_id": organization_id,
            "instance": instance,
            "current_steps": _current_steps(request.user, sysid, spec, admin=admin),
            "data_rows": data_rows,
            "starter": people.get(str(instance.starter_id), ""),
            "history": _history_rows(history.items),
            "people": people,
            "more_history": history.next_cursor is not None,
            "is_admin": admin,
            "can_cancel": not instance.finished_at
            and (admin or (instance.starter_id == request.user.pk and spec.starter_can_cancel)),
            "diagram": for_instance(instance.sysid, page_size=steps_page.page_size),
            "subject": _subject_link(request, organization_id, instance.subject_table, instance.subject_id),
            "subject_comments": _subject_comments(request, instance.subject_table, instance.subject_id),
            "flow_section": "instances",
        },
    )


def _describe_instance_action(request, organization_id, sysid, action):
    """Cancelling a process cannot be undone: it is confirmed, with the reason (#769)."""
    if action != "cancel":
        return None
    instance = FlowService().instance(actor=request.user, instance_id=sysid)
    return Confirmation(
        title=gettext("Cancelar processo"),
        subject=instance.label,
        message=gettext(
            "O processo para onde está: as tarefas abertas dele são canceladas e ele não pode ser retomado."
        ),
        submit_label=gettext("Cancelar processo"),
        cancel_url=reverse("flows:instance", kwargs={"organization_id": organization_id, "sysid": sysid}),
        hidden={"revision": instance.revision},
        reason_label=gettext("Motivo"),
        reason_max_length=MAX_COMMENT,
        context={"organization_id": organization_id},
    )


@tenant_page()
@confirmation_step(_describe_instance_action)
@require_POST
@transaction.atomic
def instance_action(request, organization_id, sysid, action):
    service = FlowService()
    arguments = {"actor": request.user, "instance_id": sysid, "expected_revision": _revision(request)}
    if action in ("cancel", "suspend"):
        arguments["reason"] = request.POST.get("reason", "")
    try:
        with transaction.atomic():
            getattr(service, action)(**arguments)
    except errors.Conflict as conflict:
        messages.error(request, STALE if conflict.code == "stale_revision" else conflict.detail)
    else:
        messages.success(request, gettext("Instância atualizada."))
    if request.POST.get("next") == "operations":  # "Tentar de novo" in the operations list (#1487).
        return redirect("flows:operations", organization_id=organization_id)
    return redirect("flows:instance", organization_id=organization_id, sysid=sysid)
