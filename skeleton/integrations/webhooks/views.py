"""HTML pages of the organization's webhooks: ``/o/<org>/integrations/webhooks/`` (#63).

Only ``integrations.manage`` sees them (404 otherwise, as if they did not exist). Every POST
needs CSRF. Creating, changing, rotating and removing an endpoint also need a recent
authentication; resending a delivery and the ping need only the capability, CSRF and the
endpoint's revision (#327). The signing secret is rendered once, by creation and rotation, on
a page that is never cached.
"""

from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from skeleton.accounts.reauthentication import recent_authentication_required
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.tenancy.context import current_context
from skeleton.web.confirm import Confirmation, confirmation_step

from . import presentation, services

TEMPLATES = "skeleton/integrations/webhooks/"


def integrations_page(view):
    """Login, tenant, ``integrations.manage`` (404 without it) and MFA for capability holders."""

    @login_required
    @never_cache
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        from skeleton.access.capabilities import INTEGRATIONS_MANAGE, has_capability
        from skeleton.accounts.mfa import mfa_required

        if current_context().organization_id is None or not has_capability(request.user, INTEGRATIONS_MANAGE):
            raise Http404
        if mfa_required(request.user):
            return redirect("mfa_index")
        return view(request, *args, **kwargs)

    return wrapper


def _event_choices():
    """The webhook events grouped by the table they speak of (#957); the value stays the code."""
    from skeleton.events.registry import all_event_types
    from skeleton.system.registry import get_spec

    available = set(services.available_event_types())
    groups: dict[str, list[tuple[str, str]]] = {}
    for event_type in all_event_types():
        if event_type.code not in available:
            continue
        try:
            spec = get_spec(event_type.table_key)
        except (KeyError, LookupError):
            spec = None
        label = str(spec.label or spec.model._meta.verbose_name_plural) if spec is not None else event_type.table_key
        groups.setdefault(label, []).append((event_type.code, str(event_type.label or event_type.code)))
    return [(label, options) for label, options in sorted(groups.items())]


class EndpointForm(forms.Form):
    name = forms.CharField(
        label=gettext_lazy("Nome"),
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
    )
    url = forms.CharField(
        label=gettext_lazy("URL de entrega"),
        max_length=2000,
        help_text=gettext_lazy("Endereço HTTPS que recebe os eventos."),
        widget=forms.URLInput(attrs={"placeholder": "https://sistema.empresa.com.br/webhooks", "autocomplete": "off"}),
    )
    principal = forms.ChoiceField(
        label=gettext_lazy("Conta de serviço"),
        help_text=gettext_lazy("As entregas só falam de registros que essa conta pode ler."),
    )
    event_types = forms.MultipleChoiceField(
        label=gettext_lazy("Eventos"),
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Os eventos que este endereço recebe, por tabela."),
    )
    is_enabled = forms.BooleanField(
        label=gettext_lazy("Ativo"),
        required=False,
        initial=True,
        help_text=gettext_lazy("Desmarcado, para de receber entregas."),
    )
    revision = forms.IntegerField(widget=forms.HiddenInput, required=False)
    sections = (
        (gettext_lazy("Destino"), (("name", 4), ("url", 8), "principal")),
        (gettext_lazy("Eventos e funcionamento"), ("event_types", "is_enabled")),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from skeleton.accounts.models import AccountType, User

        accounts = User.objects.filter(
            account_type=AccountType.SERVICE,
            service_organization_id=current_context().organization_id,
            is_active=True,
        ).order_by("first_name", "sysid")
        self.fields["principal"].choices = [(str(user.pk), user.first_name or user.email) for user in accounts]
        self.fields["event_types"].choices = _event_choices()

    def service_data(self):
        data = dict(self.cleaned_data)
        data.pop("revision", None)
        return data


def _apply_error(form, error):
    if isinstance(error, ConcurrentUpdate):
        form.add_error(None, gettext("O webhook mudou. Atualize a página antes de tentar novamente."))
        return 409
    from skeleton.web.forms import form_error

    form_error(form, error)
    return 400


def _endpoint(sysid):
    from .models import WebhookEndpoint

    endpoint = WebhookEndpoint.objects.filter(pk=sysid).first()
    if endpoint is None:
        raise Http404
    return endpoint


def _crumbs(organization_id, *trail):
    """The path of a webhook page: settings, webhooks and ``(label, url)`` of what comes after."""
    kwargs = {"organization_id": organization_id}
    return [
        {"label": gettext("Configuração"), "url": reverse("web:organization-admin", kwargs=kwargs)},
        {"label": gettext("Webhooks"), "url": reverse("integrations:webhooks", kwargs=kwargs)},
        *({"label": label, "url": url} for label, url in trail),
    ]


def _endpoint_url(organization_id, endpoint):
    return reverse("integrations:webhook", kwargs={"organization_id": organization_id, "sysid": endpoint.pk})


def _form_page(request, organization_id, form, endpoint, status):
    context = {
        "organization_id": organization_id,
        "form": form,
        "endpoint": endpoint,
        "breadcrumbs": _crumbs(organization_id, (endpoint.name if endpoint else gettext("Novo webhook"), "")),
    }
    if endpoint is not None:
        from .models import WebhookEndpointHealth

        health = WebhookEndpointHealth.objects.filter(endpoint=endpoint).first()
        until = endpoint.previous_valid_until
        context |= {
            "situation": presentation.situation(endpoint, health.consecutive_failures if health else 0),
            "disabled_by_failures": endpoint.disabled_reason == services.CONSECUTIVE_FAILURES,
            "failures": health.consecutive_failures if health else 0,
            "secret_rows": [
                {
                    "title": gettext("Segredo de assinatura"),
                    "detail": gettext("O segredo anterior ainda vale até %(moment)s.")
                    % {"moment": date_format(timezone.localtime(until), "SHORT_DATETIME_FORMAT")}
                    if until is not None and until > timezone.now()
                    else gettext("Ao trocar, o anterior continua valendo por 24 horas."),
                    "action": {
                        "label": gettext("Rotacionar segredo"),
                        "url": reverse(
                            "integrations:webhook-rotate",
                            kwargs={"organization_id": organization_id, "sysid": endpoint.pk},
                        ),
                        "icon": "restore",
                    },
                }
            ],
        }
    return render(request, TEMPLATES + "form.html", context, status=status)


def _secret_page(request, organization_id, issued, *, created):
    endpoint = issued.endpoint
    title = gettext("Webhook criado") if created else gettext("Segredo rotacionado")
    return render(
        request,
        TEMPLATES + "secret.html",
        {
            "organization_id": organization_id,
            "endpoint": endpoint,
            "secret": issued.secret,
            "created": created,
            "title": title,
            "breadcrumbs": _crumbs(
                organization_id, (endpoint.name, _endpoint_url(organization_id, endpoint)), (title, "")
            ),
        },
        status=201 if created else 200,
    )


@integrations_page
def endpoint_list(request, organization_id):
    rows = [
        {"endpoint": endpoint, "situation": presentation.situation(endpoint, endpoint.failures)}
        for endpoint in presentation.endpoints_with_health()
    ]
    return render(request, TEMPLATES + "list.html", {"organization_id": organization_id, "rows": rows})


@integrations_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def endpoint_create(request, organization_id):
    form = EndpointForm(request.POST or None)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    issued = services.create_endpoint(actor=request.user, data=form.service_data())
            except ValidationError as exc:
                status = _apply_error(form, exc)
            else:
                return _secret_page(request, organization_id, issued, created=True)
        else:
            status = 400
    return _form_page(request, organization_id, form, None, status)


@integrations_page
@require_http_methods(["GET", "POST"])
@recent_authentication_required(allow_get=True)
@transaction.atomic
def endpoint_detail(request, organization_id, sysid):
    endpoint = _endpoint(sysid)
    initial = {
        "name": endpoint.name,
        "url": endpoint.url,
        "principal": str(endpoint.principal_id),
        "event_types": endpoint.event_types,
        "is_enabled": endpoint.is_enabled,
        "revision": endpoint.revision,
    }
    form = EndpointForm(request.POST or None, initial=initial)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic():
                    services.update_endpoint(
                        endpoint,
                        actor=request.user,
                        data=form.service_data(),
                        expected_revision=form.cleaned_data["revision"] or 0,
                    )
            except (ValidationError, ConcurrentUpdate) as exc:
                status = _apply_error(form, exc)
            else:
                messages.success(request, gettext("Webhook atualizado."))
                return redirect("integrations:webhook", organization_id=organization_id, sysid=endpoint.pk)
        else:
            status = 400
    return _form_page(request, organization_id, form, endpoint, status)


def _revision(request):
    try:
        return int(request.POST.get("revision", ""))
    except ValueError:
        return -1


def _endpoint_confirmation(organization_id, endpoint, **texts):
    url = _endpoint_url(organization_id, endpoint)
    return Confirmation(
        subject=endpoint.name,
        cancel_url=url,
        hidden={"revision": endpoint.revision},
        context={
            "organization_id": organization_id,
            "breadcrumbs": _crumbs(organization_id, (endpoint.name, url), (texts["title"], "")),
        },
        **texts,
    )


def _describe_rotate(request, organization_id, sysid):
    return _endpoint_confirmation(
        organization_id,
        _endpoint(sysid),
        title=gettext("Rotacionar o segredo"),
        message=gettext(
            "Um segredo novo passa a assinar as entregas. O anterior continua valendo por 24 horas: "
            "troque-o no receptor nesse prazo, ou ele passa a recusar as entregas."
        ),
        submit_label=gettext("Rotacionar segredo"),
    )


def _describe_delete(request, organization_id, sysid):
    return _endpoint_confirmation(
        organization_id,
        _endpoint(sysid),
        title=gettext("Remover webhook"),
        message=gettext("O endereço deixa de receber eventos desta organização na hora. Não há como desfazer."),
        submit_label=gettext("Remover webhook"),
    )


@integrations_page
@confirmation_step(_describe_rotate)
@require_POST
@recent_authentication_required
@transaction.atomic
def endpoint_rotate(request, organization_id, sysid):
    endpoint = _endpoint(sysid)
    try:
        with transaction.atomic():
            issued = services.rotate_secret(endpoint, actor=request.user, expected_revision=_revision(request))
    except ConcurrentUpdate:
        messages.error(request, gettext("O webhook mudou. Atualize a página antes de tentar novamente."))
        return redirect("integrations:webhook", organization_id=organization_id, sysid=endpoint.pk)
    return _secret_page(request, organization_id, issued, created=False)


@integrations_page
@confirmation_step(_describe_delete)
@require_POST
@recent_authentication_required
@transaction.atomic
def endpoint_delete(request, organization_id, sysid):
    endpoint = _endpoint(sysid)
    try:
        with transaction.atomic():
            services.delete_endpoint(endpoint, actor=request.user, expected_revision=_revision(request))
    except ConcurrentUpdate:
        messages.error(request, gettext("O webhook mudou. Atualize a página antes de tentar novamente."))
        return redirect("integrations:webhook", organization_id=organization_id, sysid=endpoint.pk)
    messages.success(request, gettext("Webhook %(name)s removido.") % {"name": endpoint.name})
    return redirect(reverse("integrations:webhooks", kwargs={"organization_id": organization_id}))


@integrations_page
def delivery_list(request, organization_id, sysid):
    """The endpoint's deliveries, newest first; the receiver's answer is shown escaped and at most 1 KB."""
    from skeleton.web.views import pagination

    from .models import WebhookDelivery

    endpoint = _endpoint(sysid)
    rows = pagination(request, WebhookDelivery.objects.filter(endpoint=endpoint).order_by("-created_at", "sysid"))
    return render(
        request,
        TEMPLATES + "deliveries.html",
        {
            "organization_id": organization_id,
            "endpoint": endpoint,
            "rows": rows,
            "deliveries": presentation.delivery_rows(rows),
            "breadcrumbs": _crumbs(
                organization_id, (endpoint.name, _endpoint_url(organization_id, endpoint)), (gettext("Entregas"), "")
            ),
        },
    )


def _log_action(request, organization_id, endpoint, action):
    from django.core.exceptions import ValidationError

    try:
        with transaction.atomic():
            action()
    except ConcurrentUpdate:
        messages.error(request, gettext("O webhook mudou. Atualize a página antes de tentar novamente."))
    except ValidationError:
        messages.error(request, gettext("O webhook está desligado: marque Ativo e salve antes de reenviar ou testar."))
    else:
        messages.success(request, gettext("Envio pedido. O resultado aparece aqui em instantes; atualize a página."))
    return redirect("integrations:webhook-deliveries", organization_id=organization_id, sysid=endpoint.pk)


@integrations_page
@require_POST
@transaction.atomic
def delivery_resend(request, organization_id, sysid, delivery_id):
    from .log import resend_delivery
    from .models import WebhookDelivery

    endpoint = _endpoint(sysid)
    delivery = WebhookDelivery.objects.filter(pk=delivery_id, endpoint=endpoint).first()
    if delivery is None:
        raise Http404
    return _log_action(
        request,
        organization_id,
        endpoint,
        lambda: resend_delivery(delivery, actor=request.user, expected_revision=_revision(request)),
    )


@integrations_page
@require_POST
@transaction.atomic
def endpoint_ping(request, organization_id, sysid):
    from .log import ping_endpoint

    endpoint = _endpoint(sysid)
    return _log_action(
        request,
        organization_id,
        endpoint,
        lambda: ping_endpoint(endpoint, actor=request.user, expected_revision=_revision(request)),
    )
