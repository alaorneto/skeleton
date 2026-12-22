"""People of the organization (#1485): members, one person, invitations, removal and their tasks.

``skeleton.web.views`` keeps the routes of the access area (``/access/<resource>/``) and hands
memberships and invitations to these pages, already gated by the resource's capability. Names of
roles and groups are for whoever reads the member list; what a person can do, and changing it, is
for who manages access. Every write goes through ``skeleton.access`` or ``skeleton.tenancy``.
"""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_lazy, ngettext
from django.views.decorators.http import require_http_methods

from skeleton.access import assignments, overview
from skeleton.access.capabilities import (
    ACCESS_MANAGE,
    APPS_MANAGE,
    BILLING_VIEW,
    EXTERNAL_MANAGE,
    INVITATIONS_MANAGE,
    MEMBERS_MANAGE,
    MEMBERS_VIEW,
    capabilities_for,
    membership_holds_capability,
    require_resource_capability,
)
from skeleton.access.policies import is_organization_admin, table_permissions
from skeleton.common.exceptions import ConcurrentUpdate, LiveReferencesExist, ManagedRecord, RecordSealed
from skeleton.web.icons import concept_icon
from skeleton.web.live_search import live_search_response
from skeleton.web.people import people_labels
from skeleton.web.people_forms import (
    HandOverForm,
    InvitationForm,
    MemberAccessForm,
    all_groups,
    all_roles,
    display_name,
    people_options,
)
from skeleton.web.templatetags.skeleton_format import moment
from skeleton.web.views import form_error, member_limit_meter, pagination, tenant_page

FAILURES = (ValidationError, IntegrityError, ConcurrentUpdate, LiveReferencesExist, RecordSealed, ManagedRecord)
SEARCH_LIMIT = 50
HISTORY_LIMIT = 5
STATES = (
    ("active", gettext_lazy("Ativas")),
    ("no_access", gettext_lazy("Sem acesso ainda")),
    ("left", gettext_lazy("Quem já saiu")),
)


def access_url(organization_id: Any, resource: str, page: str = "list", sysid: Any = None) -> str:
    kwargs = {"organization_id": organization_id, "resource": resource}
    if sysid is not None:
        kwargs["sysid"] = sysid
    return reverse(f"web:access-{page}", kwargs=kwargs)


def trail(organization_id: Any, resource: str, label: Any, current: Any, *between: dict[str, Any]) -> list[Any]:
    return [
        {"label": label, "url": access_url(organization_id, resource)},
        *between,
        {"label": current},
    ]


def _identifier(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except ValueError:
        return None


# --- Members -----------------------------------------------------------------------------------


def _member_rows(rows: Any) -> list[dict[str, Any]]:
    members = list(rows)
    held = overview.holdings(members)
    useful = overview.useful_roles()
    result = []
    for member in members:
        mine = held[member.pk]
        roles = {role.pk for role in mine.roles} | {role.pk for items in mine.group_roles.values() for role in items}
        here = member.is_active and member.deleted_at is None
        result.append(
            {
                "record": member,
                "name": display_name(member.user),
                "email": member.user.email,
                "service_account": member.user.is_service_account,
                "roles": ", ".join(role.name for role in mine.roles),
                "groups": ", ".join(group.name for group in mine.groups),
                "here": here,
                "has_access": bool(roles & useful),
            }
        )
    return result


def member_list(request: Any, organization_id: Any) -> Any:
    """Who is part of the organization, with role, groups and who still has no access to anything."""
    from skeleton.access.models import GroupMember, GroupRole, MemberRole
    from skeleton.system.search import search_people_rows
    from skeleton.tenancy.models import Membership

    source = request.POST if request.method == "POST" else request.GET
    state = source.get("state") if source.get("state") in dict(STATES) else "active"
    term = (request.POST.get("q") or "").strip()[:100] if request.method == "POST" else ""
    role_id, group_id = _identifier(source.get("role")), _identifier(source.get("group"))
    rows = Membership.objects.select_related("user__profile")
    if state == "left":
        rows = rows.with_deleted().exclude(is_active=True, deleted_at__isnull=True)
    else:
        rows = rows.filter(is_active=True)
    if state == "no_access":
        rows = rows.exclude(overview.with_access(overview.useful_roles()))
    if role_id and state != "left":
        rows = rows.filter(overview.with_access([role_id]))
    if group_id and state != "left":
        rows = rows.filter(
            pk__in=GroupMember.objects.filter(group_id=group_id, group__deleted_at__isnull=True).values("membership_id")
        )
    params = {
        name: str(value)
        for name, value in (("state", state if state != "active" else ""), ("role", role_id), ("group", group_id))
        if value
    }
    if term:
        # The term never goes into a URL: the filtered list shows its first rows and asks to go on typing.
        found = list(search_people_rows(rows, term, membership=True)[: SEARCH_LIMIT + 1])
        page, more = _member_rows(found[:SEARCH_LIMIT]), len(found) > SEARCH_LIMIT
        pages = None
    else:
        pages = pagination(request, rows.order_by("user__email", "pk"), validated_filters=params)
        page, more = _member_rows(pages.object_list), False
    base = access_url(organization_id, "memberships")

    def link(name: str) -> str:
        from urllib.parse import urlencode

        others = {key: value for key, value in params.items() if key != "state"}
        query = urlencode({**({"state": name} if name != "active" else {}), **others})
        return base + (f"?{query}" if query else "")

    in_use = {
        *MemberRole.objects.values_list("role_id", flat=True).distinct(),
        *GroupRole.objects.values_list("role_id", flat=True).distinct(),
    }
    capabilities = capabilities_for(request.user)
    return render(
        request,
        "skeleton/web/people/members.html",
        {
            "title": gettext("Membros"),
            "organization_id": organization_id,
            "list_url": base,
            "members": page,
            "rows": pages,
            "more": more,
            "term": term,
            "state": state,
            "chips": [{"label": label, "url": link(name), "current": state == name} for name, label in STATES],
            "roles": [role for role in all_roles() if role.pk in in_use],
            "groups": all_groups(),
            "role_id": str(role_id or ""),
            "group_id": str(group_id or ""),
            "meter": member_limit_meter(organization_id),
            "can_invite": INVITATIONS_MANAGE in capabilities,
            "can_bring_back": {INVITATIONS_MANAGE, MEMBERS_MANAGE} <= capabilities,
            "left_url": link("left"),
            "external_url": reverse("web:external", kwargs={"organization_id": organization_id})
            if EXTERNAL_MANAGE in capabilities
            else "",
        },
    )


@tenant_page(capability=ACCESS_MANAGE)
def people_search(request: Any, organization_id: Any) -> Any:
    """Active members by name or e-mail, for the fields that choose people (the term only by POST)."""
    from django.http import JsonResponse

    try:
        return live_search_response(request, lambda term: people_options(term=term))
    except ValidationError:
        return JsonResponse({"error": gettext("Revise os termos da busca.")}, status=400)


# --- One person --------------------------------------------------------------------------------


def _open_membership(sysid: Any) -> Any:
    from skeleton.tenancy.models import Membership

    membership = Membership.objects.select_related("user__profile").filter(pk=sysid).first()
    if membership is None:
        raise Http404
    return membership


def _digest(version: str, roles: list[Any], groups: list[Any]) -> str:
    """What the preview showed: saving takes exactly that choice, on top of exactly that state."""
    parts = [version, *sorted(str(role.pk) for role in roles), "/", *sorted(str(group.pk) for group in groups)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _copied(request: Any, person: str) -> tuple[Any, dict[str, Any]]:
    """The roles and groups of another person (``?copy=``), only to fill the form: nothing is saved."""
    source = _identifier(request.GET.get("copy"))
    if source is None:
        return None, {}
    member = overview.active_members().filter(pk=source).first()
    if member is None:
        raise Http404
    held = overview.holdings([member])[member.pk]
    return member, {
        "roles": [str(role.pk) for role in held.roles],
        "groups": [str(group.pk) for group in held.groups],
    }


def member_page(request: Any, organization_id: Any, sysid: Any) -> Any:
    """What the person can do, where each access comes from, and their roles and groups to change."""
    membership = _open_membership(sysid)
    capabilities = capabilities_for(request.user)
    manages = ACCESS_MANAGE in capabilities
    if request.method == "POST":
        require_resource_capability(request.user, ACCESS_MANAGE)
    held = overview.holdings([membership])[membership.pk]
    name = display_name(membership.user)
    context: dict[str, Any] = {
        "title": name,
        "person": name,
        "membership": membership,
        "email": gettext("Conta de serviço") if membership.user.is_service_account else membership.user.email,
        "organization_id": organization_id,
        "breadcrumbs": trail(organization_id, "memberships", gettext("Membros"), name),
        "held": held,
        "roles_text": ", ".join(role.name for role in held.roles),
        "groups_text": ", ".join(group.name for group in held.groups),
        "manages": manages,
        "can_remove": MEMBERS_MANAGE in capabilities
        and membership.is_active
        and (manages or not membership_holds_capability(membership)),
        "list_url": access_url(organization_id, "memberships"),
        "delete_url": access_url(organization_id, "memberships", "delete", membership.pk),
        "origin": _origin(membership),
    }
    if not membership.is_active:
        context["can_bring_back"] = {INVITATIONS_MANAGE, MEMBERS_MANAGE} <= capabilities
        status = 409 if request.method == "POST" else 200  # They left while the page was open.
        return render(request, "skeleton/web/people/member.html", context, status=status)
    if not manages:
        return render(request, "skeleton/web/people/member.html", context)
    return _managed_member_page(request, organization_id, membership, held, context)


def _managed_member_page(request: Any, organization_id: Any, membership: Any, held: Any, context: Any) -> Any:
    person = context["person"]
    access = overview.member_access(membership, held)
    administration = overview.administration_rows(held)
    has_access = bool(administration) or any(not row.blocked for row in access)
    copied_from, copied = _copied(request, person)
    first = not has_access and copied_from is None and request.POST.get("roles") is None
    version = assignments.member_access_version(membership)
    initial = copied or {
        "roles": [str(role.pk) for role in held.roles],
        "groups": [str(group.pk) for group in held.groups],
    }
    form = MemberAccessForm(
        request.POST if request.method == "POST" else None,
        initial={**initial, "version": version},
        first=first,
        person=person,
    )
    status, preview, confirm = 200, None, ""
    if request.method == "POST":
        allowed = {*form.fields, "confirm", "csrfmiddlewaretoken"}
        if set(request.POST) - allowed:
            form.add_error(None, gettext("Campo não permitido."))
            status = 400
        elif not form.is_valid():
            status = 400
        else:
            roles, groups = form.roles(), form.groups()
            values = {
                "user": request.user,
                "roles": roles,
                "groups": groups,
                "expected_version": form.cleaned_data["version"],
            }
            digest = _digest(form.cleaned_data["version"], roles, groups)
            try:
                change = assignments.preview_member_access(membership, **values)
                gives_administration = change.administration_after != change.administration_before
                direct = not has_access and not gives_administration
                if direct or request.POST.get("confirm") == digest:
                    assignments.set_member_access(membership, **values)
                    messages.success(request, gettext("Acesso de %(person)s salvo.") % {"person": person})
                    if ACCESS_MANAGE not in capabilities_for(request.user):
                        return redirect("web:dashboard", organization_id=organization_id)  # Gave up their own.
                    return redirect(access_url(organization_id, "memberships", "edit", membership.pk))
            except FAILURES as exc:
                status = form_error(form, exc)
            else:
                confirm = digest
                preview = _preview_rows(change)
    elif copied_from is not None:
        context["copied_from"] = display_name(copied_from.user)
    context.update(
        form=form,
        access=access,
        administration=administration,
        has_access=has_access,
        sees_all=any(role.is_builtin and role.code == "organization_admin" for role in _all_roles(held)),
        preview=preview,
        confirm=confirm,
        grants=_direct_grants(request, membership),
        history=_history(request, membership),
        tasks=_tasks(request, membership),
        copy_url=reverse("web:member-copy", kwargs={"organization_id": organization_id, "sysid": membership.pk}),
        tasks_url=reverse("web:member-tasks", kwargs={"organization_id": organization_id, "sysid": membership.pk}),
        can_apps=APPS_MANAGE in capabilities_for(request.user),
        can_view_audit=is_organization_admin(request.user)
        or any(action == "audit" for _, action in table_permissions(request.user)),
    )
    return render(request, "skeleton/web/people/member.html", context, status=status)


def _all_roles(held: Any) -> list[Any]:
    return [*held.roles, *(role for roles in held.group_roles.values() for role in roles)]


def _table_of_app(table: str, app: str) -> str:
    """ "Fornecedores · Compras"; once when the app and its table have the same name."""
    return table if not app or table.casefold() == app.casefold() else f"{table} · {app}"


def _preview_rows(change: Any) -> list[dict[str, Any]]:
    rows = [
        {"title": _table_of_app(item.table, item.app), "detail": item.detail, "text": item.text, "kind": item.kind}
        for item in overview.compare_access(change.before, change.after)
    ]
    before, after = dict(change.administration_before), dict(change.administration_after)
    top = [
        {"title": what, "detail": source, "text": gettext("Passa a poder"), "kind": "gain"}
        for what, source in after.items()
        if what not in before
    ]
    top += [
        {"title": what, "detail": source, "text": gettext("Deixa de poder"), "kind": "lose"}
        for what, source in before.items()
        if what not in after
    ]
    return [*top, *rows]


def _origin(membership: Any) -> str:
    """How the person came in: the invitation or the request that let them in, when one did."""
    from skeleton.tenancy.models import Invitation, JoinRequest

    if Invitation.objects.filter(accepted_by=membership.user_id).exists():
        return gettext("Convite")
    request = JoinRequest.objects.filter(user_id=membership.user_id, status="approved").order_by("-decided_at").first()
    if request is None:
        return ""
    if request.channel == "link":
        return gettext("Link de ingresso")
    if request.channel == "domain":
        return gettext("Domínio de e-mail")
    if request.channel == "sso":
        return gettext("Provedor de login")
    return gettext("Pedido aprovado")


def _direct_grants(request: Any, membership: Any) -> list[dict[str, Any]]:
    """Accesses to one record given to this person directly, one line per record."""
    from skeleton.access.models import RecordGrant
    from skeleton.web.role_views import grant_rows

    grants = RecordGrant.objects.filter(membership=membership).select_related("table").order_by("created_at", "pk")
    return grant_rows(grants[:100], user=request.user)


def _history(request: Any, membership: Any) -> list[dict[str, Any]]:
    """The last changes of roles and groups, from the links themselves (kept when they are taken back)."""
    from skeleton.access.models import GroupMember, MemberRole

    texts = {
        (MemberRole, True): gettext_lazy("Recebeu o papel %(name)s"),
        (MemberRole, False): gettext_lazy("Deixou o papel %(name)s"),
        (GroupMember, True): gettext_lazy("Entrou no grupo %(name)s"),
        (GroupMember, False): gettext_lazy("Saiu do grupo %(name)s"),
    }
    events = []
    for model, relation in ((MemberRole, "role"), (GroupMember, "group")):
        links = model.objects.with_deleted().filter(membership=membership).select_related(relation)
        for link in links.order_by("-updated_at")[:20]:
            name = getattr(link, relation).name
            events.append((link.created_at, link.created_by, texts[(model, True)] % {"name": name}))
            if link.deleted_at is not None:
                events.append((link.deleted_at, link.deleted_by, texts[(model, False)] % {"name": name}))
    events.sort(key=lambda event: event[0], reverse=True)
    names = people_labels([actor for _, actor, _ in events[:HISTORY_LIMIT]], actor=request.user)
    return [
        {"at": at, "text": text, "who": names.get(str(actor), "") if actor else ""}
        for at, actor, text in events[:HISTORY_LIMIT]
    ]


def _tasks(request: Any, membership: Any) -> Any:
    from skeleton.flows.handover import open_tasks_of

    return open_tasks_of(membership.user_id, actor=request.user)


def _task_text(task: Any) -> str:
    """ "Aprovar compra (SC-0012, até 22/12)", for the sentence under the choice of who takes them."""
    from django.utils.formats import date_format

    details = [task.number] if task.number else []
    if task.due_at is not None:
        day = date_format(timezone.localtime(task.due_at), "d/m")
        late = task.due_at < timezone.now()
        details.append(gettext("atrasada") if late else gettext("até %(day)s") % {"day": day})
    return f"{task.step_label} ({', '.join(details)})" if details else task.step_label


def _tasks_initial(tasks: Any) -> dict[str, str]:
    return {"tasks": " ".join(f"{task.sysid}:{task.revision}" for task in tasks)}


def _hand_over(request: Any, form: Any, tasks: Any, membership: Any) -> None:
    """Pass the tasks shown to the chosen person and say what went and what stayed."""
    from skeleton.flows.handover import hand_over

    recipient = form.cleaned_data.get("to_user_id")
    if not recipient or not tasks:
        return
    if str(recipient) == str(membership.user_id):
        raise ValidationError({"to_user_id": gettext("Escolha outra pessoa.")})
    mine = {task.sysid for task in tasks}
    result = hand_over([item for item in form.items() if item[0] in mine], actor=request.user, to_user_id=recipient)
    if result.done:
        messages.success(
            request, gettext("Tarefas passadas para outra pessoa: %(count)s.") % {"count": len(result.done)}
        )
    stayed = len(tasks) - len(result.done)
    if stayed:
        messages.warning(
            request,
            gettext("Tarefas que não puderam ser passadas: %(count)s. Veja em Processos, nas tarefas paradas.")
            % {"count": stayed},
        )


@tenant_page(capability=ACCESS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def member_copy(request: Any, organization_id: Any, sysid: Any, resource: str = "memberships") -> Any:
    """Choose whose roles and groups fill the person's form; saving is still the person's page."""
    from django import forms

    from skeleton.web.people_forms import people_field

    membership = _open_membership(sysid)
    person = display_name(membership.user)
    form = forms.Form(request.POST if request.method == "POST" else None)
    form.fields["people"] = people_field(organization_id, label=gettext("De quem copiar"), required=True, max_choices=1)
    if request.method == "POST" and form.is_valid():
        url = access_url(organization_id, "memberships", "edit", membership.pk)
        return redirect(f"{url}?copy={form.cleaned_data['people'][0]}")
    page = access_url(organization_id, "memberships", "edit", membership.pk)
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": gettext("Copiar o acesso de outra pessoa"),
            "description": gettext("Os papéis e grupos dela entram no formulário de %(person)s. Você confere e salva.")
            % {"person": person},
            "form": form,
            "submit_label": gettext("Continuar"),
            "organization_id": organization_id,
            "cancel_url": page,
            "breadcrumbs": trail(
                organization_id,
                "memberships",
                gettext("Membros"),
                gettext("Copiar acesso"),
                {"label": person, "url": page},
            ),
        },
        status=400 if form.is_bound else 200,
    )


@tenant_page(capability=ACCESS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def member_tasks(request: Any, organization_id: Any, sysid: Any, resource: str = "memberships") -> Any:
    """Pass the person's open tasks to someone else, without removing them."""
    membership = _open_membership(sysid)
    person = display_name(membership.user)
    page = access_url(organization_id, "memberships", "edit", membership.pk)
    tasks = _tasks(request, membership)
    if not tasks:
        messages.info(request, gettext("%(person)s não tem tarefas abertas.") % {"person": person})
        return redirect(page)
    form = HandOverForm(
        request.POST if request.method == "POST" else None,
        initial=_tasks_initial(tasks),
        organization_id=organization_id,
        count=len(tasks),
        required=True,
    )
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                _hand_over(request, form, tasks, membership)
                return redirect(page)
            except ValidationError as exc:
                status = form_error(form, exc)
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": gettext("Passar as tarefas de %(person)s") % {"person": person},
            "description": overview.join_words(_task_text(task) for task in tasks) + ".",
            "form": form,
            "submit_label": gettext("Passar tarefas"),
            "organization_id": organization_id,
            "cancel_url": page,
            "breadcrumbs": trail(
                organization_id, "memberships", gettext("Membros"), gettext("Tarefas"), {"label": person, "url": page}
            ),
        },
        status=status,
    )


# --- Removal -----------------------------------------------------------------------------------


def member_remove(request: Any, organization_id: Any, sysid: Any) -> Any:
    """What the person loses, who takes their tasks and what stays pending in each app."""
    from django import forms

    from skeleton.access.models import RecordGrant
    from skeleton.access.services import delete_membership, organization_lock
    from skeleton.tenancy.models import Membership

    membership = _open_membership(sysid)
    person = display_name(membership.user)
    held = overview.holdings([membership])[membership.pk]
    tasks = _tasks(request, membership)
    data = request.POST if request.method == "POST" else None
    form: Any = (
        HandOverForm(data, initial=_tasks_initial(tasks), organization_id=organization_id, count=len(tasks))
        if tasks
        else forms.Form(data)
    )
    form.fields["revision"] = forms.IntegerField(min_value=1, widget=forms.HiddenInput, initial=membership.revision)
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                with transaction.atomic(), organization_lock(request.user, capability=MEMBERS_MANAGE):
                    locked = Membership.objects.select_for_update().filter(pk=membership.pk).first()
                    if locked is None or locked.revision != form.cleaned_data["revision"]:
                        raise ConcurrentUpdate("The membership changed.")
                    if tasks:
                        _hand_over(request, form, tasks, membership)
                    delete_membership(locked, user=request.user)
            except FAILURES as exc:
                _forget_messages(request)
                status = form_error(form, exc)
            else:
                messages.success(request, gettext("%(person)s saiu da organização.") % {"person": person})
                if membership.user_id == request.user.pk:
                    return redirect("web:home")
                return redirect(access_url(organization_id, "memberships"))
        else:
            status = 400
    lost = [gettext("%(person)s fica sem acesso a esta organização na hora.") % {"person": person}]
    grants = RecordGrant.objects.filter(membership=membership).values("table_id", "record_sysid").distinct().count()
    lost.extend(_what_is_lost(held, grants))
    lost += [
        gettext("O que a pessoa cadastrou continua na organização."),
        gettext("Você pode trazê-la de volta; papéis e grupos precisam ser escolhidos de novo."),
    ]
    page = access_url(organization_id, "memberships", "edit", membership.pk)
    return render(
        request,
        "skeleton/web/people/confirm.html",
        {
            "title": gettext("Remover %(person)s") % {"person": person},
            "subtitle": " · ".join(
                part for part in (membership.user.email, ", ".join(role.name for role in held.roles)) if part
            ),
            "leaving": membership,
            "form": form,
            "form_title": gettext("Tarefas abertas de %(person)s") % {"person": person} if tasks else "",
            "form_help": overview.join_words(_task_text(task) for task in tasks) + "." if tasks else "",
            "consequences": lost,
            "submit_label": gettext("Remover da organização"),
            "submit_icon": "logout",
            "organization_id": organization_id,
            "cancel_url": page,
            "breadcrumbs": trail(
                organization_id, "memberships", gettext("Membros"), gettext("Remover"), {"label": person, "url": page}
            ),
        },
        status=status,
    )


def _forget_messages(request: Any) -> None:
    """The refusal rolled everything back: no notice of a task that did not go stays queued."""
    storage = messages.get_messages(request)
    storage._queued_messages = []


def _what_is_lost(held: Any, grants: int) -> list[str]:
    roles = overview.join_words(role.name for role in held.roles)
    groups = overview.join_words(group.name for group in held.groups)
    lines = []
    if roles and groups:
        lines.append(
            gettext("Deixa os papéis (%(roles)s) e os grupos (%(groups)s).") % {"roles": roles, "groups": groups}
        )
    elif roles:
        lines.append(gettext("Deixa os papéis: %(roles)s.") % {"roles": roles})
    elif groups:
        lines.append(gettext("Deixa os grupos: %(groups)s.") % {"groups": groups})
    if grants:
        lines.append(gettext("Perde o acesso direto dado a registros: %(count)s.") % {"count": grants})
    return lines


# --- Invitations -------------------------------------------------------------------------------


def invitation_list(request: Any, organization_id: Any) -> Any:
    """Invitations not accepted yet, the expired first; who already came in is in the member list."""
    from django.db.models import Case, IntegerField, Value, When

    from skeleton.tenancy.models import Invitation, InvitationGroup

    now = timezone.now()
    queryset = (
        Invitation.objects.filter(accepted_at__isnull=True)
        .select_related("role")
        .order_by(
            Case(When(expires_at__lte=now, then=Value(0)), default=Value(1), output_field=IntegerField()),
            "expires_at",
            "pk",
        )
    )
    rows = pagination(request, queryset)
    invitations = list(rows.object_list)
    groups: dict[Any, list[str]] = {}
    for link in (
        InvitationGroup.objects.filter(invitation__in=invitations, group__deleted_at__isnull=True)
        .select_related("group")
        .order_by("group__name")
    ):
        groups.setdefault(link.invitation_id, []).append(link.group.name)
    manages = ACCESS_MANAGE in capabilities_for(request.user)
    rows.object_list = [
        {
            "record": item,
            "groups": ", ".join(groups.get(item.pk, ())),
            "expired": item.expires_at <= now,
            "state": "expired" if item.expires_at <= now else "pending",
            "state_text": format_html(
                gettext("Venceu em {date}") if item.expires_at <= now else gettext("Vale até {date}"),
                date=moment(item.expires_at, "date"),
            ),
            "sent_at": item.created_at,
            # Only who manages access renews an invitation that carries groups or an administrative role.
            "renewable": manages or (item.pk not in groups and not _privileged(item.role)),
            "again_url": access_url(organization_id, "invitations", "create") + f"?replace={item.pk}",
        }
        for item in invitations
    ]
    return render(
        request,
        "skeleton/web/people/invitations.html",
        {
            "title": gettext("Convites"),
            "organization_id": organization_id,
            "rows": rows,
            "meter": member_limit_meter(organization_id),
        },
    )


def _privileged(role: Any) -> bool:
    from skeleton.access.capabilities import privileged_role

    return privileged_role(role)


def _invitation_choices(user: Any) -> tuple[list[Any], list[Any] | None]:
    """The roles and groups this person may put in an invitation (no groups for a people manager)."""
    from skeleton.records.references import target_queryset
    from skeleton.tenancy.invitations import privileged_groups
    from skeleton.tenancy.models import Invitation

    roles = list(target_queryset(Invitation._meta.get_field("role"), user=user, source_model=Invitation))
    if ACCESS_MANAGE not in capabilities_for(user):
        return roles, None
    groups = all_groups()
    privileged = privileged_groups([group.pk for group in groups])
    return roles, [group for group in groups if group.pk not in privileged]


def _returning(request: Any) -> Any:
    """The former member of ``?member=`` or of the page sent; 404 for anyone else."""
    from skeleton.tenancy.models import Membership

    value = request.POST.get("member") if request.method == "POST" else request.GET.get("member")
    if not value:
        return None
    capabilities = capabilities_for(request.user)
    sysid = _identifier(value)
    member = (
        Membership.objects.with_deleted().select_related("user__profile").filter(pk=sysid).first()
        if sysid and {INVITATIONS_MANAGE, MEMBERS_MANAGE} <= capabilities
        else None
    )
    if member is None or (member.is_active and member.deleted_at is None) or not member.user.is_active:
        raise Http404
    return member


def _replaced(request: Any) -> Any:
    from skeleton.tenancy.models import Invitation

    value = request.POST.get("replace") if request.method == "POST" else request.GET.get("replace")
    if not value:
        return None
    sysid = _identifier(value)
    invitation = Invitation.objects.filter(pk=sysid, accepted_at__isnull=True).first() if sysid else None
    if invitation is None:
        raise Http404
    return invitation


def invite(request: Any, organization_id: Any) -> Any:
    """Invite someone, bring a former member back or invite again with another role."""
    former, replaces = _returning(request), _replaced(request)
    meter = member_limit_meter(organization_id)
    if meter and meter["full"] and replaces is None and request.method == "GET":
        return _no_seats(request, organization_id, meter)
    roles, groups = _invitation_choices(request.user)

    def build(data: Any = None, **settled: Any) -> InvitationForm:
        settled = {"former": former, "replaces": replaces, **settled}
        return InvitationForm(data, roles=roles, groups=groups, **settled)

    form = build(request.POST if request.method == "POST" else None)
    status = 200
    if request.method == "POST":
        status = 400
        if set(request.POST) - {*form.fields, "csrfmiddlewaretoken"}:
            form.add_error(None, gettext("Campo não permitido."))
        elif form.is_valid():
            found = _known_person(request, form) if former is None and replaces is None else None
            if found is not None and form.is_valid():
                former, status = found, 200
                form = build(
                    {"role": form.cleaned_data["role"], "groups": form.cleaned_data.get("groups") or []}
                    | {"member": str(found.pk), "revision": found.revision},
                    former=found,
                )
            elif form.is_valid():
                try:
                    with transaction.atomic():
                        text, url = _send(request, organization_id, form, former, replaces)
                except FAILURES as exc:
                    status = form_error(form, exc)
                else:
                    messages.success(request, text)
                    return redirect(url)
    person = display_name(former.user) if former is not None else ""
    title = gettext("Convidar pessoa")
    submit, description, notice = gettext("Enviar convite"), "", ""
    if former is not None:
        title = gettext("Trazer %(person)s de volta") % {"person": person}
        submit = title
        description = gettext("%(person)s volta com a conta que já tinha.") % {"person": person}
        notice = _left_text(former, person)
    elif replaces is not None:
        title = gettext("Convidar com outro papel")
        description = gettext("%(email)s recebe um link novo; o anterior deixa de funcionar.") % {
            "email": replaces.email
        }
    else:
        description = gettext("A pessoa recebe um link por e-mail e entra com a conta que tiver ou cria uma.")
    return render(
        request,
        "skeleton/web/people/invite.html",
        {
            "title": title,
            "description": description,
            "notice": notice,
            "submit_label": submit,
            "former": former,
            "former_name": person,
            "form": form,
            "meter": meter,
            "organization_id": organization_id,
            "without_groups": groups is None,
            "cancel_url": access_url(organization_id, "invitations" if replaces is not None else "memberships"),
            "breadcrumbs": trail(organization_id, "memberships", gettext("Membros"), title),
        },
        status=status,
    )


def _left_text(former: Any, person: str) -> str:
    from django.utils.formats import date_format

    left = former.deleted_at or former.updated_at
    return gettext("%(person)s já fez parte da organização, até %(day)s. Escolha o papel e os grupos de novo.") % {
        "person": person,
        "day": date_format(timezone.localtime(left), "d/m/Y"),
    }


def _known_person(request: Any, form: InvitationForm) -> Any:
    """A former member with this address, to bring back; who is here already is an error on the field."""
    from skeleton.tenancy.invitations import former_member

    try:
        member = former_member(form.cleaned_data["email"], user=request.user)
    except ValidationError as exc:
        form.add_error("email", exc)
        return None
    if member is None:
        return None
    if member.is_active and member.deleted_at is None:
        form.add_error("email", gettext("Esta pessoa já faz parte da organização."))
        return None
    return member


def _send(request: Any, organization_id: Any, form: InvitationForm, former: Any, replaces: Any) -> tuple[str, str]:
    from skeleton.tenancy.invitations import issue_invitation, replace_invitation

    role, groups = form.role(), form.groups()
    invitations = access_url(organization_id, "invitations")
    if former is not None:
        member = assignments.bring_back_member(
            former, user=request.user, role=role, groups=groups, expected_revision=form.cleaned_data["revision"]
        )
        text = gettext("%(person)s está de volta à organização.") % {"person": display_name(member.user)}
        return text, access_url(organization_id, "memberships", "edit", member.pk)
    if replaces is not None:
        invitation = replace_invitation(
            replaces,
            user=request.user,
            revision=form.cleaned_data["revision"],
            role=role,
            groups=groups,
            request=request,
        )
    else:
        invitation = issue_invitation(
            user=request.user,
            email=form.cleaned_data["email"],
            name=form.cleaned_data["name"],
            role=role,
            groups=groups,
            request=request,
        )
    return gettext("Convite enviado para %(email)s.") % {"email": invitation.email}, invitations


def _no_seats(request: Any, organization_id: Any, meter: Any) -> Any:
    """No seat left: the two ways out, and only the links this person can open."""
    from django.conf import settings

    capabilities = capabilities_for(request.user)
    plan = bool(getattr(settings, "SKELETON_BILLING_ENABLED", False)) and BILLING_VIEW in capabilities
    limit, reserved = meter["limit"], meter.get("reserved") or 0
    detail = []
    if reserved:
        detail.append(
            ngettext(
                "%(count)s convite pendente reserva uma vaga.", "%(count)s convites pendentes reservam vagas.", reserved
            )
            % {"count": reserved}
        )
    detail.append(
        gettext("Aumente o plano ou remova alguém que já saiu.")
        if plan
        else gettext("Peça mais vagas a quem cuida do plano ou remova alguém que já saiu.")
    )
    members = {
        "label": gettext("Ver membros"),
        "url": access_url(organization_id, "memberships"),
        "icon": concept_icon("people"),
    }
    more = {
        "label": gettext("Aumentar vagas"),
        "url": reverse("billing-overview", kwargs={"organization_id": organization_id}) if plan else "",
    }
    return render(
        request,
        "skeleton/web/people/no_seats.html",
        {
            "title": gettext("Convidar pessoa"),
            "organization_id": organization_id,
            "full_title": ngettext(
                "A única vaga da organização está em uso",
                "As %(limit)s vagas da organização estão em uso",
                limit,
            )
            % {"limit": limit},
            "detail": " ".join(detail),
            "more": more if plan else None,
            "members": members if MEMBERS_VIEW in capabilities else None,
            "breadcrumbs": trail(organization_id, "memberships", gettext("Membros"), gettext("Convidar pessoa")),
        },
    )
