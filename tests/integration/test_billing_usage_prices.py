"""Usage terms of a price (#522, #1034): stored, validated by the package kind and frozen by the guard.

Runs on PostgreSQL with the runtime role.
"""

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction

from skeleton.billing import usage
from skeleton.tenancy.context import system_context

pytestmark = pytest.mark.usefixtures("skeleton_db")
M = "acme_reminders.messages"
TERMS = {M: {"included": 1000, "overage": "bill", "unit": 100, "unit_amount": 900, "hard_cap": 20000}}


@pytest.fixture
def meter(monkeypatch):
    monkeypatch.setattr(usage, "_meters", {})
    usage.register_usage_meter(M, label="Mensagens", unit_label="mensagem")


def test_usage_terms_are_stored_validated_and_never_change(meter):
    from skeleton.billing.models import Price, Product
    from skeleton.common.exceptions import ImmutableRecord

    with system_context(reason="test:billing-usage-terms"):
        plan = Product(code="pro", kind=Product.Kind.BASE_PLAN, name="Pro")
        plan.save()
        pack = Product(code="mensagens", kind=Product.Kind.ADDON, name="Mensagens extras")
        pack.save()
        price = Price(product=plan, currency="BRL", unit_amount=9900, usage=TERMS)
        price.save()
        assert Price.objects.get(pk=price.pk).usage == TERMS
        with pytest.raises(ValidationError) as error:
            Price(product=pack, currency="BRL", unit_amount=1000, usage=TERMS).save()
        assert "usage" in error.value.message_dict
        Price(product=pack, currency="BRL", unit_amount=1000, usage={M: {"included": 5000}}).save()
        price.usage = {M: {"included": 1}}
        with pytest.raises(ImmutableRecord):
            price.save()
        # The database guard refuses it too, whatever the ORM does.
        with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE skeleton.sk_billing_price SET usage = '{}'::jsonb WHERE sysid = %s",
                [price.pk],
            )
        price.refresh_from_db()
        price.is_active = False  # The offer still closes.
        price.save()
