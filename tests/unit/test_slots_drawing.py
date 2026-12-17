"""Drawing interface slots (#1052) without a database: the data of each kind, the links and the templates."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, path
from django.utils import translation
from django.utils.safestring import SafeString

from skeleton.system.slots import Highlight, Notice, Slot, SlotContribution, SlotItem
from skeleton.web import slots as drawing
from skeleton.web.slots import SlotDataError, _checked, _reverse, _urls

HOSTILE = '<script>alert("x")</script>'
ORGANIZATION = uuid4()


def target(request, **kwargs):  # pragma: no cover - only reversed
    raise AssertionError


urlpatterns = [
    path("o/<uuid:organization_id>/crm/customers/<uuid:customer_id>/", target, name="crm_customer"),
    path("o/<uuid:organization_id>/crm/customers/<uuid:customer_id>/orders/<uuid:order_id>/", target, name="crm_order"),
    path("o/<uuid:organization_id>/crm/", target, name="crm_home"),
]


def slot(kind, subject=("customer_id",)):
    return Slot(f"orders.{kind}_slot", "orders", kind, subject, "Encaixe")


@pytest.fixture
def routes(settings, monkeypatch):
    settings.ROOT_URLCONF = __name__
    monkeypatch.setattr(drawing, "current_context", lambda: SimpleNamespace(organization_id=ORGANIZATION))


def test_the_data_of_each_kind(subtests):
    one = Highlight(label="Cliente desde", value="2019")
    cases = {
        "highlight": [(one, (one,)), ((one, one), (one, one)), ((one,) * 3, (one,) * 3), (None, None)],
        "notice": [(Notice(tone="warning", title="Atraso"), Notice(tone="warning", title="Atraso")), (None, None)],
        "panel": [({"total": 3}, {"total": 3}), (None, None)],
        "action": [(None, None), (True, True), (False, False)],
        "tab": [(None, None), (False, False)],
    }
    for kind, accepted in cases.items():
        for given, expected in accepted:
            with subtests.test(f"{kind} accepts {given!r}"):
                assert _checked(slot(kind), given) == expected
    refused = {
        "highlight": ["2019", (), (one,) * 4, [one], (one, "x"), Notice(tone="info", title="x")],
        "notice": ["Atraso", one, {"title": "x"}],
        "panel": ["<p>x</p>", [("a", 1)], one],
        "action": ["/url", 1, {}],
        "tab": ["Aba", 0],
    }
    for kind, values in refused.items():
        for value in values:
            with subtests.test(f"{kind} refuses {value!r}"), pytest.raises(SlotDataError):
                _checked(slot(kind), value)


def test_links_carry_the_organization_and_only_the_subject(routes, subtests):
    customer, order = uuid4(), uuid4()
    subject = {"customer_id": customer, "order_id": order}
    with subtests.test("href_args pick the subject values"):
        assert _reverse("crm_customer", ("customer_id",), subject) == f"/o/{ORGANIZATION}/crm/customers/{customer}/"
        assert _reverse("crm_home", (), subject) == f"/o/{ORGANIZATION}/crm/"
        assert _reverse("", ("customer_id",), subject) == ""
    with subtests.test("a name outside the subject is refused"):
        with pytest.raises(ValueError):
            _reverse("crm_customer", ("person_id",), subject)
    with subtests.test("a route that needs more than the named values does not resolve"):
        with pytest.raises(NoReverseMatch):
            _reverse("crm_order", ("customer_id",), subject)
    contribution = SlotContribution("orders.action_slot", "crm.open", "crm", "Abrir", url_name="crm_order")
    with subtests.test("an action or a tab gets every subject value"):
        urls = _urls(slot("action", ("customer_id", "order_id")), contribution, None, subject)
        assert urls == (f"/o/{ORGANIZATION}/crm/customers/{customer}/orders/{order}/",)
        tab = SlotContribution("orders.tab_slot", "crm.home", "crm", "CRM", url_name="crm_home")
        with pytest.raises(NoReverseMatch):  # The route takes none of the subject: refused, never trimmed.
            _urls(slot("tab"), tab, None, {"customer_id": customer})
    with subtests.test("one link per highlight"):
        items = (Highlight("a", 1, href_name="crm_customer", href_args=("customer_id",)), Highlight("b", 2))
        assert _urls(slot("highlight"), contribution, items, subject) == (
            f"/o/{ORGANIZATION}/crm/customers/{customer}/",
            "",
        )


def render(kind, **values):
    with translation.override("pt-br"):
        return render_to_string(f"skeleton/web/slots/{kind}.html", values)


def contribution(kind, **fields):
    return SlotContribution(f"orders.{kind}_slot", f"crm.{kind}", "crm", fields.pop("label", HOSTILE), **fields)


def test_templates_escape_the_app_text_and_show_the_tone_in_text(subtests):
    with subtests.test("highlight"):
        highlight = Highlight(label=HOSTILE, value=HOSTILE, unit=HOSTILE, detail=HOSTILE, tone="warning")
        html = render("highlight", highlights=[{"highlight": highlight, "url": "/o/x/crm/"}])
        assert "<script>" not in html and html.count("&lt;script&gt;") == 4
        assert 'class="stat-grid"' in html and 'href="/o/x/crm/"' in html and "Atenção:" in html
        neutral = render("highlight", highlights=[{"highlight": Highlight(label="a", value="b"), "url": ""}])
        assert "<svg" not in neutral and "<a " not in neutral
    with subtests.test("notice"):
        notice = Notice(tone="danger", title=HOSTILE, text=HOSTILE)
        html = render("notice", items=[SlotItem(contribution("notice"), notice, ("",))])
        assert "<script>" not in html and 'class="message error"' in html and "Problema:" in html
    with subtests.test("panel frame"):
        html = render("panel", panels=[{"id": "slot-crm-panel", "label": HOSTILE, "html": SafeString("<p>ok</p>")}])
        assert '<section class="card" aria-labelledby="slot-crm-panel">' in html and 'id="slot-crm-panel"' in html
        assert "<script>" not in html and "<p>ok</p>" in html
    with subtests.test("action: get is a link, post a form with CSRF, False a disabled button"):
        items = [
            SlotItem(contribution("action", label="Abrir", url_name="crm:a"), None, ("/a/",)),
            SlotItem(contribution("action", label="Enviar", url_name="crm:b", method="post"), True, ("/b/",)),
            SlotItem(contribution("action", label=HOSTILE, url_name="crm:c"), False, ("/c/",)),
        ]
        html = render("action", items=items, csrf_token="token-value")
        assert '<a class="btn btn-secondary" href="/a/"><svg ' in html and "</svg>Abrir</a>" in html.replace("\n", "")
        assert '<form method="post" action="/b/">' in html and 'value="token-value"' in html
        assert (
            "disabled><svg " in html and "</svg>&lt;script&gt;" in html.replace("\n", "") and 'href="/c/"' not in html
        )
    with subtests.test("tab"):
        items = [
            SlotItem(contribution("tab", label="Histórico", url_name="crm:h"), None, ("/h/",)),
            SlotItem(contribution("tab", label=HOSTILE, url_name="crm:x"), False, ("/x/",)),
        ]
        html = render("tab", items=items, current_path="/h/")
        assert '<a href="/h/" aria-current="page"><svg ' in html and "</svg>Histórico</a>" in html.replace("\n", "")
        assert 'class="link-tab-disabled"' in html and 'href="/x/"' not in html and "<script>" not in html
    with subtests.test("no inline style, handler or script in any slot template"):
        import re
        from pathlib import Path

        folder = Path(drawing.__file__).parent / "templates" / "skeleton" / "web" / "slots"
        for template in folder.glob("*.html"):
            text = template.read_text(encoding="utf-8")
            assert "style=" not in text and "<script" not in text and not re.search(r"\son[a-z]+=", text), template
