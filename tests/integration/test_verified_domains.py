"""Admission by verified email domain (#28)."""

import time
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from skeleton.accounts.services import bootstrap_identity, create_identity
from skeleton.tenancy import admission, domains
from skeleton.tenancy.context import request_context, system_context, tenant_context
from tests import support

pytestmark = pytest.mark.usefixtures("skeleton_db")
PASSWORD = "Verified-domains-Password!28"


class FakeDNS:
    def __init__(self):
        self.records = {}
        self.fail = None

    def __call__(self, name):
        if self.fail:
            raise LookupError(self.fail)
        return self.records.get(name, [])

    def publish(self, record):
        self.records[domains.CHALLENGE_PREFIX + record.domain] = [record.challenge]


def identity(email, *, verified=True):
    from allauth.account.models import EmailAddress

    with system_context(reason="test:domain-identity"):
        user = create_identity(email=email, password=PASSWORD)
        EmailAddress.objects.create(user=user, email=email, verified=verified, primary=True)
    return user


def demote(user):
    with system_context(reason="test:domain-demote"):
        user.is_staff = user.is_superuser = False
        user.save(update_fields=["is_staff", "is_superuser"])


def role(owner, organization, code="member"):
    from skeleton.access.models import Role

    with tenant_context(organization_id=organization.pk, actor=owner, source="test:domain-role"):
        return Role.objects.get(code=code, is_builtin=True)


@pytest.fixture
def orgs():
    owner_a, org_a = bootstrap_identity(
        email="domain-owner-a@example.test", organization="domain-a", name="Domain A", password=PASSWORD
    )
    owner_b, org_b = bootstrap_identity(
        email="domain-owner-b@example.test", organization="domain-b", name="Domain B", password=PASSWORD
    )
    demote(owner_a)
    demote(owner_b)
    return {"owner_a": owner_a, "a": org_a, "owner_b": owner_b, "b": org_b}


def enable(owner, organization, on=True):
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:domain-policy"):
        current = admission.current_policy()
        admission.configure_policy(
            actor=owner, data={"domain_join_enabled": on}, expected_revision=admission.revision_of(current)
        )


def add(owner, organization, domain, *, mode="auto"):
    chosen = role(owner, organization)
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:domain-add"):
        return domains.add_domain(actor=owner, domain=domain, admission=mode, role=chosen)


def verify(owner, organization, record, dns):
    with tenant_context(organization_id=organization.pk, actor=owner, source="test:domain-verify"):
        return domains.verify_domain(actor=owner, domain_id=record.pk, resolver=dns)


def admit(user, email=None):
    with request_context(actor=None, request_id=uuid4(), source="test:domain-confirm"):
        return domains.apply_verified_email_admission(user, email or user.email)


def member_roles(owner, organization, user):
    from skeleton.access.models import MemberRole
    from skeleton.tenancy.models import Membership

    with tenant_context(organization_id=organization.pk, actor=owner, source="test:domain-check"):
        rows = list(Membership.objects.filter(user=user, is_active=True))
        return sorted(MemberRole.objects.filter(membership__in=rows).values_list("role__code", flat=True))


def test_domains_are_normalized_to_idna():
    assert domains.normalize_domain(" Exämple.COM. ") == "xn--exmple-cua.com"
    assert domains.normalize_domain("sub.empresa.com.br") == "sub.empresa.com.br"
    for bad in ("localhost", "*.empresa.com", "a@b.com", "-x.com", "x..com", "1.2.3.4", "a" * 64 + ".com", 42):
        with pytest.raises(ValidationError):
            domains.normalize_domain(bad)
    assert domains.email_domain("Ana@Empresa.COM") == "empresa.com"


def test_pending_or_failed_domain_admits_nobody(orgs):
    owner, a = orgs["owner_a"], orgs["a"]
    enable(owner, a)
    dns = FakeDNS()
    record = add(owner, a, "pending.example.test")
    person = identity("ana@pending.example.test")
    assert admit(person) == "none"
    assert verify(owner, a, record, dns).status == "pending"  # No TXT yet.
    assert admit(person) == "none" and member_roles(owner, a, person) == []


def test_verified_domain_admits_or_asks_and_policy_switch_applies(orgs):
    owner, a = orgs["owner_a"], orgs["a"]
    dns = FakeDNS()
    record = add(owner, a, "auto.example.test")
    dns.publish(record)
    assert verify(owner, a, record, dns).status == "verified"
    early = identity("early@auto.example.test")
    assert admit(early) == "none"  # Domain admission still off in the policy.
    enable(owner, a)
    assert admit(early) == "admitted" and member_roles(owner, a, early) == ["member"]
    assert admit(early) == "member"
    approval = add(owner, a, "ask.example.test", mode="approval")
    dns.publish(approval)
    verify(owner, a, approval, dns)
    asker = identity("asker@ask.example.test")
    assert admit(asker) == "requested" and member_roles(owner, a, asker) == []
    assert admit(asker) == "requested"  # Idempotent while open.
    unverified = identity("late@auto.example.test", verified=False)
    assert admit(unverified) == "none"


def test_domain_claimed_by_a_is_neutral_for_b_and_never_leads_to_b(orgs, monkeypatch):
    owner_a, a, owner_b, b = orgs["owner_a"], orgs["a"], orgs["owner_b"], orgs["b"]
    enable(owner_a, a)
    enable(owner_b, b)
    dns = FakeDNS()
    mine = add(owner_a, a, "shared.example.test")
    dns.publish(mine)
    verify(owner_a, a, mine, dns)
    theirs = add(owner_b, b, "shared.example.test")
    dns.publish(theirs)
    with pytest.raises(domains.DomainUnavailable):
        verify(owner_b, b, theirs, dns)
    person = identity("bob@shared.example.test")
    assert admit(person) == "admitted"
    assert member_roles(owner_a, a, person) == ["member"] and member_roles(owner_b, b, person) == []
    client = Client()
    assert client.post(reverse("account_login"), {"login": owner_b.email, "password": PASSWORD}).status_code == 302
    monkeypatch.setattr(domains, "dns_txt", dns)
    page = client.get(reverse("web:verified-domains", args=[b.pk]))
    assert page.status_code == 200 and b"shared.example.test" in page.content
    response = client.post(reverse("web:verified-domain-action", args=[b.pk, theirs.pk]), {"action": "verify"})
    assert response.status_code == 409 and "Não foi possível verificar este domínio" in response.content.decode()


def test_former_member_is_never_readmitted_by_domain(orgs):
    from skeleton.access import services as access_services
    from skeleton.access.models import MemberRole
    from skeleton.tenancy.models import Membership

    owner, a = orgs["owner_a"], orgs["a"]
    enable(owner, a)
    dns = FakeDNS()
    record = add(owner, a, "former.example.test")
    dns.publish(record)
    verify(owner, a, record, dns)
    person = identity("carla@former.example.test")
    with tenant_context(organization_id=a.pk, actor=owner, source="test:domain-member"):
        membership = Membership.objects.create(organization=a, user=person)
        MemberRole.objects.create(organization=a, membership=membership, role=role(owner, a))
    with tenant_context(organization_id=a.pk, actor=person, source="test:domain-leave"):
        access_services.leave_organization(person)
    from allauth.account.models import EmailAddress

    with system_context(reason="test:domain-second-email"):
        EmailAddress.objects.create(user=person, email="carla2@former.example.test", verified=True, primary=False)
    assert admit(person, "carla2@former.example.test") == "requested"
    assert member_roles(owner, a, person) == []


def test_recheck_drops_the_claim_after_three_failures(orgs):
    from django.core.management import call_command

    owner, a = orgs["owner_a"], orgs["a"]
    enable(owner, a)
    dns = FakeDNS()
    record = add(owner, a, "flaky.example.test")
    dns.publish(record)
    verify(owner, a, record, dns)
    dns.fail = "timeout"
    for expected in (1, 2):
        report = domains.recheck(resolver=dns)
        assert (report.failures, report.revoked) == (1, 0)
        with tenant_context(organization_id=a.pk, actor=owner, source="test:domain-recheck"):
            assert domains.domains().get().failure_count == expected
    assert domains.recheck(resolver=dns).revoked == 1
    with tenant_context(organization_id=a.pk, actor=owner, source="test:domain-failed"):
        assert domains.domains().get().status == "failed"
    assert admit(identity("dora@flaky.example.test")) == "none"
    # A recovered record does not resurrect the claim: the organization verifies again.
    dns.fail = None
    out = __import__("io").StringIO()
    call_command("verify_domains", "--recheck", stdout=out)
    assert "revoked=0" in out.getvalue()
    assert admit(identity("eva@flaky.example.test")) == "none"


def test_dns_outage_fails_within_the_timeout(orgs, monkeypatch):
    import dns.resolver

    owner, a = orgs["owner_a"], orgs["a"]
    record = add(owner, a, "outage.example.test")
    original = dns.resolver.Resolver

    def unroutable(*args, **kwargs):
        resolver = original(configure=False)
        resolver.nameservers = ["192.0.2.1"]  # TEST-NET-1: never answers.
        return resolver

    monkeypatch.setattr(dns.resolver, "Resolver", unroutable)
    monkeypatch.setattr(domains, "DNS_TIMEOUT_S", 0.5)
    started = time.monotonic()
    result = verify(owner, a, record, None)
    assert time.monotonic() - started < 3
    assert result.status == "pending" and result.last_error_code in {"timeout", "dns_error"}


def test_confirming_an_email_of_the_domain_admits(orgs):
    from allauth.account.models import EmailAddress, EmailConfirmationHMAC

    owner, a = orgs["owner_a"], orgs["a"]
    enable(owner, a)
    dns = FakeDNS()
    record = add(owner, a, "confirm.example.test")
    dns.publish(record)
    verify(owner, a, record, dns)
    person = identity("fabio@confirm.example.test", verified=False)
    address = EmailAddress.objects.get(user=person)
    assert Client().post(reverse("account_confirm_email", args=[EmailConfirmationHMAC(address).key])).status_code == 302
    assert member_roles(owner, a, person) == ["member"]


def test_home_suggests_and_joins_by_domain(orgs):
    owner, a = orgs["owner_a"], orgs["a"]
    person = identity("gabi@suggest.example.test")
    enable(owner, a)
    dns = FakeDNS()
    record = add(owner, a, "suggest.example.test", mode="approval")
    dns.publish(record)
    verify(owner, a, record, dns)
    client = Client()
    assert client.post(reverse("account_login"), {"login": person.email, "password": PASSWORD}).status_code == 302
    home = client.get(reverse("web:home"))
    assert [item["organization_id"] for item in home.context["suggested_organizations"]] == [a.pk]
    assert client.post(reverse("web:join-by-domain", args=[orgs["b"].pk])).status_code == 404
    assert client.post(reverse("web:join-by-domain", args=[a.pk])).status_code == 302
    with request_context(actor=person, request_id=uuid4(), source="test:domain-mine"):
        assert [item.channel for item in admission.my_join_requests(person)] == ["domain"]


def test_platform_revokes_a_disputed_claim(orgs):
    owner, a, owner_b = orgs["owner_a"], orgs["a"], orgs["owner_b"]
    enable(owner, a)
    dns = FakeDNS()
    record = add(owner, a, "dispute.example.test")
    dns.publish(record)
    verify(owner, a, record, dns)
    platform, _ = bootstrap_identity(
        email="domain-platform@example.test", organization="domain-platform", name="P", password=PASSWORD
    )
    client = Client()
    assert client.post(reverse("account_login"), {"login": platform.email, "password": PASSWORD}).status_code == 302
    page = client.get(reverse("platform:domains"))
    [claim] = page.context["rows"]
    confirm = client.get(reverse("platform:domain-revoke", args=[claim.pk]))
    assert confirm.status_code == 200 and claim.domain in confirm.content.decode()
    stale = client.post(reverse("platform:domain-revoke", args=[claim.pk]), {"revision": claim.revision + 1})
    assert stale.status_code == 409
    assert (
        client.post(reverse("platform:domain-revoke", args=[claim.pk]), {"revision": claim.revision}).status_code == 302
    )
    assert admit(identity("hugo@dispute.example.test")) == "none"
    outsider = Client()
    assert outsider.post(reverse("account_login"), {"login": owner_b.email, "password": PASSWORD}).status_code == 302
    assert outsider.get(reverse("platform:domains")).status_code == 403


def test_removing_a_domain_is_confirmed_and_verify_posts_directly(orgs):
    """Removing a domain stops the admission and drops its proof (#955): it goes through the confirmation."""
    owner, a = orgs["owner_a"], orgs["a"]
    record = add(owner, a, "confirma.example.test")
    client = support.login(owner, password=PASSWORD, csrf=False)
    url = reverse("web:verified-domain-action", args=[a.pk, record.pk])
    listing = client.get(reverse("web:verified-domains", args=[a.pk])).content.decode()
    assert f'href="{url}?action=revoke"' in listing
    page = client.get(url + "?action=revoke")
    assert page.status_code == 200 and "Remover domínio" in page.content.decode()
    assert dict(page.context["hidden"]) == {"action": "revoke", "revision": record.revision}
    assert client.get(url).status_code == 405  # Verifying has no confirmation page.
    assert client.post(url, {"action": "revoke", "revision": record.revision}).status_code == 302
    with tenant_context(organization_id=a.pk, actor=owner, source="test:domain-gone"):
        assert not domains.domains().filter(pk=record.pk).exists()
    assert client.get(url + "?action=revoke").status_code == 404


def test_member_of_a_enters_b_directly_by_auto_domain_while_former_member_requests(orgs):
    from skeleton.access import services as access_services
    from skeleton.tenancy.context import tenant_context

    owner_a, a, owner_b, b = orgs["owner_a"], orgs["a"], orgs["owner_b"], orgs["b"]
    enable(owner_b, b)
    dns = FakeDNS()
    record = add(owner_b, b, "cross-auto.example.test", mode="auto")
    dns.publish(record)
    verify(owner_b, b, record, dns)

    # Active member of A (never in B) is admitted directly to B under actor self-discovery RLS.
    member_of_a = identity("member-a@cross-auto.example.test")
    with tenant_context(organization_id=a.pk, actor=owner_a, source="test:domain-member-a"):
        from skeleton.access.models import Role

        access_services.admit_member(
            organization=a, user=member_of_a, role=Role.objects.get(code="member", is_builtin=True)
        )
    with request_context(actor=member_of_a, request_id=uuid4(), source="test:domain-cross-admit"):
        assert domains.apply_verified_email_admission(member_of_a, member_of_a.email) == "admitted"
    assert member_roles(owner_b, b, member_of_a) == ["member"]

    # Former member of B still requires approval in B.
    former = identity("former-b@cross-auto.example.test")
    with tenant_context(organization_id=b.pk, actor=owner_b, source="test:domain-former-b"):
        from skeleton.access.models import Role

        access_services.admit_member(organization=b, user=former, role=Role.objects.get(code="member", is_builtin=True))
    with tenant_context(organization_id=b.pk, actor=former, source="test:domain-former-leave"):
        access_services.leave_organization(former)
    with request_context(actor=former, request_id=uuid4(), source="test:domain-former-rejoin"):
        assert domains.apply_verified_email_admission(former, former.email) == "requested"


def test_concurrent_domain_claim_returns_domain_unavailable_without_500(orgs):
    import threading

    from django.db import connections

    from skeleton.tenancy.context import tenant_context

    owner_a, a, owner_b, b = orgs["owner_a"], orgs["a"], orgs["owner_b"], orgs["b"]
    enable(owner_a, a)
    enable(owner_b, b)
    rec_a = add(owner_a, a, "race-email.example.test")
    rec_b = add(owner_b, b, "race-email.example.test")
    dns = FakeDNS()
    dns.records[domains.CHALLENGE_PREFIX + "race-email.example.test"] = [rec_a.challenge, rec_b.challenge]
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(owner, org, rec) -> None:
        try:
            barrier.wait(timeout=5)
            with tenant_context(organization_id=org.pk, actor=owner, source="test:domain-race"):
                domains.verify_domain(actor=owner, domain_id=rec.pk, resolver=dns)
            outcomes.append("verified")
        except domains.DomainUnavailable:
            outcomes.append("unavailable")
        finally:
            connections.close_all()

    t1 = threading.Thread(target=worker, args=(owner_a, a, rec_a))
    t2 = threading.Thread(target=worker, args=(owner_b, b, rec_b))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert sorted(outcomes) == ["unavailable", "verified"]


def test_a_claim_committed_after_the_lookup_is_unavailable_not_an_error(orgs, monkeypatch):
    """The other organization's claim lands between our lookup and our insert (#1272).

    The lookup cannot lock a claim that does not exist yet; the model's own validation of the live
    constraint then refuses ours before the database does, and that is the same neutral failure.
    """
    from skeleton.tenancy.models import DomainClaim

    owner_a, a, owner_b, b = orgs["owner_a"], orgs["a"], orgs["owner_b"], orgs["b"]
    enable(owner_a, a)
    enable(owner_b, b)
    rec_a = add(owner_a, a, "late-claim.example.test")
    rec_b = add(owner_b, b, "late-claim.example.test")
    dns = FakeDNS()
    dns.records[domains.CHALLENGE_PREFIX + "late-claim.example.test"] = [rec_a.challenge, rec_b.challenge]
    verify(owner_b, b, rec_b, dns)
    claims = DomainClaim.objects
    # The lookup sees the domain as free, as it does when the other claim commits right after it.
    monkeypatch.setattr(claims, "select_for_update", lambda *args, **kwargs: claims.none())
    with pytest.raises(domains.DomainUnavailable):
        verify(owner_a, a, rec_a, dns)
