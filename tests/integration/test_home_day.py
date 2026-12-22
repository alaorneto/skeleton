"""The first question of the day (#1484): the home of the core, "Precisa de você" and "Minhas organizações"."""

import re
from datetime import timedelta
from hashlib import sha256

import pytest
from cryptography.fernet import Fernet
from django.urls import reverse
from django.utils import timezone

from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as
from tests import support
from tests.integration.test_flow_service_api import SECRET, fill, my_task, scenario, start

pytestmark = pytest.mark.needs_example_app
__all__ = ["scenario"]


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD, csrf=False)


def home(organization):
    return reverse("web:dashboard", args=[organization.pk])


def content(client, address):
    response = client.get(address)
    assert response.status_code == 200
    return response.content.decode().split('id="conteudo"', 1)[1]


def test_who_has_just_arrived_sees_the_first_steps_and_then_the_day(scenario):
    member = login(scenario.member)
    page = content(member, home(scenario.a))
    assert "Boas-vindas" in page and "Você entrou na organização" in page and "Para começar" in page
    assert reverse("notifications:preferences") in page and reverse("web:profile") in page
    assert "Nenhuma tarefa por enquanto." in page
    start(scenario)
    page = content(member, home(scenario.a))
    assert "Para começar" not in page and "1 tarefa aberta" in page
    assert re.search(r"<h1>(Bom dia|Boa tarde|Boa noite)", page)
    # Nobody sees the step's key or a sensitive value, and the task's notice does not repeat the task.
    assert ">fill<" not in page and "Preencher" in page


def test_the_late_task_is_on_top_and_an_approval_is_decided_on_the_row(scenario):
    from skeleton.flows.models import FlowTask

    start(scenario)
    fill(scenario, summary="Material de escritório", remark=SECRET)
    task = my_task(scenario, user=scenario.admin_a, scope="available")
    admin = login(scenario.admin_a)
    page = content(admin, home(scenario.a))
    # Only in the queue: the home says how many wait and offers no decision before it is taken.
    assert "1 disponível para você" in page and 'value="approved"' not in page
    address = reverse("flows:task", args=[scenario.a.pk, task.sysid])
    admin.post(address, {"operation": "claim", "revision": task.revision, "inbox": "home"})
    with acting_as(scenario.admin_a, scenario.a):
        row = FlowTask.objects.get(pk=task.sysid)
        row.due_at = timezone.now() - timedelta(days=3)
        row.save(update_fields={"due_at"})
        revision = row.revision
    page = content(admin, home(scenario.a))
    top = page.split('class="now-panel"', 1)[1].split("</section>", 1)[0]
    assert "Atrasada desde" in top and "Material de escritório" in top and "Aprovar" in top and "Rejeitar" in top
    assert SECRET not in page and "1 atrasada" in page
    stale = admin.post(address, {"operation": "approved", "revision": revision - 1, "inbox": "home"})
    assert stale.status_code == 409
    done = admin.post(address, {"operation": "approved", "revision": revision, "inbox": "home"})
    assert done.status_code == 302 and done.url == home(scenario.a)
    assert "now-panel" not in content(admin, home(scenario.a))


def test_where_the_person_stopped_loads_after_the_page_and_only_for_her(scenario):
    from skeleton.service_api.search import SearchService

    member, recents = login(scenario.member), reverse("web:dashboard-recents", args=[scenario.a.pk])
    assert recents not in content(member, home(scenario.a))  # Nothing opened: no empty box.
    with scenario.acting(scenario.member):
        SearchService().record_recent_access(actor=scenario.member, concept="example_notes.note", ref=scenario.note.pk)
    assert recents in content(member, home(scenario.a))
    answer = member.get(recents, headers={"X-Skeleton-Fragment": "1"}).content.decode()
    assert str(scenario.note.pk) in answer
    other = login(scenario.admin_a).get(recents, headers={"X-Skeleton-Fragment": "1"}).content.decode()
    assert str(scenario.note.pk) not in other
    assert login(scenario.outsider).get(recents).status_code in (403, 404)


def expired_invitation(organization, admin, email, name):
    from skeleton.access.models import Role
    from skeleton.tenancy.models import Invitation

    with acting_as(admin, organization):
        return Invitation.objects.create(
            organization=organization,
            email=email,
            name=name,
            role=Role.objects.get(code="member", is_builtin=True),
            token_digest=sha256(email.encode()).hexdigest(),
            expires_at=timezone.now() - timedelta(days=1),
        )


def test_what_needs_the_administrator_comes_with_the_action_and_only_for_who_may(scenario, subtests):
    from skeleton.tenancy.models import Invitation

    invitation = expired_invitation(scenario.a, scenario.admin_a, "luis@example.test", "Luís Exemplo")
    expired_invitation(scenario.b, scenario.admin_b, "outra@example.test", "Outra Pessoa")
    resend = reverse("web:invitation-resend", args=[scenario.a.pk, invitation.pk])
    admin = login(scenario.admin_a)
    with subtests.test("the administrator, on the home and in the settings"):
        for address in (home(scenario.a), reverse("web:organization-admin", args=[scenario.a.pk])):
            page = content(admin, address)
            assert "Precisa de você" in page and "Luís Exemplo ainda não entrou" in page and resend in page
            assert "Outra Pessoa" not in page
        assert "1 assunto precisa de você" in content(admin, home(scenario.a))
    with subtests.test("a member sees nothing of it"):
        page = content(login(scenario.member), home(scenario.a))
        assert "Precisa de você" not in page and "Luís Exemplo" not in page and "Convidar pessoa" not in page
        assert login(scenario.member).post(resend, {"revision": invitation.revision}).status_code == 403
    with subtests.test("a stale revision sends nothing"):
        assert admin.post(resend, {"revision": invitation.revision + 1, "from": "home"}).status_code == 409
    with subtests.test("sending again comes back and the row leaves"):
        sent = admin.post(resend, {"revision": invitation.revision, "from": "home"})
        assert sent.status_code == 302 and sent.url == home(scenario.a)
        with acting_as(scenario.admin_a, scenario.a):
            assert Invitation.objects.filter(expires_at__gt=timezone.now()).count() == 1
        assert "Convite vencido" not in content(admin, home(scenario.a))


def test_what_an_app_shows_never_hides_what_needs_the_administrator(scenario, monkeypatch):
    from skeleton.web import home as home_module

    expired_invitation(scenario.a, scenario.admin_a, "luis@example.test", "Luís Exemplo")
    box = {"name": "example.day", "label": "Dia", "html": "O dia no aplicativo"}
    monkeypatch.setattr(home_module, "home_regions", lambda *args: {"now": [], "main": [box], "side": []})
    page = content(login(scenario.admin_a), home(scenario.a))
    # The app may have a list "Precisa de você" of its own: the core's says whose subject it is.
    assert 0 < page.index("Administração da organização") < page.index("O dia no aplicativo")
    assert "Precisa de você" not in page
    assert 'class="card" aria-labelledby="home-main-1"' in page
    box["bare"] = True  # DashboardWidget(frame=False): a table is its own card.
    page = content(login(scenario.member), home(scenario.a))
    assert '<section aria-labelledby="home-main-1"' in page
    assert "O dia no aplicativo" in page and "Administração da organização" not in page


def test_a_step_nobody_can_take_goes_to_who_administers_the_flows(scenario):
    from skeleton.flows.models import FlowTask
    from skeleton.testing.people import make_group

    start(scenario)
    fill(scenario, remark="ok")
    admin = login(scenario.admin_a)
    assert "Etapa sem responsável" not in content(admin, home(scenario.a))  # Its queue has people.
    empty = make_group(organization=scenario.a, name="Fila vazia")
    with acting_as(scenario.admin_a, scenario.a):
        waiting = FlowTask.objects.get(status="open")
        FlowTask.objects.filter(pk=waiting.pk).update(candidate_role=None, candidate_group=empty)
    page = content(admin, home(scenario.a))
    assert "Etapa sem responsável" in page and f"?task={waiting.pk}" in page
    assert "Etapa sem responsável" not in content(login(scenario.member), home(scenario.a))
    assert "Etapa sem responsável" not in content(login(scenario.admin_b), home(scenario.b))


def test_the_overdue_invoice_is_for_who_pays_it(scenario, settings):
    from skeleton.billing import engine
    from skeleton.billing.models import Invoice
    from skeleton.service_api.billing import BillingService
    from skeleton.testing.billing import make_package, package_price, use_fake_provider

    settings.BILLING_ENCRYPTION_KEYS = [Fernet.generate_key().decode()]
    settings.SKELETON_PUBLIC_URL = "https://app.example.test"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    settings.SKELETON_BILLING_ENABLED = True
    package_price(make_package("plan", apps=["example_notes"], price=34800, signup_visible=True))
    with use_fake_provider():
        with scenario.acting(scenario.admin_a) as admin:
            BillingService().change_base_package(actor=admin, code="plan", terms_version="1")
            [initial] = BillingService().list_invoices(actor=admin).items
            engine.settle_invoice(engine.current_subscription().invoices.get(pk=initial.sysid))
            invoice = engine.renew_due(now=engine.current_subscription().current_period_end)
            Invoice.objects.filter(pk=invoice.pk).update(due_at=timezone.now() - timedelta(days=1))
        pay = reverse("billing-pay", args=[scenario.a.pk, invoice.pk])
        page = content(login(scenario.admin_a), home(scenario.a))
        assert f"Fatura {invoice.number} em atraso" in page and "348,00" in page and f'action="{pay}"' in page
        assert "em atraso" not in content(login(scenario.member), home(scenario.a))


def test_my_organizations_say_what_waits_in_each_one(scenario):
    start(scenario)
    page = content(login(scenario.member), reverse("web:home"))
    assert "Escolha onde você vai trabalhar agora." in page
    first = page.split(f'href="{home(scenario.a)}"', 1)[1].split("</a>", 1)[0]
    assert scenario.a.name in first and "1 tarefa aberta" in first
    assert "Nada esperando por você" in page.split(f'href="{home(scenario.b)}"', 1)[1].split("</a>", 1)[0]
    assert "Portais" not in page and "Falta entrar" not in page
    assert page.index("Organizações") < page.index(home(scenario.a))


def test_a_portal_is_listed_only_while_it_is_open_for_the_person(scenario):
    from skeleton.testing.external import enable_portal, grant_external_access

    enable_portal(scenario.b)
    grant_external_access(scenario.b, scenario.denied)
    client, cards = login(scenario.denied), reverse("web:portal-cards")
    page = content(client, reverse("web:home"))
    assert "Portais" in page and cards in page and scenario.b.name not in page
    portal = reverse("web:portal-organization", args=[scenario.b.pk])
    answer = client.get(cards, headers={"X-Skeleton-Fragment": "1"}).content.decode()
    assert portal in answer and scenario.b.name in answer
    assert portal not in login(scenario.admin_b).get(cards, headers={"X-Skeleton-Fragment": "1"}).content.decode()
    enable_portal(scenario.b, enabled=False)
    assert portal not in client.get(cards, headers={"X-Skeleton-Fragment": "1"}).content.decode()


def test_the_search_counts_the_results_and_finds_a_person_with_her_role(scenario):
    admin, address = login(scenario.admin_a), reverse("web:search", args=[scenario.a.pk])
    empty = content(admin, address)
    assert "Procura no que você pode consultar nesta organização." in empty and "tabelas pesquisáveis" not in empty
    page = admin.post(address, {"q": scenario.member.email}).content.decode().split('id="conteudo"', 1)[1]
    assert f"1 resultado para “{scenario.member.email}”." in page and "Pessoas" in page
    assert "Membro" in page or "membro" in page
    assert "/access/memberships/" in page
    denied = login(scenario.member).post(address, {"q": scenario.admin_a.email}).content.decode()
    assert "/access/memberships/" not in denied.split('id="conteudo"', 1)[1]
