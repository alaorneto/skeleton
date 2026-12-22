"""The ledger's settings screens (#549, #1112): through LedgerService only, CAS, 400 and 404, no scripts.

The ledger is a library: it has no member pages. Entries, titles, recurrences and reports are
offered by the apps built on it; the ledger keeps only its settings screens (books, period lock,
chart of accounts and account keys), reached from Settings → Apps by who has ``apps.manage``.
"""

import datetime as dt
import re
from pathlib import Path

import pytest
from django.test import Client
from django.urls import NoReverseMatch, reverse

from skeleton.contrib.ledger.service_api import LedgerService

INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)", re.IGNORECASE)
GONE = ("entries", "entry-new", "titles", "title-new", "recurrences", "reports", "home")


def call(scenario, operation, organization=None, **kwargs):
    return scenario.caller(
        lambda actor: getattr(LedgerService(), operation)(actor=actor, **kwargs), organization=organization
    )()


def url(scenario, name, *args, organization=None):
    return reverse(f"skeleton_ledger:{name}", args=((organization or scenario.a).pk, *args))


@pytest.fixture
def ready(scenario):
    call(scenario, "create_default_book")
    call(scenario, "apply_chart")
    return {item.code: item for item in call(scenario, "accounts", page_size=100).items}


@pytest.fixture
def client(scenario):
    client = Client()
    client.force_login(scenario.admin_a)
    return client


def test_the_screens_read_and_write_only_through_the_service():
    source = (Path(__file__).parents[3] / "skeleton/contrib/ledger/views.py").read_text(encoding="utf-8")
    assert (
        "from .models" not in source
        and ".objects" not in source
        and "services import" not in source.replace("from .services import grant_member_access", "")
    )


def test_the_settings_screens_render_without_inline_scripts(scenario, ready, client):
    for page in (url(scenario, "settings"), url(scenario, "accounts")):
        response = client.get(page)
        html = response.content.decode()
        assert response.status_code == 200, page
        assert not INLINE_SCRIPT.search(html), page
        assert "<h1>" in html and "Configurações" in html, page


def test_member_pages_are_gone_and_the_screens_need_apps_manage(scenario, ready):
    for name in GONE:
        with pytest.raises(NoReverseMatch):
            url(scenario, name)
    old = url(scenario, "settings").replace("settings/", "entries/")
    member = Client()
    member.force_login(scenario.member)  # Reads and writes the book, but does not manage apps.
    assert member.get(old).status_code == 404
    for person in (scenario.member, scenario.denied):  # Members without apps.manage: 403, as any settings screen.
        member.force_login(person)
        for name in ("settings", "accounts"):
            assert member.get(url(scenario, name)).status_code == 403, name


def test_the_default_book_is_created_on_the_settings_screen(scenario, client):
    page = client.get(url(scenario, "settings")).content.decode()
    assert "Criar o livro padrão" in page
    assert client.get(url(scenario, "accounts")).status_code == 302  # No book yet: back to the settings.
    assert client.post(url(scenario, "default-book"), {"basis": "accrual"}).status_code == 302
    [book] = scenario.caller(lambda actor: LedgerService().books(actor=actor), user=scenario.admin_a)()
    assert (book.is_default, book.basis) == (True, "accrual")
    assert "Criar o livro padrão" not in client.get(url(scenario, "settings")).content.decode()


def test_the_period_lock_checks_the_revision(scenario, ready, client):
    [book] = call(scenario, "books")
    stale = client.post(url(scenario, "lock"), {"revision": "99", "locked_until": "2027-01-31"}, follow=True)
    assert "mudou" in stale.content.decode()
    assert call(scenario, "books")[0].locked_until is None
    client.post(url(scenario, "lock"), {"revision": str(book.revision), "locked_until": "2027-01-31"})
    assert call(scenario, "books")[0].locked_until == dt.date(2027, 1, 31)
    for typed, reason in (("31/01/2027", "A data da trava não existe"), ("1500-01-01", "O ano 1500 não é aceito")):
        refused = client.post(url(scenario, "lock"), {"revision": str(book.revision), "locked_until": typed})
        html = refused.content.decode()
        assert refused.status_code == 400 and "Pedido inválido" in html and "nada foi alterado" in html
        assert reason in html and url(scenario, "settings") in html
    assert call(scenario, "books")[0].locked_until == dt.date(2027, 1, 31)


def test_the_chart_of_accounts_and_its_keys(scenario, ready, client):
    expense = ready["5.1"]
    client.post(
        url(scenario, "account-active", expense.sysid), {"revision": str(expense.revision), "is_active": "false"}
    )
    accounts = {item.code: item for item in call(scenario, "accounts", page_size=100).items}
    assert not accounts["5.1"].is_active
    created = client.post(
        url(scenario, "accounts"),
        {
            "form": "account",
            "account-code": "5.9",
            "account-name": "Outras",
            "account-kind": "expense",
            "account-parent": str(accounts["5"].sysid),
        },
    )
    assert created.status_code == 302
    duplicate = client.post(
        url(scenario, "accounts"),
        {"form": "account", "account-code": "5.9", "account-name": "Outras", "account-kind": "expense"},
    )
    assert duplicate.status_code == 400
    client.post(url(scenario, "bind-key"), {"key": "ledger.expenses", "account": str(accounts["5.4"].sysid)})
    keys = {key.code: key.account_id for key in call(scenario, "account_keys")}
    assert keys["ledger.expenses"] == accounts["5.4"].sysid


def test_the_accounts_screen_shows_labels_and_its_form_uses_cards_and_search(scenario, ready, client):
    accounts = client.get(url(scenario, "accounts"))
    html = accounts.content.decode()
    assert "<td>Despesa</td>" in html and "<td>expense</td>" not in html
    assert "data-reversible" in html
    form = accounts.context["account_form"]
    assert form.fields["kind"].widget.__class__.__name__ == "ChoiceCards"
    assert form.fields["parent"].widget.attrs.get("data-combobox") == ""


def test_member_access_is_granted_from_the_settings_screen(scenario, ready, client):
    assert url(scenario, "member-access") in client.get(url(scenario, "settings")).content.decode()
    response = client.post(url(scenario, "member-access"))
    assert response.status_code == 302 and response["Location"] == url(scenario, "settings")
    member = Client()
    member.force_login(scenario.member)
    assert member.post(url(scenario, "member-access")).status_code == 403


def test_organization_b_does_not_reach_the_screens_of_a(scenario, ready):
    other = Client()
    other.force_login(scenario.admin_b)
    for name in ("settings", "accounts"):
        assert other.get(url(scenario, name)).status_code == 404, name
