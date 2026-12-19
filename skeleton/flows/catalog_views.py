from django import forms
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.access.models import AccessGroup
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.common.text_query import parse_query
from skeleton.system.search import filter_text, search_people_rows
from skeleton.tenancy.setting_locks import locked_values
from skeleton.web.form_widgets import LiveMultipleChoiceField
from skeleton.web.live_search import LiveOption, live_search_response
from skeleton.web.views import tenant_page

from .catalog import organization_catalog
from .models import FlowStepAssignment
from .policies import is_flow_admin
from .responsibilities import configure, humans, identifiers
from .views import TEMPLATES, _revision, _section


def render_catalog(request, rows, key, **context):
    if key:
        item = rows[0]
        context.update(item=item, diagram=item["diagram"])
    return render(request, TEMPLATES + "catalog.html", dict(rows=rows, **context))


@tenant_page()
@require_safe
def catalog(request, organization_id, key=None):
    rows = organization_catalog(request.user, key, request.GET.get("version") if key else None)
    return render_catalog(request, rows, key, organization_id=organization_id, **_section(request, "catalog"))


@tenant_page()
@require_safe
def absences(request, organization_id):
    from .absences import absences as visible
    from .views import _people_labels

    if not is_flow_admin(request.user):
        raise Http404
    rows = visible(request.user)
    return render(
        request,
        TEMPLATES + "absences.html",
        dict(
            organization_id=organization_id,
            rows=rows,
            people=_people_labels(request, [i for r in rows for i in (r.user_id, r.substitute_id)]),
            **_section(request, "absences"),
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
    return [
        LiveOption(
            str(m.user_id),
            getattr(getattr(m.user, "profile", None), "display_name", "") or m.user.get_full_name() or str(m.user_id),
        )
        for m in rows
    ]


@tenant_page()
def search(request, organization_id, kind):
    if not is_flow_admin(request.user):
        raise Http404
    try:
        return live_search_response(request, lambda term: options(kind, term=term))
    except ValidationError:
        return JsonResponse({"error": _("Revise os termos da busca.")}, status=400)


@tenant_page()
@require_http_methods(["GET", "POST"])
def assignments(request, organization_id, key, step):
    row = organization_catalog(request.user, key)[0]
    target = next((s for s in row["steps"] if s["key"] == step and s["configurable"]), None)
    if not target:
        raise Http404
    stored = FlowStepAssignment.objects.filter(flow_key=key, step_key=step).first()
    locked = "flows.assignments" in locked_values()
    form = forms.Form(request.POST if request.method == "POST" else None)
    for kind, label in (("groups", "Grupos"), ("people", "Pessoas")):
        form.fields[kind] = LiveMultipleChoiceField(
            label=label,
            source=reverse("flows:search", args=[organization_id, kind]),
            resolve=lambda values, k=kind: options(k, values),
            required=False,
            initial=getattr(stored, kind, []),
            disabled=locked,
            max_choices=100,
        )
    if target["kind"] == "approval":
        form.fields["mode"] = forms.ChoiceField(
            label=_("Distribuição"),
            choices=(("queue", "Fila"), ("people", "Uma vaga por pessoa")),
            initial=getattr(stored, "mode", "queue"),
            disabled=locked,
        )
    count = None
    status = 200
    if request.method == "POST":
        revision = request.POST.get("revision", "")
        reset = request.POST.get("operation") == "reset"
        preview = request.POST.get("operation") == "preview"
        if locked:
            status = 403
        elif not (revision.isascii() and revision.isdecimal() and len(revision) <= 19):
            form.add_error(None, _("Revisão inválida. Recarregue a página."))
            status = 400
        elif reset or form.is_valid():
            try:
                count = configure(
                    actor=request.user,
                    flow_key=key,
                    step_key=step,
                    expected_revision=_revision(request),
                    reset=reset,
                    preview=preview,
                    **(
                        {"people": [], "groups": [], "mode": "queue"}
                        if reset
                        else {"mode": "queue", **form.cleaned_data}
                    ),
                )
                if not preview:
                    return redirect("flows:catalog-detail", organization_id, key)
            except ValidationError as error:
                form.add_error(None, " ".join(error.messages))
                status = 400
            except ConcurrentUpdate:
                form.add_error(None, "A configuração mudou. Recarregue a página.")
                status = 409
        else:
            status = 400
    return render(
        request,
        TEMPLATES + "assignments.html",
        dict(
            organization_id=organization_id,
            form=form,
            count=count,
            locked=locked,
            step=target,
            revision=_revision(request) if request.method == "POST" else getattr(stored, "revision", 0),
        ),
        status=status,
    )
