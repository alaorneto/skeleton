from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.access.models import AccessGroup
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.common.text_query import parse_query
from skeleton.system.search import filter_text, search_people_rows
from skeleton.tenancy.setting_locks import locked_values
from skeleton.web.form_widgets import ChoiceCards, LiveMultipleChoiceField
from skeleton.web.live_search import LiveOption, live_search_response
from skeleton.web.views import tenant_page

from . import wording
from .catalog import default_reach, organization_flows, reading
from .models import FlowStepAssignment
from .policies import is_flow_admin
from .responsibilities import configure, humans, identifiers, reach
from .views import TEMPLATES, _people_labels, _revision


def render_catalog(request, rows, key, **context):
    if key:
        item = rows[0]
        context.update(item=item, diagram=item["diagram"])
    return render(request, TEMPLATES + "catalog.html", dict(rows=rows, **context))


@tenant_page()
@require_safe
def catalog(request, organization_id, key=None):
    flows, directory = organization_flows(request.user, key, request.GET.get("version") if key else None)
    if not key:
        rows = [{**row, "setup": _setup(row)} for _spec, row in flows]
        return render_catalog(request, rows, key, organization_id=organization_id)
    from skeleton.tenancy.business_hours import organization_calendar

    spec, row = flows[0]
    chosen = [item for (flow, _step), item in directory.settings.items() if flow == key]
    names = _people_labels(request, [person for item in chosen for person in item.people])
    row = {
        **row,
        "setup": _setup(row),
        "reading": reading(spec, row, directory, names=names, calendar=organization_calendar()),
        "can_copy": row["data_flow"] or spec.allow_copy,
    }
    context = {"organization_id": organization_id, "summary": _summary(row)}
    return render_catalog(request, [row], key, **context)


def _setup(row):
    """Whether a flow runs as it is, and the step to fix when nobody receives one."""
    step = next((item["key"] for item in row["steps"] if item["warning"]), "")
    configurable = next((item["key"] for item in row["steps"] if item["warning"] and item["configurable"]), "")
    return {"state": "unassigned" if step else "working", "step": configurable}


def _summary(row):
    origin = gettext("Da organização") if row["data_flow"] else gettext("Do aplicativo %(app)s") % {"app": row["app"]}
    version = gettext("versão %(version)s") % {"version": row["version"]}
    count = row["open_count"]
    opened = ngettext("%(count)s processo aberto", "%(count)s processos abertos", count) % {"count": count}
    return " · ".join((origin, version, opened))


@tenant_page()
@require_safe
def absences(request, organization_id):
    from .absences import absences as visible

    if not is_flow_admin(request.user):
        raise Http404
    now = timezone.now()
    rows = [
        (row, "ended" if row.ends_at <= now else "scheduled" if row.starts_at > now else "current")
        for row in visible(request.user)
    ]
    return render(
        request,
        TEMPLATES + "absences.html",
        dict(
            organization_id=organization_id,
            rows=rows,
            people=_people_labels(request, [i for r, _state in rows for i in (r.user_id, r.substitute_id)]),
        ),
    )


def options(kind, values=None, term=""):
    if values is not None:
        try:
            values = identifiers(values)
        except ValidationError:
            return []
    if kind == "groups":
        rows = AccessGroup.objects.order_by("name")
        rows = (
            rows.filter(pk__in=values)
            if values is not None
            else filter_text(rows, ("name",), parse_query(term, config="simple"), order=("name", "pk"))[:21]
        )
        return [LiveOption(str(g.pk), g.name) for g in rows]
    if kind != "people":
        raise Http404
    rows = humans().select_related("user", "user__profile").order_by("user__first_name")
    rows = (
        rows.filter(user_id__in=values)
        if values is not None
        else search_people_rows(rows, term, membership=True, email=False)[:21]
    )
    return [LiveOption(str(m.user_id), _person_name(m.user)) for m in rows]


def _person_name(user):
    """The name of a person, never an identifier: without one, what comes before the @ of the email."""
    name = getattr(getattr(user, "profile", None), "display_name", "") or user.get_full_name()
    return name.strip() or user.email.partition("@")[0]


@tenant_page()
def search(request, organization_id, kind):
    if not is_flow_admin(request.user):
        raise Http404
    try:
        return live_search_response(request, lambda term: options(kind, term=term))
    except ValidationError:
        return JsonResponse({"error": _("Revise os termos da busca.")}, status=400)


REACH_SHOWN = 100


def _assignment_form(request, organization_id, stored, step, locked):
    form = forms.Form(request.POST if request.method == "POST" else None)
    form.sections = [(None, [("groups", 6), ("people", 6)])]
    for kind, label in (("groups", _("Grupos")), ("people", _("Pessoas"))):
        form.fields[kind] = LiveMultipleChoiceField(
            label=label,
            source=reverse("flows:search", args=[organization_id, kind]),
            resolve=lambda values, k=kind: options(k, values),
            required=False,
            initial=getattr(stored, kind, []),
            disabled=locked,
            max_choices=100,
        )
    if step["kind"] == "approval":
        form.fields["mode"] = forms.ChoiceField(
            label=_("Como decide"),
            choices=(("queue", _("Quem pegar primeiro")), ("people", _("Cada pessoa decide"))),
            initial=getattr(stored, "mode", "queue"),
            disabled=locked,
            widget=ChoiceCards(
                descriptions={"queue": _("Uma pessoa assume e decide."), "people": _("Todos recebem a tarefa.")}
            ),
        )
        form.sections[0][1].append("mode")
    return form


def _reached(request, found):
    """The names behind a choice, with where each one comes from (#1487), and how many in all."""
    shown = list(found.items())[:REACH_SHOWN]
    names = _people_labels(request, [user for user, _group in shown])
    rows = [
        {
            "name": names.get(str(user)) or gettext("Pessoa sem nome"),
            "origin": gettext("Pelo grupo %(name)s") % {"name": origin} if origin else gettext("Escolhida aqui"),
        }
        for user, origin in shown
    ]
    return {"rows": rows, "total": len(found), "more": len(found) - len(shown)}


@tenant_page()
@require_http_methods(["GET", "POST"])
def assignments(request, organization_id, key, step):
    flows, directory = organization_flows(request.user, key)
    spec, row = flows[0]
    target = next((s for s in row["steps"] if s["key"] == step and s["configurable"]), None)
    if not target:
        raise Http404
    stored = FlowStepAssignment.objects.filter(flow_key=key, step_key=step).first()
    locked = "flows.assignments" in locked_values()
    form = _assignment_form(request, organization_id, stored, target, locked)
    definition = spec.step(step)
    in_use = stored if stored and (stored.groups or stored.people) else None
    if in_use:
        found = reach(in_use.groups, in_use.people)
    else:
        found = default_reach(definition, directory)
    preview = request.POST.get("operation") == "preview"
    status = 200
    if request.method == "POST":
        revision = request.POST.get("revision", "")
        reset = request.POST.get("operation") == "reset"
        if locked:
            status = 403
        elif not (revision.isascii() and revision.isdecimal() and len(revision) <= 19):
            form.add_error(None, _("Revisão inválida. Recarregue a página."))
            status = 400
        elif reset or form.is_valid():
            chosen = {"people": [], "groups": [], "mode": "queue"} if reset else {"mode": "queue", **form.cleaned_data}
            try:
                configure(
                    actor=request.user,
                    flow_key=key,
                    step_key=step,
                    expected_revision=_revision(request),
                    reset=reset,
                    preview=preview,
                    **chosen,
                )
                if not preview:
                    done = _("A etapa voltou ao padrão do fluxo.") if reset else _("Quem recebe a tarefa foi salvo.")
                    messages.success(request, done)
                    return redirect("flows:catalog-detail", organization_id, key)
                found = reach(chosen["groups"], chosen["people"])
            except ValidationError as error:
                form.add_error(None, " ".join(error.messages))
                status = 400
            except ConcurrentUpdate:
                form.add_error(None, _("A configuração mudou. Recarregue a página."))
                status = 409
        else:
            status = 400
    name = wording.step_name(definition)
    title = gettext("Quem aprova “%(step)s”") if target["kind"] == "approval" else gettext("Quem faz “%(step)s”")
    return render(
        request,
        TEMPLATES + "assignments.html",
        dict(
            organization_id=organization_id,
            form=form,
            flow=row,
            title=title % {"step": name},
            approval=target["kind"] == "approval",
            standard=wording.who_words(definition, spec, directory),
            customized=in_use is not None,
            preview=preview and status == 200,
            reached=_reached(request, found),
            locked=locked,
            revision=_revision(request) if request.method == "POST" else getattr(stored, "revision", 0),
        ),
        status=status,
    )
