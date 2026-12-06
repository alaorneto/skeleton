"""REST billing of the organization (/api/v1/o/<org>/billing/), over ``BillingService`` (#404).

``GET`` reads the standing, subscription, invoices, the organization's packages, the packages it
may choose and the estimate of the next invoice (``billing.view``); ``POST`` to an action changes
the packages or the subscription (``billing.manage``, #1040). Tokens never administer, so these
routes answer only sessions. The routes stay reachable while access is limited (the
``billing`` segment is exempt in the tenant middleware).
"""

from __future__ import annotations

from dataclasses import asdict
from uuid import UUID

from django.http import Http404
from django.utils.translation import gettext
from rest_framework.response import Response

from skeleton.api.errors import BoundaryError
from skeleton.api.openapi import (
    BOOLEAN,
    DATETIME,
    INTEGER,
    OBJECT,
    Operation,
    array,
    nullable,
    obj,
    string,
)
from skeleton.api.views import TenantAPI, request_fields

ACTIONS = frozenset(
    {
        "change-package",
        "add-addon",
        "remove-addon",
        "cancel",
        "resume",
        "voucher",
        "account",
        "checkout",
        "set-allowance",
        "set-overage-cap",
    }
)
PACKAGE = obj(
    {
        "code": string(),
        "kind": string(enum=["base", "addon"]),
        "name": string(),
        "description": string(),
        "apps": array(string()),
        "included_members": nullable(INTEGER),
        "included_storage_bytes": nullable(INTEGER),
        "currency": nullable(string()),
        "unit_amount": nullable(INTEGER),
        "extra_member_amount": nullable(INTEGER),
        "extra_storage_mb_micros": nullable(INTEGER),
        "effective_at": nullable(DATETIME),
        # The installed suites the package cites (#1142); their members are in ``apps``.
        "suites": array(string()),
    }
)
PACKAGES = obj(
    {
        "base": nullable(PACKAGE),
        "addons": array(PACKAGE),
        "scheduled_base": nullable(PACKAGE),
        "scheduled_for": nullable(DATETIME),
        "addon_ends": array({"type": "array", "prefixItems": [string(), DATETIME], "minItems": 2, "maxItems": 2}),
    }
)
INVOICE_PREVIEW = obj(
    {
        "issue_at": DATETIME,
        "currency": string(),
        "lines": array(obj({"kind": string(), "description": string(), "amount": INTEGER})),
        "subtotal": INTEGER,
        "discount": INTEGER,
        "tax": INTEGER,
        "total": INTEGER,
        "estimated": BOOLEAN,
    }
)
OVERVIEW = obj(
    {
        "access": OBJECT,
        "subscription": nullable(OBJECT),
        "invoices": array(OBJECT),
        "packages": PACKAGES,
        "offers": array(PACKAGE),
        "next_invoice": nullable(INVOICE_PREVIEW),
        "storage": OBJECT,
        "usage": array(OBJECT),
    }
)
METER = obj(
    {
        "metric": string(enum=["members", "storage"]),
        "used": INTEGER,
        "peak": INTEGER,
        "included_base": nullable(INTEGER),
        "included_addons": INTEGER,
        "contracted": INTEGER,
        "included_total": nullable(INTEGER),
        "excess": INTEGER,
        "excess_amount": INTEGER,
        "cap": nullable(INTEGER),
        "unit_amount": nullable(INTEGER),
        "contract_unit_amount": nullable(INTEGER),
        "contracted_quantity": INTEGER,
        "scheduled_quantity": nullable(INTEGER),
    }
)
CONSUMPTION = obj(
    {
        "billing": BOOLEAN,
        "currency": nullable(string()),
        "packages": PACKAGES,
        "monthly_total": nullable(INTEGER),
        "members": METER,
        "storage": METER,
        "period_end": nullable(DATETIME),
        "revision": nullable(INTEGER),
        "can_contract": BOOLEAN,
    }
)
ACTION_RESULT = obj(
    {"packages": PACKAGES, "subscription": nullable(OBJECT), "url": string(), "consumption": CONSUMPTION},
    required=(),
    closed=False,
)


def _jsonable(value):
    from datetime import datetime

    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _dto(value):
    return None if value is None else _jsonable(asdict(value))


def _uuid(data, name):
    try:
        return UUID(str(data.get(name)))
    except (TypeError, ValueError):
        raise BoundaryError("invalid_request", gettext("Identificador inválido."), 400) from None


class BillingAPI(TenantAPI):
    openapi = {
        "GET": Operation("Cobrança da organização", OVERVIEW, detail=False, capability="billing.view"),
    }

    def get(self, request, organization_id):
        from skeleton.service_api.billing import BillingService

        service = BillingService()
        actor = request.user
        return Response(
            {
                "access": _dto(service.access_state(actor=actor)),
                "subscription": _dto(service.subscription(actor=actor)),
                "invoices": [_dto(item) for item in service.list_invoices(actor=actor).items],
                "packages": _dto(service.current_packages(actor=actor)),
                "offers": [_dto(item) for item in service.packages(actor=actor)],
                "next_invoice": _dto(service.next_invoice(actor=actor)),
                "storage": _dto(service.storage_allowance(actor=actor)),
                # The contracted meters of the period (#525); unlimited ones are left out, as on the page.
                "usage": [_dto(item) for item in service.usage(actor=actor) if item.overage != "unlimited"],
            }
        )


class ConsumptionAPI(TenantAPI):
    """``GET /api/v1/o/<org>/billing/consumption/`` (#1087): the packages, members and storage against the allowance."""

    openapi = {
        "GET": Operation("Consumo da organização", CONSUMPTION, detail=False, capability="billing.view"),
    }

    def get(self, request, organization_id):
        from skeleton.service_api.billing import BillingService

        return Response(_dto(BillingService().consumption(actor=request.user)))


def _optional_int(data, name):
    value = data.get(name)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise BoundaryError("invalid_request", gettext("Informe um número inteiro."), 400)
    try:
        return int(value)
    except (TypeError, ValueError):
        raise BoundaryError("invalid_request", gettext("Informe um número inteiro."), 400) from None


class BillingActionAPI(TenantAPI):
    openapi_detail = "action"
    openapi = {
        "POST": Operation(
            "Ação de cobrança (trocar de pacote, contratar ou remover add-on, cancelar, retomar, voucher, dados, pagar)",
            ACTION_RESULT,
            detail=True,
            request=obj(
                {
                    "code": string(),
                    "terms_version": string(),
                    "invoice": string(),
                    "return_url": string(),
                    "legal_name": string(),
                    "billing_email": string(),
                    "tax_id": string(),
                    "country": string(),
                    "metric": string(enum=["members", "storage"]),
                    "quantity": INTEGER,
                    "expected_quantity": INTEGER,
                    "members": nullable(INTEGER),
                    "storage_mb": nullable(INTEGER),
                    "expected_revision": INTEGER,
                },
                required=(),
            ),
            capability="billing.manage",
        ),
    }

    def post(self, request, organization_id, action):
        from skeleton.service_api.billing import BillingService

        if action not in ACTIONS:
            raise Http404
        data = request_fields(request)
        service = BillingService()
        actor = request.user
        code = str(data.get("code", ""))
        if action == "change-package":
            packages = service.change_base_package(
                actor=actor, code=code, terms_version=str(data.get("terms_version", ""))
            )
            return Response({"packages": _dto(packages)})
        if action == "add-addon":
            packages = service.add_addon(actor=actor, code=code, terms_version=str(data.get("terms_version", "")))
            return Response({"packages": _dto(packages)})
        if action == "remove-addon":
            return Response({"packages": _dto(service.remove_addon(actor=actor, code=code))})
        if action == "set-allowance":
            quantity, expected = _optional_int(data, "quantity"), _optional_int(data, "expected_quantity")
            if quantity is None or expected is None:
                raise BoundaryError("invalid_request", gettext("Informe a quantidade e a quantidade atual."), 400)
            consumption = service.set_contracted_allowance(
                actor=actor, metric=str(data.get("metric", "")), quantity=quantity, expected_quantity=expected
            )
            return Response({"consumption": _dto(consumption)})
        if action == "set-overage-cap":
            revision = _optional_int(data, "expected_revision")
            if revision is None:
                raise BoundaryError("invalid_request", gettext("Informe a revisão."), 400)
            consumption = service.set_overage_cap(
                actor=actor,
                members=_optional_int(data, "members"),
                storage_mb=_optional_int(data, "storage_mb"),
                expected_revision=revision,
            )
            return Response({"consumption": _dto(consumption)})
        if action == "cancel":
            result = service.cancel(actor=actor)
        elif action == "resume":
            result = service.resume(actor=actor)
        elif action == "voucher":
            result = service.redeem_voucher(actor=actor, code=code)
        elif action == "account":
            service.update_account(
                actor=actor,
                legal_name=str(data.get("legal_name", "")),
                billing_email=str(data.get("billing_email", "")),
                tax_id=str(data.get("tax_id", "")),
                country=str(data.get("country", "")),
            )
            return Response(status=204)
        else:
            link = service.checkout(
                actor=actor, invoice_id=_uuid(data, "invoice"), return_url=str(data.get("return_url", ""))
            )
            return Response({"url": link.url})
        return Response({"subscription": _dto(result)})
