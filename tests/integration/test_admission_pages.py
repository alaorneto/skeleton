"""Pages of who enters and leaves (#1485): requests, links, domains, the rules and the person's own membership.

PostgreSQL with the runtime role. What each service allows is in the suites of requests, links,
domains and MFA; here is what the pages say, offer and refuse.
"""

import re
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from skeleton.tenancy import admission, domains, links
from skeleton.tenancy.context import system_context, tenant_context
from tests.integration.test_join_requests import (
    clean_rate_limit,
    identity,
    login,
    member_with_role,
    memberships,
    open_requests,
    orgs,
    submit,
)

pytestmark = pytest.mark.usefixtures("skeleton_db")
__all__ = ["clean_rate_limit", "orgs"]


def url(name, organization, *args):
    return reverse(f"web:{name}", args=[organization.pk, *args])


def text_of(response):
    return response.content.decode()


def open_role(owner, organization, name="Atendente"):
    from skeleton.access.models import Role

    with tenant_context(organization_id=organization.pk, actor=owner, source="test:pages-role"):
        role = Role(organization=organization, code=name.lower(), name=name)
        role.save()
    return role


def revision_of(organization, record):
    with system_context(reason="test:pages-revision", organization_id=organization.pk):
        return type(record).objects.get(pk=record.pk).revision


# --- Requests ------------------------------------------------------------------------------------


def test_the_queue_says_how_the_person_enters_and_the_next_step(orgs, subtests):
    owner, a = orgs["owner_a"], orgs["a"]
    open_requests(owner, a)
    person = identity("pages-davi@example.test")
    record = submit(person, a)
    client = login(owner)
    queue = url("join-requests", a)
    with subtests.test("enters as Membro, still without access; refusing is in the menu"):
        text = text_of(client.get(queue))
        assert "Entra como" in text and "Sem acesso ainda" in text and "Dar o acesso é o passo seguinte" in text
        menu = text.split('class="more-menu-panel"')[-1]
        assert "Recusar pedido" in menu and "Aprovar com outro papel" in menu
    response = client.post(
        url("join-request-decide", a, record.pk), {"decision": "approve", "revision": record.revision}
    )
    with subtests.test("approved: straight to the person's access"):
        rows, _ = memberships(owner, a, person)
        page = reverse("web:access-edit", args=[a.pk, "memberships", rows[0].pk])
        assert response.status_code == 302 and response.url == f"{queue}?approved={rows[0].pk}"
        text = text_of(client.get(response.url))
        assert "Falta dar acesso a" in text and page in text
    with subtests.test("who decides but does not manage access is not sent to a page that refuses"):
        manager = member_with_role(owner, a, "pages-people@example.test", "people_manager")
        assert "Falta dar acesso a" not in text_of(login(manager).get(f"{queue}?approved={rows[0].pk}"))
    with subtests.test("another organization's member is not named"):
        assert "Falta dar acesso a" not in text_of(
            login(orgs["owner_b"]).get(f"{url('join-requests', orgs['b'])}?approved={rows[0].pk}")
        )
    with subtests.test("an address that is not a member changes nothing"):
        assert client.get(f"{queue}?approved=x").status_code == 200


def test_a_request_is_approved_with_another_role(orgs, subtests):
    owner, a, b = orgs["owner_a"], orgs["a"], orgs["b"]
    open_requests(owner, a)
    role = open_role(owner, a)
    foreign = open_role(orgs["owner_b"], b, "Estrangeiro")
    person = identity("pages-role@example.test")
    record = submit(person, a)
    page = url("join-request-approve", a, record.pk)
    client = login(owner)
    with subtests.test("the roles come with a line of what each allows; never the administrator"):
        text = text_of(client.get(page))
        assert "Atendente" in text and "Convida, aprova e remove pessoas" in text
        assert "Estrangeiro" not in text and "Administrador" not in text.split("<form")[-1]
    with subtests.test("a role of another organization is refused"):
        assert client.post(page, {"role": foreign.pk, "revision": record.revision}).status_code == 400
        with tenant_context(organization_id=a.pk, actor=owner, source="test:pages-foreign"):
            with pytest.raises(ValidationError):
                admission.decide_join_request(
                    actor=owner, join_request_id=record.pk, approve=True, expected_revision=1, role=foreign
                )
    with subtests.test("a people manager is not offered, and cannot send, a role that administers"):
        manager = login(member_with_role(owner, a, "pages-manager@example.test", "people_manager"))
        assert "Convida, aprova e remove pessoas" not in text_of(manager.get(page))
        from skeleton.access.models import Role

        with system_context(reason="test:pages-privileged", organization_id=a.pk):
            privileged = Role.objects.get(code="people_manager", is_builtin=True)
        assert manager.post(page, {"role": privileged.pk, "revision": record.revision}).status_code == 400
    with subtests.test("who does not decide does not open it"):
        plain = login(member_with_role(owner, a, "pages-plain@example.test", "member"))
        assert plain.get(page).status_code in (403, 404)
        assert login(orgs["owner_b"]).get(url("join-request-approve", b, record.pk)).status_code == 404
    with subtests.test("a stale page decides nothing"):
        assert client.post(page, {"role": role.pk, "revision": record.revision + 5}).status_code == 409
        assert memberships(owner, a, person)[0] == []
    with subtests.test("approved with the role chosen"):
        assert client.post(page, {"role": role.pk, "revision": record.revision}).status_code == 302
        assert memberships(owner, a, person)[1] == ["atendente"]


# --- Links ---------------------------------------------------------------------------------------


def test_the_links_say_whether_they_still_work(orgs, subtests):
    from skeleton.access.models import Role
    from skeleton.tenancy.models import JoinLink

    owner, a = orgs["owner_a"], orgs["a"]
    with tenant_context(organization_id=a.pk, actor=owner, source="test:pages-links"):
        admission.configure_policy(actor=owner, data={"join_links_enabled": True}, expected_revision=0)
        member = Role.objects.get(code="member", is_builtin=True)
        made = {
            name: links.create_join_link(actor=owner, label=name, role=member, mode="direct", days=7, max_uses=5)[0]
            for name in ("Aberto", "Cheio", "Antigo")
        }
    with system_context(reason="test:pages-links", organization_id=a.pk):
        full = JoinLink.objects.get(pk=made["Cheio"].pk)
        full.use_count = full.max_uses
        full.save(update_fields={"use_count"})
    client = login(owner)
    page = url("join-links", a)
    with subtests.test("active and used up"):
        rows = text_of(client.get(page)).split("<tbody>")[1].split("<tr>")
        assert "Ativo" in next(row for row in rows if "Aberto" in row)
        assert "Esgotado" in next(row for row in rows if "Cheio" in row)
    with subtests.test("past its date"):
        from skeleton.web.admission_views import _link_row

        old = made["Antigo"]
        old.expires_at = timezone.now() - timedelta(days=1)
        assert _link_row(old)["label"] == "Venceu"
    with subtests.test("the address of a new link comes once, with a button to copy it"):
        text = text_of(
            client.post(page, {"label": "Turma", "role": member.pk, "mode": "direct", "days": 7, "max_uses": 5})
        )
        address = re.search(r'data-copy[^>]*="([^"]*/join/[^"]+)"', text)
        assert address and "Copiar endereço" in text and "não aparece de novo" in text
        assert address.group(1).rsplit("/", 2)[-2] not in text_of(client.get(page))


# --- Domains -------------------------------------------------------------------------------------


def test_a_domain_without_proof_shows_the_next_step(orgs):
    from skeleton.access.models import Role

    owner, a = orgs["owner_a"], orgs["a"]
    with tenant_context(organization_id=a.pk, actor=owner, source="test:pages-domain"):
        member = Role.objects.get(code="member", is_builtin=True)
        waiting = domains.add_domain(actor=owner, domain="example.org", admission="approval", role=member)
        proved = domains.add_domain(actor=owner, domain="example.com", admission="auto", role=member)
        domains.verify_domain(actor=owner, domain_id=proved.pk, resolver=lambda *_args, **_kwargs: [proved.challenge])
    text = text_of(login(owner).get(url("verified-domains", a)))
    assert "Falta comprovar" in text and "Como comprovar example.org" in text
    assert waiting.challenge in text and "Copiar valor" in text and "Copiar nome" in text
    assert "Como comprovar example.com" not in text and proved.challenge not in text


# --- The person ----------------------------------------------------------------------------------


def test_the_own_membership_says_groups_and_what_the_roles_allow(orgs, subtests):
    owner, a = orgs["owner_a"], orgs["a"]
    person = member_with_role(owner, a, "pages-own@example.test", "member")
    client = login(person)
    page = url("membership", a)
    with subtests.test("who does not administer sees what the roles allow"):
        text = text_of(client.get(page))
        assert "O que você pode fazer" in text and "Nenhum grupo" in text
    with subtests.test("one way out, to the confirmation"):
        assert text.count(f'href="{url("leave-organization", a)}"') == 1
    with subtests.test("who administers does not need the explanation"):
        assert "O que você pode fazer" not in text_of(login(owner).get(page))
    with subtests.test("leaving says there is a way back"):
        text = text_of(client.get(url("leave-organization", a)))
        assert "Para voltar, é preciso um convite" in text and "não se desfaz" not in text


def test_a_refused_request_can_be_asked_again_where_the_organization_still_asks(orgs):
    owner, a = orgs["owner_a"], orgs["a"]
    open_requests(owner, a)
    person = identity("pages-again@example.test")
    record = submit(person, a)
    client = login(person)
    assert "Retirar pedido" in text_of(client.get(reverse("web:join")))
    with tenant_context(organization_id=a.pk, actor=owner, source="test:pages-refuse"):
        admission.decide_join_request(
            actor=owner, join_request_id=record.pk, approve=False, expected_revision=record.revision
        )
    assert "Pedir de novo" in text_of(client.get(reverse("web:join")))
    open_requests(owner, a, discoverable=False, revision=1)
    text = text_of(client.get(reverse("web:join")))
    assert "Recusado" in text and "Pedir de novo" not in text


# --- Second factor -------------------------------------------------------------------------------


def test_the_rule_of_the_second_factor_says_how_many_are_missing(orgs):
    from allauth.mfa.models import Authenticator

    owner, a = orgs["owner_a"], orgs["a"]
    member_with_role(owner, a, "pages-code@example.test", "member")
    member_with_role(orgs["owner_b"], orgs["b"], "pages-elsewhere@example.test", "member")
    client = login(owner)
    page = url("organization-security", a)
    text = text_of(client.get(page))
    assert "1 pessoa; 1 ainda não configurou" in text and "2 pessoas; 2 ainda não configuraram" in text
    assert "pages-code@example.test" not in text  # Counts only: never who.
    with system_context(reason="test:pages-totp"):
        Authenticator.objects.create(user=owner, type=Authenticator.Type.TOTP, data={"secret": "x"})
    text = text_of(client.get(page))
    assert "1 pessoa; ninguém falta configurar" in text and "2 pessoas; 1 ainda não configurou" in text


def test_the_rules_of_entry_name_their_subject(orgs):
    """The three pages of Segurança a member never opens, and the external people inside Pessoas."""
    owner, a = orgs["owner_a"], orgs["a"]
    client = login(owner)
    assert "Entrada de novas pessoas" in text_of(client.get(url("admission", a)))
    assert "Membro, sem acesso ainda" in text_of(client.get(url("admission", a)))
    assert "Provedores de login" in text_of(client.get(url("identity", a)))
    external = text_of(client.get(url("external", a)))
    assert reverse("web:access-list", args=[a.pk, "memberships"]) in external
    assert "Pessoas externas" in text_of(client.get(reverse("web:access-list", args=[a.pk, "memberships"])))
    plain = login(member_with_role(owner, a, "pages-closed@example.test", "member"))
    for name in ("admission", "verified-domains", "identity", "external", "organization-security", "join-links"):
        assert plain.get(url(name, a)).status_code in (403, 404), name
