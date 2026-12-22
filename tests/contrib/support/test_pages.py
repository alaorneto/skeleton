"""The pages of the tickets (#1285): the organization's, the platform's screen and the help center's links."""

import re

from django.urls import reverse

from skeleton.contrib.support.models import Ticket
from skeleton.tenancy.context import system_context
from skeleton.testing.service_api import acting_as
from tests.site_support import sites  # noqa: F401


def org_url(name, organization, **kwargs):
    return reverse(f"skeleton_support:{name}", kwargs={"organization_id": organization.pk, **kwargs})


def queue_url():
    return reverse("platform:app-screen", kwargs={"app_label": "skeleton_support", "screen_id": "queue"})


def csrf(client):
    return client.cookies["csrftoken"].value


def open_through_the_page(desk, client):
    page = client.get(org_url("new", desk.a))
    assert page.status_code == 200
    token = re.search(r'name="token" value="([^"]+)"', page.text).group(1)
    data = {
        "queue": "skeleton_support.platform",
        "category": "acesso",
        "priority": "high",
        "subject": "Não entro na conta",
        "body": "Depois de trocar a senha <script>alert(1)</script> não entro.",
        "token": token,
        "csrfmiddlewaretoken": csrf(client),
    }
    created = client.post(org_url("new", desk.a), data)
    assert created.status_code == 302
    again = client.post(org_url("new", desk.a), data)  # The same page sent twice: one ticket.
    assert again.status_code == 302 and again["Location"] == created["Location"]
    with system_context(reason="test:ticket-pages", organization_id=desk.a.pk):
        return Ticket.objects.get()


def test_the_organization_opens_follows_and_answers(desk, login):
    client = login(desk.admin)
    ticket = open_through_the_page(desk, client)
    page = client.get(org_url("ticket", desk.a, ticket_id=ticket.pk))
    assert page.status_code == 200
    assert ticket.code in page.text and "Não entro na conta" in page.text
    assert "&lt;script&gt;" in page.text and "<script>alert" not in page.text  # Markdown, always escaped.
    assert "Chamado aberto" in page.text and "instance_started" not in page.text  # Milestones, labelled.
    listing = client.get(org_url("home", desk.a))
    assert listing.status_code == 200 and ticket.code in listing.text
    answered = client.post(
        org_url("action", desk.a, ticket_id=ticket.pk, action="reply"),
        {"body": "Mais um detalhe.", "expected_revision": ticket.revision, "csrfmiddlewaretoken": csrf(client)},
    )
    assert answered.status_code == 302
    stale = client.post(
        org_url("action", desk.a, ticket_id=ticket.pk, action="reply"),
        {"body": "De novo.", "expected_revision": ticket.revision, "csrfmiddlewaretoken": csrf(client)},
        follow=True,
    )
    assert "mudou desde que você o abriu" in stale.text
    assert client.post(org_url("action", desk.a, ticket_id=ticket.pk, action="explode"), {}).status_code in (403, 404)


def test_members_and_other_organizations_do_not_reach_the_ticket(desk, login):
    ticket = open_through_the_page(desk, login(desk.admin))
    alice = login(desk.alice)
    assert alice.get(org_url("new", desk.a)).status_code == 403
    assert alice.get(org_url("ticket", desk.a, ticket_id=ticket.pk)).status_code == 404
    assert alice.get(org_url("ticket", desk.b, ticket_id=ticket.pk)).status_code == 404
    assert login(desk.bob).get(org_url("ticket", desk.b, ticket_id=ticket.pk)).status_code == 404


def test_the_platform_lists_reads_and_answers(desk, login):
    ticket = open_through_the_page(desk, login(desk.admin))
    client = login(desk.outsider)
    queue = client.get(queue_url())
    assert queue.status_code == 200
    assert ticket.code in queue.text and "Security A" in queue.text
    detail_url = f"{queue_url()}?organization={desk.a.pk}&ticket={ticket.pk}"
    detail = client.get(detail_url)
    assert detail.status_code == 200 and "Não entro na conta" in detail.text
    answered = client.post(
        detail_url,
        {
            "action": "resolve",
            "body": "Senha redefinida.",
            "expected_revision": ticket.revision,
            "csrfmiddlewaretoken": csrf(client),
        },
    )
    assert answered.status_code == 302
    with system_context(reason="test:ticket-pages", organization_id=desk.a.pk):
        assert Ticket.objects.get().status == "resolved"
    wrong = f"{queue_url()}?organization={desk.b.pk}&ticket={ticket.pk}"
    assert client.get(wrong).status_code == 404  # The index names the organization; B has no such ticket.
    assert client.get(f"{queue_url()}?organization=x&ticket=y").status_code == 404
    assert login(desk.admin).get(queue_url()).status_code in (403, 404)  # Only the platform.


def test_the_help_center_links_follow_the_app(desk, login):
    from skeleton.testing.applications import activate_app, open_app

    open_app("skeleton_helpcenter")
    activate_app("skeleton_helpcenter", desk.a.pk)
    help_home = reverse("help:home", kwargs={"organization_id": desk.a.pk})
    admin_page = login(desk.admin).get(help_home)
    assert admin_page.status_code == 200
    assert org_url("new", desk.a) in admin_page.text and org_url("home", desk.a) in admin_page.text
    member_page = login(desk.alice).get(help_home)  # A member opens no platform ticket and reads none.
    assert org_url("new", desk.a) not in member_page.text and org_url("home", desk.a) not in member_page.text
    from tests.contrib.support.test_tickets import switch_off

    switch_off("skeleton_support", desk.a)
    without = login(desk.admin).get(help_home)
    assert without.status_code == 200 and org_url("home", desk.a) not in without.text


def test_the_wheel_snapshot_matches_the_installed_models(desk):
    import json
    from pathlib import Path

    from skeleton.conf.bundled import retained_snapshot_paths
    from skeleton.system.retained_schema import export_schema

    [path] = retained_snapshot_paths(["support"])
    shipped = json.loads(Path(path).read_text(encoding="utf-8"))
    assert shipped["tables"] == export_schema("skeleton_support")["tables"], (
        "Regenerate retained_schema.json (export_record_schema)."
    )


def test_the_platform_queue_has_three_tabs_and_the_ticket_leads_to_the_organization(desk, login):
    ticket = open_through_the_page(desk, login(desk.admin))
    client = login(desk.outsider)
    waiting = client.get(queue_url())
    assert "1 chamado espera a sua resposta" in waiting.text and "Esperando há" in waiting.text
    assert client.get(f"{queue_url()}?view=open").text.count(ticket.code) == 1  # The former tab still answers.
    assert ticket.code not in client.get(f"{queue_url()}?view=organization").text
    assert ticket.code not in client.get(f"{queue_url()}?view=closed").text
    detail_url = f"{queue_url()}?organization={desk.a.pk}&ticket={ticket.pk}"
    detail = client.get(detail_url)
    assert "espera a sua resposta há" in detail.text
    assert reverse("platform:organization", args=(desk.a.pk,)) in detail.text
    answer = {
        "action": "reply",
        "body": "Qual navegador?",
        "expected_revision": ticket.revision,
        "csrfmiddlewaretoken": csrf(client),
    }
    assert client.post(detail_url, answer).status_code == 302
    assert "Sem resposta há" in client.get(f"{queue_url()}?view=organization").text
    assert ticket.code in client.get(f"{queue_url()}?view=organization").text
    assert "Nenhum chamado espera você." in client.get(queue_url()).text


def test_the_list_says_whose_turn_it_is_and_brings_it_first(desk, login):
    from skeleton.contrib.support import services
    from tests.contrib.support.test_tickets import open_platform_ticket, platform

    waiting = open_platform_ticket(desk, subject="Espera a pessoa")
    with platform(desk, desk.a) as agent:
        services.reply(agent, waiting.sysid, body="Qual tela?", expected_revision=waiting.revision)
    open_platform_ticket(desk, subject="Espera o suporte")
    client = login(desk.admin)
    listing = client.get(org_url("home", desk.a)).text
    assert listing.index("Espera a pessoa") < listing.index("Espera o suporte")
    assert "Aguardando você" in listing and "Aguardando suporte" in listing
    assert "Espera a pessoa" in client.get(org_url("home", desk.a) + "?status=waiting_requester").text
    assert "Espera a pessoa" not in client.get(org_url("home", desk.a) + "?status=resolved").text


def test_a_ready_ticket_is_prefilled_only_for_who_manages_the_domain(desk, login, sites):  # noqa: F811
    """The certificate of a domain (#1489): the link carries a code and an id, never the text."""
    from skeleton.support.drafts import SITE_CERTIFICATE, draft_url
    from skeleton.tenancy import site_domains

    sites.SKELETON_ORGANIZATION_CUSTOM_DOMAINS = True
    with acting_as(desk.admin, desk.a):
        record = site_domains.add_site_domain(actor=desk.admin, domain="portal.empresa.com")
        url = draft_url(desk.admin, desk.a.pk, SITE_CERTIFICATE, record.pk)
    assert url.startswith(org_url("new", desk.a) + "?") and "empresa" not in url
    page = login(desk.admin).get(url)
    assert page.status_code == 200 and "Certificado para portal.empresa.com" in page.text
    assert "portal.empresa.com" not in login(desk.bob).get(org_url("new", desk.b) + url.split("new/")[-1]).text
    unknown = login(desk.admin).get(org_url("new", desk.a) + "?draft=nothing&ref=x")
    assert unknown.status_code == 200 and "Certificado para" not in unknown.text
