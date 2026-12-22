"""The organization's packages on its billing page, API and service, and the next invoice's estimate (#1040).

Runs on PostgreSQL with the runtime role, with billing on and the clock pinned. The packages are
the epic's example (#1031): *Essencial* (99,00/month, 5 members, 1.024 MB, member 15,00, MB
0,0005), *Profissional* (199,00), *Basico* (49,00) and the add-on *Relatorios* (30,00/month, the
notes app, +2 members, +512 MB); *Interno* is an add-on not offered.
"""

import re
from datetime import UTC, date, datetime

import pytest
from django.urls import reverse

from examples.notes.models import Note
from skeleton.billing import engine
from skeleton.billing.extras import MB
from skeleton.service_api import errors
from skeleton.service_api.billing import BillingService
from skeleton.system import product_packages
from skeleton.tenancy.context import system_context
from skeleton.testing.billing import make_package
from skeleton.testing.service_api import assert_rejects_other_actor, build_service_scenario
from tests import support

pytestmark = pytest.mark.needs_example_app
NOTES = "example_notes"
MAR1 = datetime(2026, 3, 1, tzinfo=UTC)
MAR11 = datetime(2026, 3, 11, tzinfo=UTC)
MAR20 = datetime(2026, 3, 20, tzinfo=UTC)
APR1 = datetime(2026, 4, 1, tzinfo=UTC)


@pytest.fixture
def billing(skeleton_db, settings, monkeypatch):
    settings.SKELETON_BILLING_DEFAULT_CURRENCY = "BRL"
    settings.SKELETON_BILLING_FREE_MONTHS = 0
    settings.SKELETON_ORGANIZATION_MEMBER_LIMIT = None
    scenario = build_service_scenario(Note, slug="billing-org-packages")
    settings.SKELETON_BILLING_ENABLED = True
    clock = {"now": MAR1}
    monkeypatch.setattr(engine, "clock", lambda: clock["now"])
    make_package(
        "essencial",
        price=9900,
        members=5,
        storage_mb=1024,
        extra_member=1500,
        extra_mb_micros=50_000,
        signup_visible=True,
    )
    make_package("profissional", price=19900, members=10, storage_mb=4096, extra_member=1500, signup_visible=True)
    make_package("basico", price=4900, members=3, storage_mb=512, signup_visible=True)
    make_package("relatorios", kind="addon", apps=[NOTES], price=3000, members=2, storage_mb=512, signup_visible=True)
    make_package("interno", kind="addon", price=100, members=1)
    return scenario, clock


def in_org(org):
    return system_context(reason="test:billing-org-packages", organization_id=org.pk)


def subscribe(scenario, code="essencial", *, now=MAR1):
    """``code`` as A's base package, its first invoice (no free months) paid."""
    from skeleton.system.models import AppBundle
    from skeleton.tenancy.models import Organization

    with in_org(scenario.a):
        bundle = AppBundle.objects.get(code=code)
        product_packages.change_base(Organization.all_objects.get(pk=scenario.a.pk), bundle, now=now)
        for invoice in engine.current_subscription().invoices.filter(status="open"):
            engine.settle_invoice(invoice, now=now)


def snapshot(org, day, *, members, members_included, used_mb, included_mb):
    from skeleton.billing.models import UsageSnapshot

    with in_org(org):
        UsageSnapshot(
            organization_id=org.pk,
            day=day,
            members=members,
            members_included=members_included,
            bytes_used=used_mb * MB,
            storage_included_bytes=included_mb * MB,
        ).save()


def voucher(code, **fields):
    from skeleton.billing.models import Voucher

    with system_context(reason="test:billing-org-packages-voucher"):
        Voucher(code=code, **fields).save()


def lines_of(invoice):
    return [(line.kind, line.description, line.amount) for line in invoice.lines.order_by("created_at", "sysid")]


def restrict(org):
    from skeleton.billing.models import BillingAccount

    with in_org(org):
        engine.ensure_account()
        BillingAccount.objects.update(access_state="restricted")


def test_the_estimate_is_the_invoice_the_renewal_issues_and_writes_nothing(billing):
    """An add-on in the middle of the month, members and MB above the allowance and a voucher of 20% for 3 months."""
    from skeleton.billing.models import Invoice, SubscriptionItem, VoucherRedemption

    scenario, clock = billing
    service = BillingService()
    with scenario.acting(scenario.admin_a) as admin:
        assert service.next_invoice(actor=admin) is None  # No subscription.
    subscribe(scenario)
    voucher("VINTE", kind="percent", value=2000, duration="repeating", duration_cycles=3)
    clock["now"] = MAR11
    with scenario.acting(scenario.admin_a) as admin:
        service.add_addon(actor=admin, code="relatorios")
        service.redeem_voucher(actor=admin, code="VINTE")
    # The peak: 9 members (allowance 7) and 2.048 MB (allowance 1.536).
    snapshot(scenario.a, date(2026, 3, 15), members=9, members_included=7, used_mb=2048, included_mb=1536)
    clock["now"] = MAR20
    with in_org(scenario.a):
        counts = (Invoice.objects.count(), SubscriptionItem.objects.count())
        remaining = VoucherRedemption.objects.get().remaining_cycles
    with scenario.acting(scenario.admin_a) as admin:
        preview = service.next_invoice(actor=admin)
        assert preview == service.next_invoice(actor=admin)
    with in_org(scenario.a):
        assert (Invoice.objects.count(), SubscriptionItem.objects.count()) == counts  # The estimate wrote nothing.
        assert VoucherRedemption.objects.get().remaining_cycles == remaining == 3
        invoice = engine.renew_due(now=APR1)
        issued = lines_of(invoice)
        totals = (invoice.subtotal, invoice.discount_total, invoice.tax_total, invoice.total)
    assert preview.estimated and preview.issue_at == APR1 and preview.currency == "BRL"
    assert [(line.kind, line.description, line.amount) for line in preview.lines] == issued
    assert (preview.subtotal, preview.discount, preview.tax, preview.total) == totals
    kinds = [kind for kind, _, _ in issued]
    assert kinds == ["subscription", "subscription", "proration", "overage", "overage", "discount"]
    # 99,00 + 30,00 in advance; 30,00 x 21/31 days of March; 2 x 15,00; 512 MB x 0,0005 = 0,256 -> 0,26.
    assert [amount for _, _, amount in issued[:5]] == [9900, 3000, 2032, 3000, 26]
    assert preview.subtotal == 17958 and preview.discount == 3592 and preview.total == 14366


def test_the_estimate_counts_today_and_follows_what_is_scheduled(billing):
    from skeleton.accounts.services import create_identity

    scenario, clock = billing
    service = BillingService()
    subscribe(scenario)
    clock["now"] = MAR11
    with scenario.acting(scenario.admin_a) as admin:
        service.add_addon(actor=admin, code="relatorios")
    clock["now"] = MAR20
    # Today there are 8 members (allowance 7) and no snapshot yet: the estimate counts the reading of now.
    with system_context(reason="test:billing-org-packages-people"):
        people = [
            create_identity(email=f"p{n}@billing-org-packages.example.test", password=scenario.password)
            for n in range(5)
        ]
    from skeleton.access.models import Role
    from skeleton.access.services import provision_membership

    with in_org(scenario.a):
        for person in people:
            provision_membership(organization=scenario.a, user=person, role=Role.objects.get(code="member"))
    with scenario.acting(scenario.admin_a) as admin:
        preview = service.next_invoice(actor=admin)
        assert [(line.kind, line.amount) for line in preview.lines if line.kind == "overage"] == [("overage", 1500)]
        # A cheaper base package and the add-on's removal wait for the period end; the estimate shows them.
        packages = service.change_base_package(actor=admin, code="basico")
        assert packages.base.code == "essencial" and packages.scheduled_base.code == "basico"
        assert packages.scheduled_for == APR1
        packages = service.remove_addon(actor=admin, code="relatorios")
        assert packages.addon_ends == (("relatorios", APR1),)
        preview = service.next_invoice(actor=admin)
        assert [(line.kind, line.description, line.amount) for line in preview.lines][0] == (
            "subscription",
            "Basico",
            4900,
        )
        assert not any(line.description == "Relatorios" for line in preview.lines)
        service.cancel(actor=admin)
        assert service.next_invoice(actor=admin) is None  # The period end cancels: no invoice.


def test_the_service_lists_changes_and_refuses(billing):
    from skeleton.billing.models import SubscriptionItem

    scenario, clock = billing
    service = BillingService()
    with scenario.acting(scenario.admin_a) as admin:
        offers = service.packages(actor=admin)
        assert [(offer.code, offer.kind, offer.unit_amount) for offer in offers] == [
            ("basico", "base", 4900),
            ("essencial", "base", 9900),
            ("profissional", "base", 19900),
            ("relatorios", "addon", 3000),
        ]
        essencial = offers[1]
        assert (essencial.included_members, essencial.included_storage_bytes) == (5, 1024 * MB)
        assert (essencial.extra_member_amount, essencial.extra_storage_mb_micros) == (1500, 50_000)
        assert offers[3].apps == (NOTES,) and offers[0].extra_member_amount is None
        assert service.current_packages(actor=admin).base is None
        for call in (
            lambda: service.change_base_package(actor=admin, code="relatorios"),  # An add-on.
            lambda: service.change_base_package(actor=admin, code="nada"),
            lambda: service.add_addon(actor=admin, code="interno"),  # Not offered.
            lambda: service.add_addon(actor=admin, code="essencial"),  # A base package.
            lambda: service.remove_addon(actor=admin, code="interno"),
        ):
            with pytest.raises(errors.NotFound):
                call()
        packages = service.change_base_package(actor=admin, code="essencial", terms_version="1")
        assert packages.base.code == "essencial" and engine.account().terms_version_accepted == "1"
    with in_org(scenario.a):
        for invoice in engine.current_subscription().invoices.filter(status="open"):
            engine.settle_invoice(invoice, now=MAR1)
    clock["now"] = MAR11
    with scenario.acting(scenario.admin_a) as admin:
        packages = service.add_addon(actor=admin, code="relatorios")
        assert [addon.code for addon in packages.addons] == ["relatorios"]
        assert service.entitlement(actor=admin, app_label=NOTES) is True
        with pytest.raises(errors.InvalidInput):
            service.add_addon(actor=admin, code="relatorios")  # already_contracted: no second item.
        assert SubscriptionItem.objects.filter(price__product__bundle__code="relatorios").count() == 1
        # An add-on the organization has carries its removal instant; the others take effect now.
        by_code = {offer.code: offer for offer in service.packages(actor=admin)}
        assert by_code["relatorios"].effective_at == APR1
        assert by_code["basico"].effective_at == APR1 and by_code["profissional"].effective_at is None
        # Upgrade now: the price paid shows in the current package.
        packages = service.change_base_package(actor=admin, code="profissional")
        assert packages.base.code == "profissional" and packages.scheduled_base is None
    with scenario.acting(scenario.member) as member:
        for call in (
            lambda: service.packages(actor=member),
            lambda: service.current_packages(actor=member),
            lambda: service.next_invoice(actor=member),
            lambda: service.change_base_package(actor=member, code="basico"),
            lambda: service.add_addon(actor=member, code="relatorios"),
            lambda: service.remove_addon(actor=member, code="relatorios"),
        ):
            with pytest.raises(errors.NotFound):
                call()
    assert_rejects_other_actor(
        scenario.caller(lambda actor: service.current_packages(actor=scenario.admin_a), user=scenario.member)
    )
    with scenario.acting(scenario.admin_b, scenario.b) as admin_b:  # A/B.
        assert service.current_packages(actor=admin_b).base is None
        assert service.next_invoice(actor=admin_b) is None
        with pytest.raises(errors.InvalidInput):
            service.remove_addon(actor=admin_b, code="relatorios")  # B does not have it.
    restrict(scenario.a)
    with scenario.acting(scenario.admin_a) as admin:
        for call in (
            lambda: service.change_base_package(actor=admin, code="essencial"),
            lambda: service.add_addon(actor=admin, code="relatorios"),
            lambda: service.remove_addon(actor=admin, code="relatorios"),
        ):
            with pytest.raises(errors.Conflict) as refused:
                call()
            assert refused.value.code == "organization_restricted"


def overview(client, org):
    return client.get(reverse("billing-overview", kwargs={"organization_id": org.pk}))


def text(response):
    """The page without tags: dates come inside ``<time>``."""
    return re.sub(r"<[^>]+>", "", response.content.decode())


def action(org, name):
    return reverse("billing-action", kwargs={"organization_id": org.pk, "action": name})


def test_the_page_in_the_free_period(billing, settings):
    scenario, clock = billing
    settings.SKELETON_BILLING_FREE_MONTHS = 1
    admin = support.login(scenario.admin_a, password=scenario.password)
    csrf = admin.cookies["csrftoken"].value
    html = overview(admin, scenario.a).content.decode()
    assert "A organização ainda não tem pacote." in html and "Escolher um pacote" in html
    package_url = reverse("billing-package", kwargs={"organization_id": scenario.a.pk})
    page = admin.get(package_url).content.decode()
    assert "Essencial" in page and "Relatorios" not in page and "Vale agora." in page
    refused = admin.post(package_url, {"code": "essencial", "csrfmiddlewaretoken": csrf})
    assert refused.status_code == 400 and "Aceite os termos" in refused.content.decode()
    chosen = admin.post(package_url, {"code": "essencial", "accept_terms": "on", "csrfmiddlewaretoken": csrf})
    assert chosen.status_code == 302
    html = text(overview(admin, scenario.a))
    assert "Grátis até 01/04/2026. Primeira fatura em 01/04/2026." in html
    assert "Seu pacote" in html and "5 usuários e 1 GB" in html
    assert "No período grátis, o uso para na franquia." in html
    confirm = admin.get(action(scenario.a, "add-addon"), {"code": "relatorios"}).content.decode()
    assert "Grátis até 01/04/2026; depois, R$ 30,00 por mês." in confirm and "Aceito os termos" in confirm
    assert admin.get(action(scenario.a, "add-addon"), {"code": "interno"}).status_code == 404
    no_terms = admin.post(action(scenario.a, "add-addon"), {"code": "relatorios", "csrfmiddlewaretoken": csrf})
    assert no_terms.status_code == 400
    added = admin.post(
        action(scenario.a, "add-addon"), {"code": "relatorios", "accept_terms": "on", "csrfmiddlewaretoken": csrf}
    )
    assert added.status_code == 302
    html = overview(admin, scenario.a).content.decode()
    assert f"{action(scenario.a, 'remove-addon')}?code=relatorios" in html and "Mais 2 usuários e 512 MB" in html
    removal = admin.get(action(scenario.a, "remove-addon"), {"code": "relatorios"}).content.decode()
    assert "O add-on sai agora." in removal
    other = support.login(scenario.admin_b, password=scenario.password)
    assert other.get(action(scenario.b, "remove-addon"), {"code": "relatorios"}).status_code == 404  # A/B.


def test_the_page_after_the_free_period_with_extras_and_a_discount(billing, monkeypatch):
    scenario, clock = billing
    subscribe(scenario)
    voucher("VINTE", kind="percent", value=2000, duration="repeating", duration_cycles=3)
    clock["now"] = MAR11
    with scenario.acting(scenario.admin_a) as admin:
        BillingService().redeem_voucher(actor=admin, code="VINTE")
    snapshot(scenario.a, date(2026, 3, 5), members=9, members_included=5, used_mb=2048, included_mb=1024)
    admin = support.login(scenario.admin_a, password=scenario.password)
    csrf = admin.cookies["csrftoken"].value
    html = text(overview(admin, scenario.a))
    assert "Grátis até" not in html
    assert "R$ 15,00 por usuário · R$ 0,51 por GB" in html
    # What was used is on the consumption page (#1489).
    use = re.sub(
        r"\s+", " ", text(admin.get(reverse("billing-consumption", kwargs={"organization_id": scenario.a.pk})))
    )
    assert "Pico do período: 9. 4 acima da franquia: R$ 60,00 na próxima fatura." in use
    assert "1 GB acima da franquia: R$ 0,51 na próxima fatura." in use
    assert "Próxima fatura (estimativa)" in html and "Valores de uso podem mudar até o fechamento." in html
    assert "VINTE" in html and "faltam 3 meses" in html
    page = admin.get(reverse("billing-package", kwargs={"organization_id": scenario.a.pk})).content.decode()
    assert "Vale agora; a diferença proporcional vem na próxima fatura." in page and "+R$ 100,00 por mês" in page
    assert "Vale em 01/04/2026, no fim do período já pago." in page and "−R$ 50,00 por mês" in page
    package_url = reverse("billing-package", kwargs={"organization_id": scenario.a.pk})
    admin.post(package_url, {"code": "basico", "accept_terms": "on", "csrfmiddlewaretoken": csrf})
    html = text(overview(admin, scenario.a))
    assert "Muda para Basico em 01/04/2026." in html and "Manter o pacote atual" in html
    assert admin.post(action(scenario.a, "keep-package"), {"csrfmiddlewaretoken": csrf}).status_code == 302
    assert "Muda para" not in text(overview(admin, scenario.a))
    confirm = admin.get(action(scenario.a, "add-addon"), {"code": "relatorios"}).content.decode()
    assert "R$ 30,00 por mês, junto da sua fatura." in confirm and "Contratar por R$ 30,00 por mês" in confirm
    assert "A próxima fatura, em 01/04/2026, inclui os dias usados até lá." in confirm
    admin.post(
        action(scenario.a, "add-addon"), {"code": "relatorios", "accept_terms": "on", "csrfmiddlewaretoken": csrf}
    )
    removal = admin.get(action(scenario.a, "remove-addon"), {"code": "relatorios"}).content.decode()
    assert "O add-on sai em 01/04/2026, no fim do período já pago, sem reembolso." in removal
    assert "Saem junto os aplicativos que só ele traz" in removal
    admin.post(action(scenario.a, "remove-addon"), {"code": "relatorios", "csrfmiddlewaretoken": csrf})
    response = overview(admin, scenario.a)
    assert "Sai em 01/04/2026" in text(response) and action(scenario.a, "keep-addon") in response.content.decode()
    admin.post(action(scenario.a, "keep-addon"), {"code": "relatorios", "csrfmiddlewaretoken": csrf})
    assert "Sai em" not in text(overview(admin, scenario.a))
    # Who only reads the billing sees the page without the actions.
    import skeleton.web.billing as pages

    with monkeypatch.context() as patched:
        patched.setattr(pages, "has_capability", lambda user, capability: False)
        html = overview(admin, scenario.a).content.decode()
    assert "Trocar de pacote" not in html and action(scenario.a, "remove-addon") not in html
    assert "Aplicar voucher" not in html
    assert "Próxima fatura (estimativa)" in html
    restrict(scenario.a)
    refused = admin.post(package_url, {"code": "profissional", "accept_terms": "on", "csrfmiddlewaretoken": csrf})
    assert refused.status_code == 409 and "Regularize a cobrança" in refused.content.decode()
    refused = admin.post(action(scenario.a, "remove-addon"), {"code": "relatorios", "csrfmiddlewaretoken": csrf})
    assert refused.status_code == 409


def test_the_api_and_its_schema(billing):
    from skeleton.testing.openapi import contract_schema

    scenario, clock = billing
    subscribe(scenario)
    admin = support.login(scenario.admin_a, password=scenario.password)
    csrf = admin.cookies["csrftoken"].value
    api = reverse("api-billing", kwargs={"organization_id": scenario.a.pk})
    data = admin.get(api).json()
    assert data["packages"]["base"]["code"] == "essencial" and data["packages"]["addons"] == []
    assert [offer["code"] for offer in data["offers"]] == ["basico", "essencial", "profissional", "relatorios"]
    assert data["next_invoice"]["total"] == 9900 and data["next_invoice"]["estimated"] is True

    def post(name, body):
        url = reverse("api-billing-action", kwargs={"organization_id": scenario.a.pk, "action": name})
        return admin.post(url, body, content_type="application/json", HTTP_X_CSRFTOKEN=csrf)

    added = post("add-addon", {"code": "relatorios", "terms_version": "1"})
    assert added.status_code == 200 and added.json()["packages"]["addons"][0]["code"] == "relatorios"
    assert post("add-addon", {"code": "relatorios"}).status_code == 400  # already_contracted.
    assert post("add-addon", {"code": "interno"}).status_code == 404
    removed = post("remove-addon", {"code": "relatorios"}).json()
    assert removed["packages"]["addon_ends"] == [["relatorios", APR1.isoformat()]]
    changed = post("change-package", {"code": "basico"}).json()
    assert changed["packages"]["scheduled_base"]["code"] == "basico"
    for gone in ("contract", "remove"):
        assert post(gone, {}).status_code == 404
    member = support.login(scenario.member, password=scenario.password)
    assert member.get(api).status_code in (403, 404)
    restrict(scenario.a)
    refused = post("change-package", {"code": "profissional"})
    assert refused.status_code == 409 and refused.json()["code"] == "organization_restricted"
    schema = contract_schema()
    package = schema["paths"]["/api/v1/o/{organization_id}/billing/"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["properties"]["packages"]
    assert "scheduled_base" in package["properties"]
