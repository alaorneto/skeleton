"""Groups, roles and accesses to one record (#1485), for who manages access.

The routes are the ones of the access area (``/access/<resource>/``, in ``skeleton.web.views``),
already gated by ``access.manage``. Each group and each role is one page that saves its set of
links in one operation (``skeleton.access.assignments``), with the version the page showed.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.apps import apps
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods, require_POST

from skeleton.access import assignments, overview
from skeleton.access.capabilities import ACCESS_MANAGE
from skeleton.common.exceptions import ConcurrentUpdate
from skeleton.web.people_forms import GroupForm, GroupPeopleForm, RoleForm, display_name, ordered_roles
from skeleton.web.people_views import FAILURES, access_url, trail
from skeleton.web.undo import undo_message
from skeleton.web.views import form_error, pagination, tenant_page

GRID_ACTIONS = ("read", "create", "update", "delete")
MORE_ACTIONS = ("restore", "manage_access", "audit")
HOLDERS_SHOWN = 50


def _origin(record: Any) -> str:
    """Where a role or a group comes from: the system, an app or the organization itself."""
    from skeleton.access.profiles import managed_label

    if record.managed_by_app:
        return gettext("Aplicativo %(app)s") % {"app": managed_label(record.managed_by_app)}
    if getattr(record, "is_builtin", False):
        return gettext("Do sistema")
    return gettext("Da organização")


def _managed_notice(record: Any) -> str:
    from skeleton.access.profiles import managed_label

    if not record.managed_by_app:
        return ""
    return gettext("Oferecido pelo aplicativo %(app)s, que define o nome e o que ele permite.") % {
        "app": managed_label(record.managed_by_app)
    }


def _people(count: int) -> str:
    return gettext("1 pessoa") if count == 1 else gettext("%(count)s pessoas") % {"count": count}


def _groups(count: int) -> str:
    return gettext("1 grupo") if count == 1 else gettext("%(count)s grupos") % {"count": count}


# --- Groups ------------------------------------------------------------------------------------


def _group_queryset() -> Any:
    from skeleton.access.models import AccessGroup

    return AccessGroup.objects.annotate(
        people=Count(
            "group_members",
            filter=Q(group_members__deleted_at__isnull=True, group_members__membership__is_active=True),
            distinct=True,
        )
    ).order_by("name", "pk")


def group_list(request: Any, organization_id: Any) -> Any:
    from skeleton.access.models import GroupRole

    rows = pagination(request, _group_queryset())
    groups = list(rows.object_list)
    roles: dict[UUID, list[str]] = {}
    for link in (
        GroupRole.objects.filter(group__in=groups, role__deleted_at__isnull=True)
        .select_related("role")
        .order_by("role__name", "pk")
    ):
        roles.setdefault(link.group_id, []).append(link.role.name)
    rows.object_list = [
        {"record": group, "roles": ", ".join(roles.get(group.pk, ())), "origin": _origin(group)} for group in groups
    ]
    return render(
        request,
        "skeleton/web/people/groups.html",
        {"title": gettext("Grupos"), "organization_id": organization_id, "rows": rows},
    )


def _open_group(sysid: Any) -> Any:
    from skeleton.access.models import AccessGroup

    group = AccessGroup.objects.filter(pk=sysid).first()
    if group is None:
        raise Http404
    return group


def group_page(request: Any, organization_id: Any, sysid: Any = None) -> Any:
    """A group's people, its name and roles, and what it permits; without ``sysid``, a new one."""
    group = _open_group(sysid) if sysid else None
    links = _group_links(group) if group is not None else []
    roles = _group_roles(group) if group is not None else []
    initial: dict[str, Any] = {}
    if group is not None:
        initial = {
            "name": group.name,
            "description": group.description,
            "roles": [str(role.pk) for role in roles],
            "version": assignments.group_version(group),
        }
    editable = group is None or not group.managed_by_app
    form = GroupForm(
        request.POST if request.method == "POST" else None,
        organization_id=organization_id,
        group=group,
        initial=initial,
    )
    status = 200
    if request.method == "POST":
        status = 400
        if set(request.POST) - {*form.fields, "csrfmiddlewaretoken"}:
            form.add_error(None, gettext("Campo não permitido."))
        elif form.is_valid():
            try:
                saved = _save_group(request, form, group)
            except FAILURES as exc:
                status = form_error(form, exc)
            else:
                text = gettext("Grupo %(name)s salvo.") if group else gettext("Grupo %(name)s criado.")
                messages.success(request, text % {"name": saved.name})
                return redirect(access_url(organization_id, "groups", "edit", saved.pk))
    list_url = access_url(organization_id, "groups")
    if group is None:
        return render(
            request,
            "skeleton/web/form.html",
            {
                "title": gettext("Novo grupo"),
                "description": gettext("Junte as pessoas que precisam do mesmo acesso."),
                "form": form,
                "submit_label": gettext("Criar grupo"),
                "organization_id": organization_id,
                "cancel_url": list_url,
                "breadcrumbs": trail(organization_id, "groups", gettext("Grupos"), gettext("Novo grupo")),
            },
            status=status,
        )
    return render(
        request,
        "skeleton/web/people/group.html",
        {
            "title": group.name,
            "group": group,
            "editable": editable,
            "managed_notice": _managed_notice(group),
            "form": form,
            "links": links,
            "access": overview.group_access(roles),
            "roles_text": ", ".join(role.name for role in roles),
            "organization_id": organization_id,
            "list_url": list_url,
            "add_url": reverse("web:group-people", kwargs={"organization_id": organization_id, "sysid": group.pk}),
            "delete_url": access_url(organization_id, "groups", "delete", group.pk),
            "breadcrumbs": trail(organization_id, "groups", gettext("Grupos"), group.name),
        },
        status=status,
    )


def _save_group(request: Any, form: GroupForm, group: Any) -> Any:
    members: list[Any] = []
    if group is None:
        wanted = form.cleaned_data["people"]
        members = list(overview.active_members().filter(pk__in=wanted))
        if len(members) != len(set(wanted)):
            raise ValidationError({"people": gettext("Uma das pessoas saiu da organização. Escolha de novo.")})
    return assignments.save_group(
        group,
        user=request.user,
        name=form.cleaned_data["name"],
        description=form.cleaned_data["description"],
        roles=form.roles(),
        members=members,
        expected_version=form.cleaned_data.get("version", ""),
    )


def _group_roles(group: Any) -> list[Any]:
    from skeleton.access.models import GroupRole

    links = GroupRole.objects.filter(group=group, role__deleted_at__isnull=True).select_related("role")
    return ordered_roles(link.role for link in links)


def _group_links(group: Any) -> list[dict[str, Any]]:
    """The people of a group, with the roles each one has directly."""
    from skeleton.access.models import GroupMember

    links = list(
        GroupMember.objects.filter(group=group, membership__is_active=True)
        .select_related("membership__user__profile")
        .order_by("membership__user__email")
    )
    held = overview.holdings([link.membership for link in links])
    return [
        {
            "link": link,
            "name": display_name(link.membership.user),
            "email": link.membership.user.email,
            "roles": ", ".join(role.name for role in held[link.membership_id].roles),
        }
        for link in links
    ]


@tenant_page(capability=ACCESS_MANAGE)
@require_http_methods(["GET", "POST"])
@transaction.atomic
def group_people(request: Any, organization_id: Any, sysid: Any, resource: str = "groups") -> Any:
    """Put people in a group; who could not enter is named, and the others stay."""
    group = _open_group(sysid)
    page = access_url(organization_id, "groups", "edit", group.pk)
    form = GroupPeopleForm(request.POST if request.method == "POST" else None, organization_id=organization_id)
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            members = list(overview.active_members().filter(pk__in=form.cleaned_data["people"]))
            already = set(_member_ids(group))
            try:
                result = assignments.add_group_members(
                    group, user=request.user, memberships=[member for member in members if member.pk not in already]
                )
            except FAILURES as exc:
                status = form_error(form, exc)
            else:
                report_people(
                    request,
                    result,
                    [member for member in members if member.pk in already],
                    one=gettext("%(people)s entrou no grupo %(target)s."),
                    many=gettext("%(people)s entraram no grupo %(target)s."),
                    present=gettext("Já no grupo: %(people)s."),
                    target=group.name,
                )
                return redirect(page)
    return render(
        request,
        "skeleton/web/form.html",
        {
            "title": gettext("Adicionar pessoas ao grupo %(name)s") % {"name": group.name},
            "description": gettext("Quem entra recebe na hora os papéis do grupo."),
            "form": form,
            "submit_label": gettext("Adicionar ao grupo"),
            "organization_id": organization_id,
            "cancel_url": page,
            "breadcrumbs": trail(
                organization_id,
                "groups",
                gettext("Grupos"),
                gettext("Adicionar pessoas"),
                {"label": group.name, "url": page},
            ),
        },
        status=status,
    )


def _member_ids(group: Any) -> Any:
    from skeleton.access.models import GroupMember

    return GroupMember.objects.filter(group=group).values_list("membership_id", flat=True)


def report_people(
    request: Any, result: Any, already: list[Any], *, one: str, many: str, present: str, target: str
) -> None:
    """Say who entered, who already was there and who did not, each with the reason; nobody is left out."""
    if result.done:
        names = overview.join_words(display_name(member.user) for member in result.done)
        messages.success(request, (one if len(result.done) == 1 else many) % {"people": names, "target": target})
    if already:
        names = overview.join_words(display_name(member.user) for member in already)
        messages.info(request, present % {"people": names, "target": target})
    for member, reason in result.refused:
        messages.warning(
            request,
            gettext("%(person)s não entrou: %(reason)s") % {"person": display_name(member.user), "reason": reason},
        )


@tenant_page(capability=ACCESS_MANAGE)
@require_POST
@transaction.atomic
def group_person(request: Any, organization_id: Any, sysid: Any, membership_id: Any, resource: str = "groups") -> Any:
    """Take one person out of the group (with the revision the page showed) or put them back (undo)."""
    from skeleton.access.models import GroupMember
    from skeleton.access.services import add_group_member, revoke_link

    group = _open_group(sysid)
    page = access_url(organization_id, "groups", "edit", group.pk)
    member = overview.active_members().filter(pk=membership_id).first()
    if member is None:
        raise Http404
    texts = {"person": display_name(member.user), "group": group.name}
    link = GroupMember.objects.filter(group=group, membership=member).first()
    try:
        with transaction.atomic():
            if request.POST.get("action") == "add":
                if link is None:
                    add_group_member(user=request.user, data={"group": group, "membership": member})
                messages.success(request, gettext("%(person)s continua no grupo %(group)s.") % texts)
                return redirect(page)
            if link is None or str(link.revision) != request.POST.get("revision"):
                raise ConcurrentUpdate("The group member changed.")
            revoke_link(link, user=request.user)
    except ConcurrentUpdate:
        messages.error(request, gettext("O grupo mudou enquanto você olhava. Confira e tente de novo."))
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        undo_message(
            request, gettext("%(person)s saiu do grupo %(group)s.") % texts, request.path, fields={"action": "add"}
        )
    from skeleton.access.capabilities import capabilities_for

    if ACCESS_MANAGE not in capabilities_for(request.user):
        return redirect("web:dashboard", organization_id=organization_id)
    return redirect(page)


# --- Roles -------------------------------------------------------------------------------------


def role_list(request: Any, organization_id: Any) -> Any:
    """Every role with a line of what it allows, how many people and groups have it."""
    from skeleton.access.models import Role

    live_member = Q(member_roles__deleted_at__isnull=True, member_roles__membership__is_active=True)
    live_group = Q(group_roles__deleted_at__isnull=True, group_roles__group__deleted_at__isnull=True)
    rows = pagination(
        request,
        Role.objects.annotate(
            people=Count("member_roles", filter=live_member, distinct=True),
            groups=Count("group_roles", filter=live_group, distinct=True),
        ).order_by("-is_builtin", "name", "pk"),
    )
    roles = list(rows.object_list)
    lines = overview.role_lines(roles)
    rows.object_list = [{"record": role, "line": lines[role.pk], "origin": _origin(role)} for role in roles]
    return render(
        request,
        "skeleton/web/people/roles.html",
        {"title": gettext("Papéis"), "organization_id": organization_id, "rows": rows},
    )


def _posted_grid(data: Any) -> dict[UUID, set[str]]:
    """The checked boxes, ``<table sysid>:<action>``; anything else refuses the page."""
    grid: dict[UUID, set[str]] = {}
    for value in data.getlist("permissions"):
        table, _, action = value.partition(":")
        try:
            table_id = UUID(table)
        except ValueError:
            raise ValidationError(gettext("Permissão não reconhecida.")) from None
        if action not in overview.ACTION_LABELS:
            raise ValidationError(gettext("Permissão não reconhecida."))
        grid.setdefault(table_id, set()).add(action)
    return grid


def _held_grid(role: Any) -> dict[UUID, set[str]]:
    from skeleton.access.models import TablePermission

    grid: dict[UUID, set[str]] = {}
    for table_id, action in TablePermission.objects.filter(role=role).values_list("table_id", "action"):
        grid.setdefault(table_id, set()).add(action)
    return grid


def _grid_rows(tables: list[Any], grid: dict[UUID, set[str]]) -> list[dict[str, Any]]:
    names = overview.exposed_tables()
    rows = []
    for table in tables:
        held = grid.get(table.pk, set())
        _, app, label = names[table.model_label]

        def boxes(actions: Any, table: Any = table, held: Any = held) -> list[dict[str, Any]]:
            return [
                {
                    "action": action,
                    "label": overview.ACTION_LABELS[action],
                    "value": f"{table.pk}:{action}",
                    "checked": action in held,
                }
                for action in actions
            ]

        more = boxes(MORE_ACTIONS)
        rows.append(
            {
                "table": label,
                "app": app,
                "boxes": boxes(GRID_ACTIONS),
                "more": more,
                "more_count": sum(box["checked"] for box in more),
            }
        )
    return rows


def role_page(request: Any, organization_id: Any, sysid: Any = None) -> Any:
    """A role's name and its grid of permissions, saved together; and who has it."""
    from skeleton.access.models import GroupRole, Role

    role = Role.objects.filter(pk=sysid).first() if sysid else None
    if sysid and role is None:
        raise Http404
    tables = assignments.role_tables(role)
    version = assignments.role_version(role, tables)
    initial = {"version": version}
    if role is not None:
        initial.update(name=role.name, description=role.description)
    form = RoleForm(request.POST if request.method == "POST" else None, initial=initial)
    grid = _held_grid(role) if role is not None else {}
    everything = role is not None and role.is_builtin and role.code == "organization_admin"
    editable = role is None or not role.managed_by_app
    status = 200
    if request.method == "POST":
        status = 400
        try:
            grid = _posted_grid(request.POST)
        except ValidationError as exc:
            form.add_error(None, exc)
        if set(request.POST) - {*form.fields, "permissions", "csrfmiddlewaretoken"}:
            form.add_error(None, gettext("Campo não permitido."))
        if form.is_valid():
            try:
                with transaction.atomic():
                    saved = assignments.save_role(
                        role,
                        user=request.user,
                        name=form.cleaned_data["name"],
                        description=form.cleaned_data["description"],
                        permissions=grid,
                        expected_version=form.cleaned_data["version"],
                    )
            except FAILURES as exc:
                status = form_error(form, exc)
            else:
                text = gettext("Papel %(name)s salvo.") if role else gettext("Papel %(name)s criado.")
                messages.success(request, text % {"name": saved.name})
                return redirect(access_url(organization_id, "roles", "edit", saved.pk))
    holders = overview.role_holders(role) if role is not None else []
    groups = GroupRole.objects.filter(role=role, group__deleted_at__isnull=True).count() if role is not None else 0
    title = role.name if role is not None else gettext("Novo papel")
    if role is None:
        description = gettext("Diga o que o papel permite em cada tabela. Depois, dê o papel a pessoas ou grupos.")
    elif holders or groups:
        description = gettext("Vale para %(reach)s. A mudança vale na hora.") % {
            "reach": overview.join_words(
                text for text in (_people(len(holders)) if holders else "", _groups(groups) if groups else "") if text
            )
        }
    else:
        description = gettext("Ninguém tem este papel ainda.")
    return render(
        request,
        "skeleton/web/people/role.html",
        {
            "title": title,
            "description": description,
            "role": role,
            "editable": editable,
            "everything": everything,
            "line": overview.role_lines([role])[role.pk] if role is not None else "",
            "managed_notice": _managed_notice(role) if role is not None else "",
            "form": form,
            "grid": [] if everything else _grid_rows(tables, grid),
            "columns": [overview.ACTION_LABELS[action] for action in GRID_ACTIONS],
            "holders": [
                {
                    "title": display_name(member.user),
                    "detail": how,
                    "url": access_url(organization_id, "memberships", "edit", member.pk),
                }
                for member, how in holders[:HOLDERS_SHOWN]
            ],
            "holders_total": len(holders),
            "holders_url": access_url(organization_id, "memberships") + (f"?role={role.pk}" if role else ""),
            "organization_id": organization_id,
            "cancel_url": access_url(organization_id, "roles"),
            "delete_url": access_url(organization_id, "roles", "delete", role.pk)
            if role is not None and editable and not role.is_builtin
            else "",
            "breadcrumbs": trail(organization_id, "roles", gettext("Papéis"), title),
        },
        status=status,
    )


# --- Accesses to one record --------------------------------------------------------------------


def grant_rows(grants: Any, *, user: Any) -> list[dict[str, Any]]:
    """One line per record and who received it, with every action they have on it together."""
    from skeleton.access.record_targets import grant_record_labels

    grouped: dict[tuple[Any, ...], list[Any]] = {}
    for grant in grants:
        key = (grant.table_id, grant.record_sysid, grant.membership_id, grant.group_id, grant.role_id)
        grouped.setdefault(key, []).append(grant)
    labels = grant_record_labels(((items[0].table, items[0].record_sysid) for items in grouped.values()), user=user)
    names = overview.exposed_tables()
    rows = []
    for items in grouped.values():
        first = items[0]
        table = names.get(first.table.model_label or "")
        rows.append(
            {
                # A record the actor does not read has no name here: only its table and date say which.
                "record": labels.get((first.table_id, first.record_sysid)) or gettext("Registro que você não vê"),
                "table": table[2] if table else first.table.label,
                "who": _grantee(first),
                "actions": overview.actions_text(item.action for item in items),
                "since": min(item.created_at for item in items),
                "grant": first,
            }
        )
    return rows


def _grantee(grant: Any) -> str:
    if grant.membership_id:
        return display_name(grant.membership.user)
    if grant.group_id:
        return gettext("Grupo %(group)s") % {"group": grant.group.name}
    return gettext("Papel %(role)s") % {"role": grant.role.name}


def _siblings(grant: Any) -> list[Any]:
    """Every live access of the same person, group or role to the same record."""
    from skeleton.access.models import RecordGrant

    return list(
        RecordGrant.objects.filter(
            table_id=grant.table_id,
            record_sysid=grant.record_sysid,
            membership_id=grant.membership_id,
            group_id=grant.group_id,
            role_id=grant.role_id,
        )
        .select_related("table", "membership__user__profile", "group", "role")
        .order_by("pk")
    )


def grant_list(request: Any, organization_id: Any) -> Any:
    from skeleton.access.models import RecordGrant

    grants = RecordGrant.objects.select_related("table", "membership__user__profile", "group", "role").order_by(
        "table_id", "record_sysid", "membership_id", "group_id", "role_id", "created_at", "pk"
    )
    rows = pagination(request, grants)
    rows.object_list = grant_rows(rows.object_list, user=request.user)
    return render(
        request,
        "skeleton/web/people/grants.html",
        {"title": gettext("Acessos a um registro"), "organization_id": organization_id, "rows": rows},
    )


def grant_revoke(request: Any, organization_id: Any, sysid: Any) -> Any:
    """Take back what one person, group or role may do in one record, every action together."""
    from skeleton.access.models import RecordGrant
    from skeleton.web.people_forms import RevisionsForm

    grant = RecordGrant.objects.filter(pk=sysid).first()
    if grant is None:
        raise Http404
    items = _siblings(grant)
    row = grant_rows(items, user=request.user)[0]
    back = request.GET.get("from") == "person" and grant.membership_id
    done = (
        access_url(organization_id, "memberships", "edit", grant.membership_id)
        if back
        else access_url(organization_id, "record-grants")
    )
    texts = {"who": row["who"], "record": row["record"]}
    revisions = " ".join(f"{item.pk}:{item.revision}" for item in items)
    form = RevisionsForm(request.POST if request.method == "POST" else None, initial={"revisions": revisions})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                shown = _posted_revisions(form.cleaned_data["revisions"])
                if set(shown) != {item.pk for item in items}:
                    raise ConcurrentUpdate("The record grants changed.")
                with transaction.atomic():
                    assignments.revoke_record_grants(items, user=request.user, revisions=shown)
            except FAILURES as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, gettext("%(who)s não tem mais este acesso a %(record)s.") % texts)
                return redirect(done)
    return render(
        request,
        "skeleton/web/people/confirm.html",
        {
            "title": gettext("Retirar o acesso de %(who)s") % texts,
            "subtitle": f"{row['record']} · {row['table']}",
            "consequences": [
                gettext("Deixa de poder na hora, neste registro: %(actions)s.") % {"actions": row["actions"]},
                gettext("O acesso que vem de papéis e grupos continua."),
            ],
            "form": form,
            "submit_label": gettext("Retirar acesso"),
            "submit_icon": "lock",
            "organization_id": organization_id,
            "cancel_url": done,
            "breadcrumbs": trail(
                organization_id, "record-grants", gettext("Acessos a um registro"), gettext("Retirar acesso")
            ),
        },
        status=status,
    )


def _posted_revisions(value: str) -> dict[UUID, int]:
    found = {}
    for part in value.split():
        sysid, _, revision = part.partition(":")
        try:
            found[UUID(sysid)] = int(revision)
        except ValueError:
            raise ConcurrentUpdate("Unreadable revision.") from None
    return found


# --- Removing a role or a group ----------------------------------------------------------------


def set_remove(request: Any, organization_id: Any, resource: str, sysid: Any) -> Any:
    """Exclude a role or a group; while someone still has it, the page says so and has no button."""
    from skeleton.access.models import AccessGroup, Role
    from skeleton.access.resources import delete_resource
    from skeleton.web.people_forms import RevisionForm

    group = resource == "groups"
    model: Any = AccessGroup if group else Role
    queryset = model.objects.filter(pk=sysid)
    record = (queryset.select_for_update() if request.method == "POST" else queryset).first()
    if record is None:
        raise Http404
    form = RevisionForm(request.POST if request.method == "POST" else None, initial={"revision": record.revision})
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            try:
                if form.cleaned_data["revision"] != record.revision:
                    raise ConcurrentUpdate("The record changed.")
                with transaction.atomic():
                    delete_resource(resource, record, user=request.user)
            except FAILURES as exc:
                status = form_error(form, exc)
            else:
                text = gettext("Grupo %(name)s excluído.") if group else gettext("Papel %(name)s excluído.")
                messages.success(request, text % {"name": record.name})
                return redirect(access_url(organization_id, resource))
    page = access_url(organization_id, resource, "edit", record.pk)
    title = gettext("Excluir o grupo %(name)s") if group else gettext("Excluir o papel %(name)s")
    return render(
        request,
        "skeleton/web/people/confirm.html",
        {
            "title": title % {"name": record.name},
            "consequences": [
                gettext("O grupo sai da lista e dos convites ainda abertos.")
                if group
                else gettext("O papel sai da lista e não pode mais ser dado a ninguém."),
                gettext("O histórico de quem fez parte continua na Auditoria."),
            ],
            "blocked": _still_used(record, group),
            "form": form,
            "submit_label": gettext("Excluir grupo") if group else gettext("Excluir papel"),
            "organization_id": organization_id,
            "cancel_url": page,
            "breadcrumbs": trail(
                organization_id,
                resource,
                gettext("Grupos") if group else gettext("Papéis"),
                gettext("Excluir"),
                {"label": record.name, "url": page},
            ),
        },
        status=status,
    )


def _still_used(record: Any, group: bool) -> str:
    """Why the record cannot go yet: links to it still live (the database refuses them too)."""
    from skeleton.access.models import GroupMember, GroupRole, MemberRole, RecordGrant

    if group:
        people = GroupMember.objects.filter(group=record).count()
        if people:
            return gettext("O grupo ainda tem %(people)s. Tire todas as pessoas do grupo antes de excluí-lo.") % {
                "people": _people(people)
            }
        if GroupRole.objects.filter(group=record).exists():
            return gettext("O grupo ainda tem papéis. Tire os papéis do grupo antes de excluí-lo.")
        if RecordGrant.objects.filter(group=record).exists():
            return gettext("O grupo ainda tem acesso direto a registros. Retire esses acessos antes de excluí-lo.")
        shared = [
            table
            for label, (_, _, table) in overview.exposed_tables().items()
            if apps.get_model(label).objects.filter(owning_group=record).exists()
        ]
        if shared:
            return gettext(
                "O grupo ainda tem registros compartilhados com ele em %(tables)s. Mude quem vê esses registros "
                "antes de excluí-lo."
            ) % {"tables": overview.join_words(shared)}
        return ""
    if getattr(record, "is_builtin", False):
        return gettext("Este papel faz parte do sistema e não pode ser excluído.")
    people = MemberRole.objects.filter(role=record).count()
    groups = GroupRole.objects.filter(role=record).count()
    if people or groups:
        reach = overview.join_words(
            text for text in (_people(people) if people else "", _groups(groups) if groups else "") if text
        )
        return gettext("O papel ainda vale para %(reach)s. Tire o papel delas antes de excluí-lo.") % {"reach": reach}
    if RecordGrant.objects.filter(role=record).exists():
        return gettext("O papel ainda tem acesso direto a registros. Retire esses acessos antes de excluí-lo.")
    return ""
