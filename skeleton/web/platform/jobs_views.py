"""Job queue at /platform/jobs/ (#40): explicit views over ``skeleton.jobs.operations``.

The page opens on the jobs that ran out of attempts and names each one, and what stopped it, in
words beside the codes (#1492). The list shows type, queue, organization, states and error codes, never the payload. A dead
job can be resent (attempts back to zero) or discarded; both need a recent authentication,
POST with CSRF and the ``updated_at`` the operator saw (CAS). GET never changes state.
"""

from __future__ import annotations

from urllib.parse import urlencode

from django import forms
from django.apps import apps
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.http import require_http_methods, require_safe

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.jobs.labels import error_label, job_labels
from skeleton.jobs.models import Job
from skeleton.jobs.operations import discard_dead_job, jobs_for_operators, queue_health, resend_dead_job, state_counts
from skeleton.jobs.registry import all_job_types
from skeleton.web.confirm import PLATFORM_TEMPLATE, Confirmation, confirmation_step
from skeleton.web.views import pagination

from .guards import platform_page

# What an operator looks for, the state that waits for a decision first; the page opens on it (#1492).
# The other states are in "Todos" and still answer to the address.
STATE_CHIPS = (
    (Job.State.DEAD, gettext_lazy("Esgotados")),
    (Job.State.QUEUED, gettext_lazy("Na fila")),
    (Job.State.SUCCEEDED, gettext_lazy("Concluídos")),
    ("all", gettext_lazy("Todos")),
)


class JobFilterForm(forms.Form):
    state = forms.ChoiceField(
        required=False, choices=(("all", gettext_lazy("Todos")), *Job.State.choices), widget=forms.HiddenInput
    )
    queue = forms.RegexField(required=False, max_length=64, regex=r"^[A-Za-z0-9_.:-]*$", widget=forms.Select)
    job_type = forms.RegexField(required=False, max_length=100, regex=r"^[A-Za-z0-9_.:-]*$", widget=forms.Select)

    def __init__(self, data, *, labels):
        super().__init__(data)
        types = sorted(((job.code, labels.get(job.code, job.code)) for job in all_job_types()), key=lambda row: row[1])
        queues = [(name, name) for name in sorted({job.queue for job in all_job_types()})]
        # A type or a queue no code registers any more can still be in the address and in the table.
        for name, empty, choices in (("queue", gettext("Todas"), queues), ("job_type", gettext("Todos"), types)):
            current = self.data.get(name, "")
            known = any(value == current for value, _label in choices)
            extra = [(current, current)] if current and not known else []
            self.fields[name].widget.choices = [("", empty), *choices, *extra]


class JobActionForm(forms.Form):
    action = forms.ChoiceField(choices=(("resend", gettext_lazy("Reenviar")), ("discard", gettext_lazy("Descartar"))))
    expected_updated_at = forms.DateTimeField()


def _organization_names(rows):
    ids = {row.job_organization_id for row in rows if row.job_organization_id}
    if not ids:
        return {}
    Organization = apps.get_model("sk_tenancy", "Organization")
    return dict(Organization.objects.filter(pk__in=ids).values_list("pk", "name"))


def _page(request):
    labels = job_labels()
    form = JobFilterForm(request.GET, labels=labels)
    chosen = {key: value for key, value in form.cleaned_data.items() if value} if form.is_valid() else {}
    state = chosen.pop("state", Job.State.DEAD)
    filters = {**chosen, "state": "" if state == "all" else state}
    rows = pagination(request, jobs_for_operators(**filters), validated_filters={**chosen, "state": state})
    names = _organization_names(rows)
    for row in rows:
        row.organization_name = names.get(row.job_organization_id, "")
        row.label = labels.get(row.job_type, "")
        row.error_label = error_label(row.last_error_class, row.last_error_code)
        row.error_id = ": ".join(filter(None, (row.last_error_class, row.last_error_code)))
    counts = state_counts()
    return render(
        request,
        "skeleton/web/platform/jobs.html",
        {
            "platform_section": "jobs",
            "rows": rows,
            "filter_form": form,
            "counts": counts,
            "state": state,
            "state_chips": [
                {
                    "label": label,
                    "url": f"{reverse('platform:jobs')}?{urlencode({**chosen, 'state': value})}",
                    "current": value == state,
                    "count": counts.get(value) if value == Job.State.DEAD else None,
                }
                for value, label in STATE_CHIPS
            ],
            "filtered": bool(chosen) or state != Job.State.DEAD,
            "health": queue_health(),
            "dead_state": Job.State.DEAD,
        },
    )


@platform_page
@require_safe
def jobs(request):
    return _page(request)


def _describe_discard(request, sysid):
    """Discarding a dead job cannot be undone: it leaves the queue for good (#955)."""
    if request.GET.get("action") != "discard":
        return None
    job = jobs_for_operators(state=Job.State.DEAD).filter(pk=sysid).first()
    if job is None:
        raise Http404
    return Confirmation(
        title=gettext("Descartar job"),
        subject=job_labels().get(job.job_type) or job.job_type,
        message=gettext(
            "O job sai da fila e não volta a ser executado; o efeito que ele faria não acontece. Não há como desfazer."
        ),
        submit_label=gettext("Descartar job"),
        cancel_url=reverse("platform:jobs"),
        eyebrow=gettext("Jobs"),
        hidden={"action": "discard", "expected_updated_at": job.updated_at.isoformat()},
        template=PLATFORM_TEMPLATE,
        context={"platform_section": "jobs"},
    )


@platform_page
@confirmation_step(_describe_discard)
@require_http_methods(["POST"])
@recent_authentication_required
def job_action(request, sysid):
    form = JobActionForm(request.POST)
    if not form.is_valid():
        messages.error(request, gettext("Pedido inválido. Atualize a página e tente de novo."))
        return redirect("platform:jobs")
    data = form.cleaned_data
    change = resend_dead_job if data["action"] == "resend" else discard_dead_job
    try:
        change(sysid, expected_updated_at=data["expected_updated_at"], actor=request.user)
    except ConcurrentUpdate:
        messages.error(request, gettext("O job mudou ou já não está esgotado. Atualize a página."))
        return redirect("platform:jobs")
    messages.success(
        request, gettext("Job reenviado para a fila.") if data["action"] == "resend" else gettext("Job descartado.")
    )
    return redirect("platform:jobs")
