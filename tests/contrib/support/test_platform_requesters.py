"""Who opens tickets to the platform besides the administration (#1329): the platform requesters.

PostgreSQL with the runtime role. In A, ``admin`` administers; ``alice`` and ``bob`` are members and
both join the group of the profile ``skeleton_support.platform_requesters``. In B, ``alice`` is a
plain member.
"""

import pytest
from django.db import transaction
from django.utils import timezone

from skeleton.contrib.support.queues import PLATFORM_REQUESTERS_PROFILE
from skeleton.contrib.support.service_api import SupportService
from skeleton.service_api.access import AccessService
from skeleton.service_api.errors import Conflict, Forbidden, NotFound
from skeleton.tenancy.context import system_context
from skeleton.testing.service_api import acting_as
from tests.contrib.support.test_tickets import PLATFORM, opening, platform

REFUSAL = "Você não pode abrir chamados para a plataforma. Peça à administração da organização."


def requesters_group(desk, organization):
    with acting_as(desk.admin if organization == desk.a else desk.bob, organization) as actor:
        return AccessService().profile_group(actor=actor, profile_id=PLATFORM_REQUESTERS_PROFILE)


def join(desk, *memberships):
    from skeleton.access.models import AccessGroup, GroupMember

    group = requesters_group(desk, desk.a)
    with transaction.atomic(), system_context(reason="test:platform-requesters", organization_id=desk.a.pk):
        for membership in memberships:
            GroupMember(
                organization=desk.a, group=AccessGroup.objects.get(pk=group.sysid), membership=membership
            ).save()


def leave(desk, membership):
    """What the administrator does in the group's page: the member row goes (soft delete)."""
    from skeleton.access.models import GroupMember

    with transaction.atomic(), system_context(reason="test:platform-requesters", organization_id=desk.a.pk):
        GroupMember.objects.get(membership=membership, group__profile_id=PLATFORM_REQUESTERS_PROFILE).delete()


@pytest.fixture
def requesters(desk):
    join(desk, desk.alice_membership, desk.bob_membership)
    return desk


def test_the_group_comes_with_the_app_in_each_organization(desk, subtests):
    for organization in (desk.a, desk.b):
        with subtests.test(organization.slug):
            group = requesters_group(desk, organization)
            assert group is not None and group.name == "Solicitantes à plataforma"


def test_a_requester_opens_and_follows_only_their_own(requesters):
    desk, service, year = requesters, SupportService(), timezone.now().year
    with acting_as(desk.alice, desk.a) as actor:
        assert [queue.key for queue in service.queues(actor=actor)] == [PLATFORM]
        mine = service.open_ticket(actor=actor, **opening())
        assert mine.code == f"CH-{year}-000001" and mine.side == "requester"
        assert mine.actions == ("reply", "cancel")
        answered = service.reply(
            actor=actor, ticket_id=mine.sysid, body="Mais detalhes.", expected_revision=mine.revision
        )
    with acting_as(desk.bob, desk.a) as actor:
        theirs = service.open_ticket(actor=actor, **opening(subject="Do Bob"))
        assert [item.sysid for item in service.tickets(actor=actor).items] == [theirs.sysid]
        for call in (  # Another requester's ticket: the same answer as a missing one.
            lambda: service.ticket(actor=actor, ticket_id=mine.sysid),
            lambda: service.messages(actor=actor, ticket_id=mine.sysid),
            lambda: service.reply(actor=actor, ticket_id=mine.sysid, body="x", expected_revision=answered.revision),
            lambda: service.cancel(actor=actor, ticket_id=mine.sysid, expected_revision=answered.revision),
        ):
            with pytest.raises(NotFound):
                call()
    with acting_as(desk.admin, desk.a) as actor:  # The administration reads and answers every one.
        assert {item.sysid for item in service.tickets(actor=actor).items} == {mine.sysid, theirs.sysid}
        assert service.ticket(actor=actor, ticket_id=mine.sysid).side == "requester"


def test_the_platform_answers_and_the_opener_is_told(requesters):
    from skeleton.notifications.models import Notification

    desk, service = requesters, SupportService()
    with acting_as(desk.alice, desk.a) as actor:
        ticket = service.open_ticket(actor=actor, **opening())
    with platform(desk, desk.a) as actor:
        resolved = service.resolve(
            actor=actor, ticket_id=ticket.sysid, body="Resolvido.", expected_revision=ticket.revision
        )
    with transaction.atomic(), system_context(reason="test:read", organization_id=desk.a.pk):
        told = Notification.objects.filter(type_code="skeleton_support.ticket_updated", target_sysid=ticket.sysid)
        assert told.exists() and all(row.recipients.get("users") == [str(desk.alice.pk)] for row in told)
    with acting_as(desk.alice, desk.a) as actor:
        assert service.ticket(actor=actor, ticket_id=ticket.sysid).actions == ("confirm", "reopen")
        closed = service.confirm(actor=actor, ticket_id=ticket.sysid, expected_revision=resolved.revision)
        assert closed.status == "closed"


def test_leaving_the_group_takes_everything_away_at_once(requesters):
    desk, service = requesters, SupportService()
    with acting_as(desk.alice, desk.a) as actor:
        ticket = service.open_ticket(actor=actor, **opening())
    leave(desk, desk.alice_membership)
    with acting_as(desk.alice, desk.a) as actor:
        assert service.queues(actor=actor) == ()
        with pytest.raises(Forbidden) as refused:
            service.open_ticket(actor=actor, **opening(subject="De novo"))
        assert refused.value.code == "cannot_open" and refused.value.detail == REFUSAL
        assert service.tickets(actor=actor).items == ()
        with pytest.raises(NotFound):
            service.ticket(actor=actor, ticket_id=ticket.sysid)
        with pytest.raises(NotFound):
            service.reply(actor=actor, ticket_id=ticket.sysid, body="x", expected_revision=ticket.revision)
    with acting_as(desk.admin, desk.a) as actor:  # The ticket stays with the administration.
        assert service.ticket(actor=actor, ticket_id=ticket.sysid).status == "open"


def test_plain_members_and_other_organizations_get_nothing(requesters, subtests):
    desk, service = requesters, SupportService()
    with acting_as(desk.alice, desk.a) as actor:
        ticket = service.open_ticket(actor=actor, **opening())
    with subtests.test("the group of A grants nothing in B"), acting_as(desk.alice, desk.b) as actor:
        assert service.queues(actor=actor) == ()
        with pytest.raises(Forbidden) as refused:
            service.open_ticket(actor=actor, **opening())
        assert refused.value.code == "cannot_open"
        with pytest.raises(NotFound):
            service.ticket(actor=actor, ticket_id=ticket.sysid)
    with subtests.test("a plain member of B reads nothing of A"), acting_as(desk.bob, desk.b) as actor:
        assert ticket.sysid not in {item.sysid for item in service.tickets(actor=actor).items}


def test_two_answers_of_the_requester_have_one_winner(requesters):
    desk, service = requesters, SupportService()
    with acting_as(desk.alice, desk.a) as actor:
        ticket = service.open_ticket(actor=actor, **opening(idempotency_key="envio-1"))
        again = service.open_ticket(actor=actor, **opening(idempotency_key="envio-1"))
        assert again.sysid == ticket.sysid
        service.reply(actor=actor, ticket_id=ticket.sysid, body="Primeira.", expected_revision=ticket.revision)
        with pytest.raises(Conflict) as stale:
            service.reply(actor=actor, ticket_id=ticket.sysid, body="Segunda.", expected_revision=ticket.revision)
        assert stale.value.code == "stale_revision"


def test_the_help_shows_open_ticket_to_the_group_only(requesters, login):
    from django.urls import reverse

    from skeleton.testing.applications import activate_app, open_app

    desk = requesters
    leave(desk, desk.bob_membership)
    open_app("skeleton_helpcenter")
    activate_app("skeleton_helpcenter", desk.a.pk)
    help_home = reverse("help:home", kwargs={"organization_id": desk.a.pk})
    new = reverse("skeleton_support:new", kwargs={"organization_id": desk.a.pk})
    assert new in login(desk.alice).get(help_home).text
    assert new not in login(desk.bob).get(help_home).text
