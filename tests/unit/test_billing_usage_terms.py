"""Usage meters and the terms of a price (#522): registration, validation and the pure resolution."""

from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError

from skeleton.billing import quota, usage


@pytest.fixture
def meters(monkeypatch):
    """An isolated meter and metric registry with one meter of acme_reminders."""
    monkeypatch.setattr(usage, "_meters", {})
    from skeleton.common import limits

    monkeypatch.setattr(limits, "_metrics", {"members": limits.LimitMetric("members", lambda organization_id: 0)})
    usage.register_usage_meter("acme_reminders.messages", label="Mensagens", unit_label="mensagem")
    return usage


def test_meter_registration_refuses_bad_codes_duplicates_and_metrics(meters):
    for code in ("messages", "Acme.messages", "acme.", "acme.messages.extra", "", None):
        with pytest.raises(ValueError, match="Invalid usage meter"):
            usage.register_usage_meter(code, label="x", unit_label="x")
    usage.register_usage_meter("acme_reminders.messages", label="Mensagens", unit_label="mensagem")  # Same: no-op.
    with pytest.raises(ValueError, match="already registered"):
        usage.register_usage_meter("acme_reminders.messages", label="Outra", unit_label="mensagem")
    quota.register_quota_metric("acme_reminders.contacts", lambda organization_id: 0)
    with pytest.raises(ValueError, match="quota metric"):
        usage.register_usage_meter("acme_reminders.contacts", label="x", unit_label="x")
    with pytest.raises(ValueError, match="usage meter"):
        quota.register_quota_metric("acme_reminders.messages", lambda organization_id: 0)
    assert [meter.code for meter in usage.registered_usage_meters()] == ["acme_reminders.messages"]


def test_the_public_surface_re_exports_the_registry(meters):
    from skeleton.service_api import billing

    billing.register_usage_meter("acme_signatures.documents", label="Documentos", unit_label="documento")
    assert billing.registered_usage_meters() == (
        ("acme_reminders.messages", "Mensagens", "mensagem"),
        ("acme_signatures.documents", "Documentos", "documento"),
    )


@pytest.mark.parametrize(
    ("terms", "kind"),
    [
        ([], "base_plan"),
        ({"acme_reminders.unknown": {"included": 1}}, "base_plan"),
        ({"messages": {"included": 1}}, "base_plan"),
        ({"acme_reminders.messages": {"included": 1, "extra": 1}}, "base_plan"),
        ({"acme_reminders.messages": {"included": -1}}, "base_plan"),
        ({"acme_reminders.messages": {"included": 1.5}}, "base_plan"),
        ({"acme_reminders.messages": {"included": True}}, "base_plan"),
        ({"acme_reminders.messages": {"overage": "free"}}, "base_plan"),
        ({"acme_reminders.messages": {"overage": "bill"}}, "base_plan"),
        ({"acme_reminders.messages": {"overage": "bill", "unit": 100}}, "base_plan"),
        ({"acme_reminders.messages": {"overage": "bill", "unit": 0, "unit_amount": 9}}, "base_plan"),
        ({"acme_reminders.messages": {"unit": 100, "unit_amount": 9}}, "base_plan"),
        ({"acme_reminders.messages": {"hard_cap": 10}}, "base_plan"),
        (
            {
                "acme_reminders.messages": {
                    "included": 10,
                    "overage": "bill",
                    "unit": 1,
                    "unit_amount": 9,
                    "hard_cap": 5,
                }
            },
            "base_plan",
        ),
        ({"acme_reminders.messages": {"overage": "bill", "unit": 1, "unit_amount": 9}}, "addon"),
        ({"acme_reminders.messages": {"included": 10, "overage": "block"}}, "addon"),
        ({"acme_reminders.messages": {"included": 10, "hard_cap": 10}}, "addon"),
        # The kinds before #1034 never bill and never carry terms other than included.
        ({"acme_reminders.messages": {"overage": "bill", "unit": 1, "unit_amount": 9}}, "app"),
        ({"acme_reminders.messages": "1000"}, "base_plan"),
    ],
)
def test_invalid_terms_are_refused_on_the_usage_field(meters, terms, kind):
    with pytest.raises(ValidationError) as error:
        usage.validate_usage(terms, product_kind=kind)
    assert list(error.value.message_dict) == ["usage"]


def test_valid_terms_and_the_registered_meters_in_the_error(meters):
    usage.validate_usage({}, product_kind="addon")
    usage.validate_usage({"acme_reminders.messages": {"included": 1000}}, product_kind="addon")
    usage.validate_usage({"acme_reminders.messages": {"included": 0, "overage": "block"}}, product_kind="base_plan")
    usage.validate_usage(
        {
            "acme_reminders.messages": {
                "included": 1000,
                "overage": "bill",
                "unit": 100,
                "unit_amount": 900,
                "hard_cap": 1000,
            }
        },
        product_kind="base_plan",
    )
    with pytest.raises(ValidationError, match="acme_reminders.messages"):
        usage.validate_usage({"acme_other.items": {"included": 1}}, product_kind="addon")


def item(kind, terms, *, quantity=1):
    product = SimpleNamespace(kind=kind)
    return SimpleNamespace(price=SimpleNamespace(product=product, usage=terms), quantity=quantity)


BILL = {"overage": "bill", "unit": 100, "unit_amount": 900}
M = "acme_reminders.messages"


def test_resolution_sums_the_addons_and_takes_the_policy_of_the_base_package():
    plan = item("base_plan", {M: {"included": 1000, **BILL, "unit_amount": 500, "hard_cap": 50000}})
    addon = item("addon", {M: {"included": 500}})
    other = item("addon", {M: {"included": 200}})
    terms = usage.resolve_terms(M, [plan, addon, other])
    assert (terms.included, terms.overage, terms.unit_amount, terms.hard_cap, terms.limit) == (
        1700,
        "bill",
        500,
        50000,
        50000,
    )


def test_resolution_of_addons_alone_old_items_trials_and_unlimited():
    addon = item("addon", {M: {"included": 500}})
    assert (usage.resolve_terms(M, [addon]).overage, usage.resolve_terms(M, [addon]).limit) == ("block", 500)
    old_app = item("app", {M: {"included": 10, **BILL}})
    assert usage.resolve_terms(M, [old_app]).overage == "block"  # Only the base package bills (#1034).
    uncapped = item("base_plan", {M: {"included": 100, **BILL}})
    assert usage.resolve_terms(M, [uncapped]).limit is None  # Billed without a cap.
    for flags in ({"trialing": True}, {"cancel_scheduled": True}):
        trial = usage.resolve_terms(M, [uncapped], **flags)
        assert (trial.overage, trial.limit) == ("block", 100)
    unlimited = usage.resolve_terms(M, [item("base_plan", {"acme_other.items": {"included": 1}})])
    assert (unlimited.overage, unlimited.included, unlimited.limit) == ("unlimited", 0, None)
    assert usage.resolve_terms(M, []).overage == "unlimited"
