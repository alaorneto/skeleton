"""Support tickets (#1285): opening, code, the lifecycle through the flow, the platform and the queues.

PostgreSQL with the runtime role. The platform answers inside ``in_organization`` as its pages do.
"""

from contextlib import contextmanager
from uuid import uuid4

import pytest
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from skeleton.contrib.support import services
from skeleton.contrib.support.models import Ticket, TicketMessage
from skeleton.contrib.support.queues import QueueSpec, register_queue, rejected_queues, unregister_queue
from skeleton.contrib.support.service_api import SupportService
from skeleton.service_api.errors import Conflict, Forbidden, InvalidInput, NotFound, Unavailable
from skeleton.service_api.flows import FlowService
from skeleton.service_api.platform_support import PlatformSupportService
from skeleton.tenancy.context import request_context, system_context
from skeleton.testing.service_api import acting_as, assert_service_contract

PLATFORM = "skeleton_support.platform"
HELPDESK = "example_notes.helpdesk"


def opening(**values):
    data = {
        "queue": PLATFORM,
        "subject": "Fatura não abre",
        "body": "O **PDF** da fatura não carrega.",
        "category": "problema",
    }
    return {**data, **values}


@contextmanager
def platform(desk, organization):
    """The platform's page: a global request of the platform administrator, then ``in_organization``."""
    with request_context(actor=desk.outsider, request_id=uuid4(), source="test:support-platform"):
        with services.as_platform(desk.outsider, organization.pk):
            yield desk.outsider


def platform_queue(desk, **filters):
    """The platform's queue as the channel app's screen reads it (only the channel app may)."""
    from skeleton.service_api import applications

    original = applications.calling_app_label
    applications.calling_app_label = lambda: "skeleton_support"
    try:
        with request_context(actor=desk.outsider, request_id=uuid4(), source="test:support-queue"):
            return PlatformSupportService().queue(actor=desk.outsider, **filters).items
    finally:
        applications.calling_app_label = original


def switch_off(app_label, organization):
    """What the organization's administrator does in Apps: the installation stays, disabled."""
    from skeleton.system.models import AppInstallation

    with transaction.atomic(), system_context(reason="test:switch-off", organization_id=organization.pk):
        for record in AppInstallation.all_objects.filter(app_label=app_label, enabled=True):
            record.enabled = False
            record.save(update_fields={"enabled"})


def open_platform_ticket(desk, **values):
    with acting_as(desk.admin, desk.a) as actor:
        return SupportService().open_ticket(actor=actor, **opening(**values))


def test_the_service_api_follows_the_contract():
    assert_service_contract(SupportService)


def test_the_administration_opens_platform_tickets_with_a_gapless_code(desk):
    year = timezone.now().year
    service = SupportService()
    with acting_as(desk.admin, desk.a) as actor:
        assert [queue.key for queue in service.queues(actor=actor)] == [PLATFORM]
        first = service.open_ticket(actor=actor, **opening())
        second = service.open_ticket(actor=actor, **opening(subject="Outro"))
        assert (first.code, second.code) == (f"CH-{year}-000001", f"CH-{year}-000002")
        assert first.status == "open" and first.awaiting == "agent" and first.side == "requester"
        assert first.flow_instance is not None and first.actions == ("reply", "cancel")
        instance = FlowService().instance(actor=actor, instance_id=first.flow_instance)
        assert (instance.flow_key, instance.status) == ("skeleton_support.platform_ticket", "running")
    with acting_as(desk.bob, desk.b) as actor:  # Each organization numbers its own.
        assert service.open_ticket(actor=actor, **opening()).code == f"CH-{year}-000001"
    lines = platform_queue(desk)
    assert {(line.organization_id, line.code, line.awaiting) for line in lines} == {
        (desk.a.pk, first.code, "platform"),
        (desk.a.pk, second.code, "platform"),
        (desk.b.pk, f"CH-{year}-000001", "platform"),
    }


def test_a_member_does_not_open_platform_tickets_and_reads_none(desk):
    ticket = open_platform_ticket(desk)
    service = SupportService()
    with acting_as(desk.alice, desk.a) as actor:
        assert service.queues(actor=actor) == ()
        with pytest.raises(Forbidden) as refused:
            service.open_ticket(actor=actor, **opening())
        assert refused.value.code == "cannot_open"
        assert service.tickets(actor=actor).items == ()
        with pytest.raises(NotFound):
            service.ticket(actor=actor, ticket_id=ticket.sysid)


def test_opening_validates_and_repeats_by_key(desk):
    service = SupportService()
    with acting_as(desk.admin, desk.a) as actor:
        for values in (
            {"queue": "nada.fila"},
            {"subject": ""},
            {"subject": "x" * 201},
            {"body": "   "},
            {"category": "inexistente"},
            {"priority": "maxima"},
        ):
            with pytest.raises(InvalidInput):
                service.open_ticket(actor=actor, **opening(**values))
        first = service.open_ticket(actor=actor, **opening(idempotency_key="envio-1"))
        again = service.open_ticket(actor=actor, **opening(subject="Mudou", idempotency_key="envio-1"))
        assert again.sysid == first.sysid and again.subject == first.subject
        assert service.tickets(actor=actor).items[0].sysid == first.sysid
        assert len(service.tickets(actor=actor).items) == 1


def test_the_whole_lifecycle_runs_through_the_flow(desk):
    service = SupportService()
    ticket = open_platform_ticket(desk)
    with platform(desk, desk.a) as actor:
        seen = service.ticket(actor=actor, ticket_id=ticket.sysid)
        assert seen.side == "agent" and seen.actions == ("reply", "resolve")
        answered = service.reply(
            actor=actor, ticket_id=ticket.sysid, body="Qual navegador?", expected_revision=seen.revision
        )
    assert (answered.status, answered.awaiting) == ("waiting_requester", "requester")
    with acting_as(desk.admin, desk.a) as actor:
        back = service.reply(actor=actor, ticket_id=ticket.sysid, body="Firefox.", expected_revision=answered.revision)
    assert (back.status, back.awaiting) == ("in_progress", "agent")
    with platform(desk, desk.a) as actor:
        solved = service.resolve(
            actor=actor, ticket_id=ticket.sysid, body="Corrigido.", expected_revision=back.revision
        )
    assert solved.status == "resolved" and solved.resolved_at is not None
    with acting_as(desk.admin, desk.a) as actor:
        assert service.ticket(actor=actor, ticket_id=ticket.sysid).actions == ("confirm", "reopen")
        reopened = service.reopen(
            actor=actor, ticket_id=ticket.sysid, body="Ainda falha.", expected_revision=solved.revision
        )
    assert reopened.status == "in_progress" and reopened.resolved_at is None
    with platform(desk, desk.a) as actor:
        solved = service.resolve(
            actor=actor, ticket_id=ticket.sysid, body="Agora sim.", expected_revision=reopened.revision
        )
    with acting_as(desk.admin, desk.a) as actor:
        closed = service.confirm(actor=actor, ticket_id=ticket.sysid, expected_revision=solved.revision)
        assert (closed.status, closed.awaiting, closed.actions) == ("closed", "nobody", ())
        conversation = service.messages(actor=actor, ticket_id=ticket.sysid)
        instance = FlowService().instance(actor=actor, instance_id=ticket.flow_instance)
    assert [(item.side, item.kind) for item in conversation] == [
        ("platform", "message"),
        ("requester", "message"),
        ("platform", "resolution"),
        ("requester", "reopening"),
        ("platform", "resolution"),
    ]
    assert conversation[0].author_id == desk.outsider.pk
    assert instance.status == "completed"
    [line] = platform_queue(desk, include_closed=True)
    assert (line.status, line.awaiting) == ("closed", "nobody") and line.closed_at is not None


def test_each_side_only_does_its_part(desk):
    service = SupportService()
    ticket = open_platform_ticket(desk)
    with acting_as(desk.admin, desk.a) as actor:
        with pytest.raises(Forbidden) as refused:
            service.resolve(actor=actor, ticket_id=ticket.sysid, body="Resolvi.", expected_revision=ticket.revision)
        assert refused.value.code == "agents_only"
        with pytest.raises(Conflict) as early:
            service.confirm(actor=actor, ticket_id=ticket.sysid, expected_revision=ticket.revision)
        assert early.value.code in ("requester_only", "not_resolved")
    with platform(desk, desk.a) as actor, pytest.raises(Forbidden):
        service.cancel(actor=actor, ticket_id=ticket.sysid, expected_revision=ticket.revision)


def test_two_answers_to_the_same_revision_have_one_winner(desk):
    service = SupportService()
    ticket = open_platform_ticket(desk)
    with acting_as(desk.admin, desk.a) as actor:
        service.reply(actor=actor, ticket_id=ticket.sysid, body="Primeira.", expected_revision=ticket.revision)
        with pytest.raises(Conflict) as stale:
            service.reply(actor=actor, ticket_id=ticket.sysid, body="Segunda.", expected_revision=ticket.revision)
    assert stale.value.code == "stale_revision"
    with acting_as(desk.admin, desk.a) as actor:
        assert [item.body for item in service.messages(actor=actor, ticket_id=ticket.sysid)] == ["Primeira."]


def test_organizations_never_see_each_other(desk):
    service = SupportService()
    ticket = open_platform_ticket(desk)
    with acting_as(desk.bob, desk.b) as actor:
        own = service.open_ticket(actor=actor, **opening(subject="Da B"))
        assert [item.sysid for item in service.tickets(actor=actor).items] == [own.sysid]
        for call in (
            lambda: service.ticket(actor=actor, ticket_id=ticket.sysid),
            lambda: service.messages(actor=actor, ticket_id=ticket.sysid),
            lambda: service.reply(actor=actor, ticket_id=ticket.sysid, body="x", expected_revision=ticket.revision),
        ):
            with pytest.raises(NotFound):
                call()
    with platform(desk, desk.b) as actor, pytest.raises(NotFound):  # The platform enters one organization.
        service.ticket(actor=actor, ticket_id=ticket.sysid)


def test_cancel_stops_the_flow_and_closes_the_ticket(desk):
    service = SupportService()
    ticket = open_platform_ticket(desk)
    with acting_as(desk.admin, desk.a) as actor:
        cancelled = service.cancel(
            actor=actor, ticket_id=ticket.sysid, reason="Resolvi sozinho.", expected_revision=ticket.revision
        )
        assert (cancelled.status, cancelled.actions) == ("cancelled", ())
        assert FlowService().instance(actor=actor, instance_id=ticket.flow_instance).status == "cancelled"
        assert [item.kind for item in service.messages(actor=actor, ticket_id=ticket.sysid)] == ["cancellation"]
        with pytest.raises(Conflict) as closed:
            service.reply(actor=actor, ticket_id=ticket.sysid, body="E agora?", expected_revision=cancelled.revision)
    assert closed.value.code == "ticket_closed"


def test_a_resolved_ticket_nobody_answers_closes(desk):
    service = SupportService()
    ticket = open_platform_ticket(desk)
    with platform(desk, desk.a) as actor:
        service.resolve(actor=actor, ticket_id=ticket.sysid, body="Feito.", expected_revision=ticket.revision)
    with transaction.atomic(), system_context(reason="test:auto-close", organization_id=desk.a.pk):
        services.close_after_timeout(ticket.sysid)
    with acting_as(desk.admin, desk.a) as actor:
        assert service.ticket(actor=actor, ticket_id=ticket.sysid).status == "closed"


def test_generic_writes_are_refused(desk):
    from skeleton.system.record_operations import require_operation
    from skeleton.system.registry import get_spec

    spec = get_spec("skeleton_support.ticket")
    for action in ("create", "update", "delete", "restore"):
        with pytest.raises(PermissionDenied):
            require_operation(spec, action)


def test_the_app_switched_off_is_unavailable(desk):
    switch_off("skeleton_support", desk.a)
    with acting_as(desk.admin, desk.a) as actor, pytest.raises(Unavailable):
        SupportService().queues(actor=actor)


def test_the_actor_must_be_the_context_actor(desk):
    with acting_as(desk.admin, desk.a), pytest.raises(Forbidden):
        SupportService().tickets(actor=desk.alice)


@pytest.fixture
def helpdesk_queue(desk):
    """A queue of the example app, with alice requesting and bob answering in A."""
    from skeleton.access.models import AccessGroup, GroupMember
    from skeleton.service_api.access import AccessService

    spec = QueueSpec(
        key=HELPDESK,
        owner_app="example_notes",
        label="Help desk",
        prefix="HD",
        categories=(("acesso", "Acesso"),),
    )
    assert register_queue(spec) == spec
    groups = {}
    with acting_as(desk.admin, desk.a) as actor:
        for profile in ("skeleton_support.requesters", "skeleton_support.agents"):
            groups[profile] = AccessService().profile_group(actor=actor, profile_id=profile).sysid
    with transaction.atomic(), system_context(reason="test:helpdesk-groups", organization_id=desk.a.pk):
        for profile, membership in (
            ("skeleton_support.requesters", desk.alice_membership),
            ("skeleton_support.agents", desk.bob_membership),
        ):
            group = AccessGroup.objects.get(pk=groups[profile])
            GroupMember(organization=desk.a, group=group, membership=membership).save()
    yield groups
    unregister_queue(HELPDESK)


def test_an_organization_queue_of_another_app(desk, helpdesk_queue):
    year = timezone.now().year
    service = SupportService()
    with acting_as(desk.alice, desk.a) as actor:
        assert [queue.key for queue in service.queues(actor=actor)] == [HELPDESK]
        ticket = service.open_ticket(actor=actor, **opening(queue=HELPDESK, category="acesso"))
        assert ticket.code == f"HD-{year}-000001" and ticket.side == "requester"
    with system_context(reason="test:helpdesk-row", organization_id=desk.a.pk):
        row = Ticket.objects.get(pk=ticket.sysid)
    assert (row.visibility, row.owning_group_id) == ("group", helpdesk_queue["skeleton_support.agents"])
    with acting_as(desk.bob, desk.a) as actor:  # An agent: reads and answers a ticket bob did not open.
        seen = service.ticket(actor=actor, ticket_id=ticket.sysid)
        assert seen.side == "agent" and seen.actions == ("reply", "resolve")
        answered = service.reply(
            actor=actor, ticket_id=ticket.sysid, body="Qual usuário?", expected_revision=seen.revision
        )
    assert answered.status == "waiting_requester"
    with acting_as(desk.admin, desk.a) as actor:  # The administration reads every ticket.
        assert service.ticket(actor=actor, ticket_id=ticket.sysid).code == ticket.code
    assert platform_queue(desk) == ()  # Never the platform's.
    with platform(desk, desk.a) as actor, pytest.raises(NotFound):
        service.ticket(actor=actor, ticket_id=ticket.sysid)


def test_an_organization_queue_stops_with_its_app(desk, helpdesk_queue):
    switch_off("example_notes", desk.a)
    with acting_as(desk.alice, desk.a) as actor:
        assert SupportService().queues(actor=actor) == ()
        with pytest.raises(InvalidInput):
            SupportService().open_ticket(actor=actor, **opening(queue=HELPDESK, category="acesso"))


def test_invalid_queues_are_refused_for_the_check(desk, monkeypatch):
    from skeleton.contrib.support import queues
    from skeleton.contrib.support.checks import queue_checks

    monkeypatch.setattr(queues, "_rejected", [])
    before = len(rejected_queues())
    assert register_queue(QueueSpec(key="example_notes.x", owner_app="example_notes", label="X", prefix="x1")) is None
    assert (
        register_queue(
            QueueSpec(key="example_notes.p", owner_app="example_notes", label="P", prefix="PP", audience="platform")
        )
        is None
    )
    assert len(rejected_queues()) == before + 2
    assert {error.id for error in queue_checks()} == {"skeleton_support.E001"}


def test_messages_are_never_edited(desk):
    ticket = open_platform_ticket(desk)
    with acting_as(desk.admin, desk.a) as actor:
        SupportService().reply(actor=actor, ticket_id=ticket.sysid, body="Uma.", expected_revision=ticket.revision)
    with transaction.atomic(), system_context(reason="test:immutable", organization_id=desk.a.pk):
        message = TicketMessage.objects.get(ticket_id=ticket.sysid)
        message.body = "Outra."
        with pytest.raises(Exception), transaction.atomic():  # noqa: B017 - the model or the guard refuses
            message.save()


def test_the_audit_records_the_ticket_and_hides_the_text(desk):
    from skeleton.audit.models import AuditEvent

    service = SupportService()
    ticket = open_platform_ticket(desk)
    with platform(desk, desk.a) as actor:
        service.reply(actor=actor, ticket_id=ticket.sysid, body="Resposta.", expected_revision=ticket.revision)
    with acting_as(desk.admin, desk.a):
        rows = list(AuditEvent.objects.filter(record_sysid=ticket.sysid).order_by("created_at", "record_revision"))
        [message] = AuditEvent.objects.filter(model_label="skeleton_support.ticketmessage")
    assert rows[0].operation == "create" and rows[0].actor_sysid == desk.admin.pk
    assert "O **PDF**" not in str(rows[0].changes) and "body" in rows[0].changes
    assert rows[-1].operation == "update" and rows[-1].actor_sysid == desk.outsider.pk
    assert rows[-1].source.endswith("platform:support")
    assert message.actor_sysid == desk.outsider.pk and "Resposta." not in str(message.changes)
