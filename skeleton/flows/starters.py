"""Ways to start a flow without writing it from zero (#1487): a ready approval, or a copy.

Both only build a specification and hand it to ``skeleton.flows.definitions``: the same
validation, revision and publication as any other draft, and only for who administers flows. The
key, which the person never types, comes from the app that owns the record and the name given.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.translation import gettext

from . import definitions, policies, registry
from .errors import FlowUnavailable
from .spec import Assignment, FlowSpec, Sla, Transition, approval, end, start, task

REFUSALS = ("return", "close")
APPROVAL_STEP = "approval"
KEY_LENGTH = 60


def _require_admin(actor: Any) -> None:
    if not policies.is_flow_admin(actor):
        raise PermissionDenied("Flow administration required.")


def slug(text: Any, *, fallback: str = "etapa") -> str:
    """``"Aprovação de compra"`` → ``"aprovacao_de_compra"``: a valid name for a key."""
    plain = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii").lower()
    name = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:KEY_LENGTH].rstrip("_")
    return name if re.match(r"[a-z]", name) else f"{fallback}_{name}".rstrip("_")


def free_key(name: str, taken: Any) -> str:
    """``name``, or ``name_2``, ``name_3``… when it is already used."""
    candidate, number = name, 1
    while candidate in taken:
        number += 1
        candidate = f"{name}_{number}"
    return candidate


def flow_key(app_label: str, label: Any) -> str:
    """A key no flow of the app uses in this organization, from the name the person gave."""
    from .models import FlowDefinition, FlowDraft

    prefix = f"{app_label}."
    taken = {spec.key for spec in registry.all_flows()}
    for model in (FlowDraft, FlowDefinition):
        taken.update(model.objects.filter(key__startswith=prefix).values_list("key", flat=True))
    return free_key((prefix + slug(label, fallback="fluxo"))[:90], taken)


def subject_tables() -> list[tuple[str, str]]:
    """What a flow may be about: ``(table key, "Reembolsos, do Financeiro")`` of the apps in use."""
    from skeleton.common.models import SecuredRecord
    from skeleton.system.app_registry import get_app
    from skeleton.system.registry import all_specs

    apps: dict[str, str | None] = {}
    tables = []
    for spec in all_specs():
        if not spec.expose_api or not issubclass(spec.model, SecuredRecord):
            continue
        label = spec.model._meta.app_label
        if label not in apps:
            try:
                policies.require_flow_app(label)
                apps[label] = str(get_app(label).label)
            except FlowUnavailable:
                apps[label] = None
        if apps[label] is not None:
            name = str(spec.label or spec.model._meta.verbose_name_plural)
            tables.append(
                (
                    spec.model._meta.label_lower,
                    gettext("%(table)s, do aplicativo %(app)s")
                    % {"table": name[:1].upper() + name[1:], "app": apps[label]},
                )
            )
    return sorted(tables, key=lambda item: item[1].casefold())


# A ready approval: someone asks, someone approves or refuses.
def simple_approval(
    *, key: str, label: str, subject_table: str, refusal: str = "return", sla: Sla | None = None
) -> FlowSpec:
    """The flow of a simple approval. Refused, the request goes back to who asked, or ends.

    By default the administrators decide; the people chosen on the screen are the organization's
    configuration of the step (``FlowStepAssignment``), never part of the definition.
    """
    steps = [
        start("start", label=gettext("Pedido")),
        approval(
            APPROVAL_STEP,
            label=gettext("Aprovação"),
            assignees=(Assignment.role("organization_admin"),),
            sla=sla,
        ),
        end("approved", label=gettext("Aprovado")),
    ]
    transitions = [Transition("start", APPROVAL_STEP), Transition(APPROVAL_STEP, "approved", on="approved")]
    if refusal == "return":
        steps.insert(2, task("fix", label=gettext("Corrigir o pedido"), assignees=(Assignment.starter(),)))
        transitions += [
            Transition(APPROVAL_STEP, "fix", on="rejected"),
            Transition("fix", APPROVAL_STEP, key="resend", label=gettext("Pedir de novo")),
        ]
    else:
        steps.append(end("rejected", label=gettext("Recusado")))
        transitions.append(Transition(APPROVAL_STEP, "rejected", on="rejected"))
    return FlowSpec(
        key=key,
        version=definitions.DRAFT_VERSION,
        label=label,
        owner_app=subject_table.split(".", 1)[0],
        subject_table=subject_table,
        steps=tuple(steps),
        transitions=tuple(transitions),
    )


def _allowed_table(subject_table: Any) -> str:
    if subject_table not in {key for key, _ in subject_tables()}:
        raise ValidationError({"subject_table": gettext("Escolha o que é pedido.")})
    return str(subject_table)


def create_simple_approval(
    actor: Any,
    *,
    label: str,
    subject_table: str,
    groups: list[str],
    people: list[str],
    refusal: str = "return",
    sla: Sla | None = None,
    key: str = "",
    publish: bool = False,
) -> definitions.DraftInfo:
    """Create the draft of a simple approval with who approves, and publish it when asked.

    One transaction: if publishing or saving who approves is refused, nothing stays behind.
    """
    _require_admin(actor)
    if refusal not in REFUSALS:
        raise ValidationError({"refusal": gettext("Escolha o que acontece quando for recusado.")})
    table = _allowed_table(subject_table)
    if publish and not (groups or people):
        raise ValidationError({"groups": gettext("Escolha um grupo ou uma pessoa.")})
    from skeleton.tenancy.context import current_context
    from skeleton.tenancy.setting_locks import require_keys_unlocked

    app_label = table.split(".", 1)[0]
    spec = simple_approval(
        key=key or flow_key(app_label, label), label=label, subject_table=table, refusal=refusal, sla=sla
    )
    raw = spec.to_json()
    raw.pop("version")
    if groups or people:
        require_keys_unlocked("flows.assignments", field="groups")
        raw[definitions.STEP_ASSIGNMENTS] = {
            APPROVAL_STEP: {"groups": list(groups), "people": list(people), "mode": "queue", "revision": 0}
        }
    with transaction.atomic(using=current_context().using):
        item = definitions.save_draft(actor, specification=raw)
        if publish:
            item = definitions.publish_draft(actor, draft_id=item.sysid, expected_revision=item.revision)
    return item


# Copies.
@dataclass(frozen=True)
class CopySource:
    key: str
    label: str
    app: str
    steps: str
    spec: FlowSpec


def copy_sources(actor: Any) -> tuple[CopySource, ...]:
    """The flows that may be copied: the ones an app offers and the organization's published ones."""
    from skeleton.system.app_registry import get_app

    from .engine import specification_of
    from .models import FlowDefinition, FlowDraft
    from .wording import step_count_words

    _require_admin(actor)
    specs = [spec for spec in registry.all_flows() if spec.allow_copy]
    published = dict(FlowDraft.objects.filter(published_version__isnull=False).values_list("key", "published_version"))
    if published:
        rows = FlowDefinition.objects.filter(key__in=published, version__in=set(published.values()))
        specs += [specification_of(row) for row in rows if published[row.key] == row.version]
    enabled: dict[str, bool] = {}
    found = []
    for spec in specs:
        if spec.owner_app not in enabled:
            try:
                policies.require_flow_app(spec.owner_app)
                enabled[spec.owner_app] = True
            except FlowUnavailable:
                enabled[spec.owner_app] = False
        if enabled[spec.owner_app]:
            app = str(get_app(spec.owner_app).label)
            found.append(CopySource(spec.key, spec.label, app, step_count_words(spec), spec))
    return tuple(sorted(found, key=lambda item: (item.label.casefold(), item.key)))


def copy_flow(actor: Any, *, source: str, label: str, key: str = "") -> definitions.DraftInfo:
    """A draft with the steps, paths, forms and people of another flow. The original does not change."""
    from .models import FlowStepAssignment

    original = next((item for item in copy_sources(actor) if item.key == source), None)
    if original is None:
        raise ValidationError({"source": gettext("Escolha um dos fluxos da lista.")})
    raw = original.spec.to_json()
    for name in ("version", "allow_copy"):
        raw.pop(name, None)
    raw.update(key=key or flow_key(original.spec.owner_app, label), label=label)
    human = {item["key"] for item in raw["steps"] if item["kind"] in ("task", "approval")}
    chosen = {
        row.step_key: {"groups": row.groups, "people": row.people, "mode": row.mode, "revision": 0}
        for row in FlowStepAssignment.objects.filter(flow_key=source, step_key__in=human)
        if row.groups or row.people
    }
    from skeleton.tenancy.setting_locks import locked_values

    if chosen and "flows.assignments" not in locked_values():
        raw[definitions.STEP_ASSIGNMENTS] = chosen
    return definitions.save_draft(actor, specification=raw)
