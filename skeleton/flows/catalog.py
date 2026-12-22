"""Catálogo de definições. A plataforma nunca abre o contexto de uma organização."""

from collections import defaultdict

from django.db.models import Count
from django.http import Http404

from skeleton.system.app_registry import get_app

from . import registry, wording
from .diagram import layout
from .errors import FlowUnavailable
from .labels import LABELS
from .models import FlowDefinition, FlowDraft, FlowInstance, FlowStepAssignment
from .policies import is_flow_admin, require_flow_app
from .spec import FlowSpec


def safe_diagram(spec):
    """O catálogo e a edição também mostram fluxos com referências incompletas."""
    try:
        diagram = layout(spec, active=set(), done=set())
        for node in diagram["nodes"]:  # A step without a name reads as its kind, never as its key.
            node["label"] = wording.step_name(spec.step(node["key"]))[:40]
        return diagram
    except (KeyError, TypeError, StopIteration, ValueError, AttributeError):
        return None


def condition(expr):
    if not expr:
        return ""
    op = expr.op
    if op in ("all", "any"):
        return "(" + (" e " if op == "all" else " ou ").join(condition(i) for i in expr.items) + ")"
    if op == "not" and expr.items:
        return "não (" + condition(expr.items[0]) + ")"
    if op == "call":
        return named("conditions", expr.name)
    labels = {"eq": "=", "ne": "≠", "lt": "<", "gt": ">", "ge": "≥", "le": "≤", "in": "em", "truthy": "é verdadeiro"}
    return f"{expr.field} {labels.get(op, op)} {expr.value if op != 'truthy' else ''}".strip()


def named(kind, name):
    return f"{name} · {dict(registry.registered_names()[kind]).get(name, 'não registrado')}"


class Directory:
    """Carrega vínculos uma vez, inclusive papéis herdados de grupos."""

    def __init__(self):
        from skeleton.access.models import AccessGroup, GroupMember, GroupRole, MemberRole, Role

        from .responsibilities import humans

        self.groups = {str(g.pk): g for g in AccessGroup.objects.all()}
        self.targets = {("group", g.code): g for g in self.groups.values()}
        for r in Role.objects.all():
            self.targets["role", r.code] = r
            if r.profile_id:
                self.targets["profile", r.profile_id] = r
        self.members = defaultdict(set)
        self.users = set(str(u) for u in humans().values_list("user_id", flat=True))
        for model, field in ((GroupMember, "group_id"), (MemberRole, "role_id")):
            for target, user in model.objects.filter(membership__in=humans()).values_list(field, "membership__user_id"):
                self.members[str(target)].add(str(user))
        for role, group in GroupRole.objects.filter(group__deleted_at__isnull=True).values_list("role_id", "group_id"):
            self.members[str(role)].update(self.members[str(group)])
        self.settings = {(r.flow_key, r.step_key): r for r in FlowStepAssignment.objects.all() if r.people or r.groups}

    def configured(self, row):
        users = self.users.intersection(row.people)
        labels = []
        if users:
            labels.append(f"{len(users)} pessoa(s) indicadas diretamente")
        for group in row.groups:
            if group in self.groups:
                labels.append(self.groups[group].name)
                users.update(self.members[group])
        mode = "Fila" if row.mode == "queue" else "Uma vaga por pessoa"
        return " · ".join([mode, *labels, f"{len(users)} pessoa(s) no total"]), not users


def describe(spec, *, directory=None, data=False):
    result = spec.to_json()
    result.update(data_flow=data, warning=False)
    kinds = {
        "starter": "Quem iniciou",
        "subject_owner": "Dono do registro",
        "role": "Papel",
        "profile": "Perfil",
        "group": "Grupo",
        "rule": "Regra",
        "field": "Campo",
    }
    for item, step in zip(result["steps"], spec.steps, strict=True):
        item["kind_label"] = str(LABELS.get(step.kind, step.kind))
        item["policy_label"] = str(LABELS.get(step.policy, step.policy))
        item["configurable"] = step.kind in ("task", "approval") and (data or step.assignees_configurable)
        labels = []
        missing = False
        for a in step.assignees:
            label = kinds.get(a.kind, a.kind) + " " + (named("assignments", a.value) if a.kind == "rule" else a.value)
            if directory and a.kind in ("group", "role", "profile"):
                target = directory.targets.get((a.kind, a.value))
                count = len(directory.members[str(target.pk)]) if target else 0
                label += f" · {target.name}: {count} pessoa(s)" if target else ": não existe nesta organização"
                missing |= not count
            labels.append(label)
        item["standard"] = ", ".join(labels)
        configured = directory.settings.get((spec.key, step.key)) if directory and item["configurable"] else None
        if configured:
            item["responsible"], missing = directory.configured(configured)
        else:
            item["responsible"] = item["standard"]
        item["warning"] = missing
        result["warning"] |= missing
        if step.handler:
            item["handler_label"] = named("handlers", step.handler)
    for item, edge in zip(result["transitions"], spec.transitions, strict=True):
        item["when"] = "Saída padrão" if edge.default else condition(edge.condition)
    return result


def configured_words(directory, row, names):
    """Who the organization chose for a step: the groups with their size and up to two names."""
    groups = [directory.groups[item] for item in row.groups if item in directory.groups]
    people = [item for item in row.people if item in directory.users]
    texts = [f"{group.name} ({wording.people_words(len(directory.members[str(group.pk)]))})" for group in groups]
    known = [names[item] for item in people if names.get(item)]
    if people and len(people) <= 2 and len(known) == len(people):
        texts += known
    elif people:
        texts.append(wording.people_words(len(people)))
    return ", ".join(texts)


def default_reach(step, directory):
    """Who the definition of a step reaches by group, role or profile: ``{user_id: its name}``."""
    found = {}
    for item in step.assignees:
        target = directory.targets.get((item.kind, item.value)) if item.kind in ("group", "role", "profile") else None
        for user in sorted(directory.members[str(target.pk)]) if target else ():
            found.setdefault(user, target.name)
    return found


def reading(spec, row, directory, *, names=None, calendar=None):
    """The steps of a described flow as the screens show them: who, by when and what happens next."""
    steps = []
    flow_paths = wording.paths(spec)
    for step, described in zip(spec.steps, row["steps"], strict=True):
        chosen = directory.settings.get((spec.key, step.key)) if directory and described["configurable"] else None
        steps.append(
            {
                "key": step.key,
                "kind": step.kind,
                "name": wording.step_name(step),
                "detail": wording.decision_words(step),
                "who": configured_words(directory, chosen, names or {})
                if chosen
                else wording.who_words(step, spec, directory),
                "missing": described["warning"],
                "configurable": described["configurable"],
                "deadline": wording.deadline_words(step.sla, calendar),
                "paths": flow_paths[step.key],
            }
        )
    return steps


def organization_catalog(actor, key=None, version=None):
    return [row for _spec, row in organization_flows(actor, key, version)[0]]


def organization_flows(actor, key=None, version=None):
    """``([(spec, row), ...], directory)``: the catalog with what the screens read of each flow."""
    if not is_flow_admin(actor):
        raise Http404
    from django.db.models import OuterRef, Subquery

    specs = {s.key: s for s in registry.all_flows() if not key or key == s.key}
    published = FlowDraft.objects.filter(published_version__isnull=False)
    definitions = FlowDefinition.objects.all()
    if key:
        published = published.filter(key=key)
        definitions = definitions.filter(key=key)
    drafts = dict(published.exclude(key__in=specs).values_list("key", "pk"))
    versions = defaultdict(set)
    for name, number in definitions.values_list("key", "version"):
        versions[name].add(number)
    # O JSON pode chegar a 200 kB por versão. Leia apenas a definição corrente de cada
    # fluxo em dados e, no detalhe, a versão histórica solicitada.
    latest = published.filter(key=OuterRef("key")).values("published_version")
    for row in definitions.filter(key__in=drafts, version=Subquery(latest[:1])).only("key", "specification"):
        specs[row.key] = FlowSpec.from_json(row.specification)
    counts = dict(
        FlowInstance.objects.filter(finished_at__isnull=True)
        .values("flow_key")
        .annotate(total=Count("pk"))
        .values_list("flow_key", "total")
    )
    directory = Directory()
    rows = []
    for name, current in sorted(specs.items()):
        spec = current
        if version and str(current.version) != str(version):
            try:
                number = int(version)
                if number not in versions[name]:
                    raise Http404
                spec = FlowSpec.from_json(definitions.get(key=name, version=number).specification)
            except (ValueError, FlowDefinition.DoesNotExist):
                raise Http404 from None
        try:
            require_flow_app(current.owner_app)
            require_flow_app(spec.owner_app)
        except FlowUnavailable:
            continue
        row = describe(spec, directory=directory, data=name in drafts)
        row.update(
            app=get_app(spec.owner_app).label,
            versions=sorted({*versions[name], current.version}),
            open_count=counts.get(name, 0),
            code_version=None if name in drafts else current.version,
            draft_id=str(drafts[name]) if name in drafts else None,
        )
        if key:
            row["diagram"] = safe_diagram(spec)
        rows.append((spec, row))
    if key and not rows:
        raise Http404
    return rows, directory


def platform_catalog(key=None):
    from skeleton.system.availability import availability_modes

    specs = registry.all_flows()
    modes = availability_modes(s.owner_app for s in specs)
    rows = []
    for spec in specs:
        if key and key != spec.key:
            continue
        row = describe(spec)
        try:
            app = get_app(spec.owner_app).label
        except KeyError:
            app = spec.owner_app
        row.update(
            app=app,
            availability=modes[spec.owner_app] or "Padrão",
            migrations=registry.declared_migrations(spec.key),
            problems=registry.spec_problems(spec),
        )
        if key:
            row["diagram"] = safe_diagram(spec)
            row["reading"] = reading(spec, row, None)
        rows.append(row)
    if key and not rows:
        raise Http404
    return sorted(rows, key=lambda r: (r["app"], r["key"]))
