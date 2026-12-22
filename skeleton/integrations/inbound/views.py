"""``/hooks/<organization>/<app_label>/<code>/``: the provider's call to an app (#1203).

No session, no CSRF, no tenant chosen by the caller: the route names the organization and the
webhook, and everything else is refused with the same 404. In order: the declared and registered
webhook (404), the body size, 256 KB or what the app registered (413), the rate per webhook of the organization and per client
address (429), the organization and the enabled app (404, inside ``system_context`` of that
organization), the verifier (401, nothing written), the idempotency by the provider's event id
(200, no new job) and, at last, the encrypted record and the app's job (200).
"""

from __future__ import annotations

import base64
import hashlib
import logging
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

logger = logging.getLogger("skeleton.integrations.inbound")
REASON = "inbound_webhook:received"
DEFAULT_RATE_PER_MINUTE = 120


def _not_found():
    return JsonResponse({"code": "not_found"}, status=404)


def _rate_limited(organization_id, app_label, code, request) -> bool:
    from skeleton.common.client_ip import client_ip
    from skeleton.common.ratelimit import hit

    limit = int(getattr(settings, "SKELETON_INBOUND_WEBHOOK_RATE_PER_MINUTE", DEFAULT_RATE_PER_MINUTE))
    keys = (f"inbound:{organization_id}:{app_label}:{code}", f"inbound:ip:{client_ip(request)}")
    return any(not hit(key, limit=limit, window_s=60).allowed for key in keys)


def _declared(app_label: str, code: str):
    from skeleton.system.app_registry import get_app

    from .registry import get_registration

    try:
        manifest = get_app(app_label)
    except KeyError:
        return None
    if code not in {item.code for item in manifest.inbound_webhooks}:
        return None
    return get_registration(app_label, code)


def _enabled(app_label: str, organization_id: UUID) -> bool:
    from skeleton.system.applications import require_application_enabled
    from skeleton.tenancy.models import Organization

    if not Organization.objects.filter(pk=organization_id, is_active=True).exists():
        return False
    try:
        require_application_enabled(app_label)
    except PermissionDenied:
        return False
    return True


@csrf_exempt
@require_http_methods(["GET", "POST"])
def receive(request, organization_id: UUID, app_label: str, code: str):
    from skeleton.jobs.services import enqueue
    from skeleton.service_api.inbound_webhooks import InboundRejected, InboundRequest
    from skeleton.tenancy.context import system_context

    from .models import InboundDelivery

    registration = _declared(app_label, code)
    if registration is None:
        return _not_found()
    limit = registration.max_body_bytes
    try:
        length = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = limit + 1
    if length > limit:
        return JsonResponse({"code": "payload_too_large"}, status=413)
    if _rate_limited(organization_id, app_label, code, request):
        return JsonResponse({"code": "rate_limited"}, status=429)
    # Read from the stream: ``request.body`` refuses above DATA_UPLOAD_MAX_MEMORY_SIZE, and this
    # route has its own limit, which never reads more than one byte past it.
    body = request.read(limit + 1)
    if len(body) > limit:
        return JsonResponse({"code": "payload_too_large"}, status=413)
    inbound = InboundRequest(
        organization_id=organization_id,
        method=request.method,
        headers={name.lower(): value for name, value in request.headers.items() if name.lower() != "cookie"},
        query=request.GET.dict(),
        body=body,
        received_at=timezone.now(),
    )
    with system_context(reason=REASON, organization_id=organization_id):
        if not _enabled(app_label, organization_id):
            return _not_found()
        if request.method == "GET":
            challenge = getattr(registration.verifier, "challenge", None)
            answer = challenge(inbound) if callable(challenge) else None
            if not isinstance(answer, str):
                return _not_found()
            return HttpResponse(answer[:4096], content_type="text/plain; charset=utf-8")
        try:
            event = registration.verifier.verify(inbound)
        except InboundRejected as exc:
            logger.warning("inbound_webhook.rejected", extra={"app": app_label, "webhook": code, "code": exc.code})
            return JsonResponse({"code": "invalid_signature"}, status=401)
        event_id = str(getattr(event, "event_id", "") or "")[:200]
        if not event_id:
            logger.warning("inbound_webhook.rejected", extra={"app": app_label, "webhook": code, "code": "no_event_id"})
            return JsonResponse({"code": "invalid_signature"}, status=401)
        existing = InboundDelivery.objects.filter(app_label=app_label, code=code, provider_event_id=event_id)
        if existing.exists():
            return JsonResponse({"received": True, "duplicate": True})
        record = InboundDelivery(
            organization_id=organization_id,
            app_label=app_label,
            code=code,
            provider_event_id=event_id,
            event_type=str(getattr(event, "event_type", "") or "")[:100],
            content_type=(request.content_type or "")[:100],
            body=base64.b64encode(body).decode("ascii"),
            body_digest=hashlib.sha256(body).hexdigest(),
        )
        try:
            with transaction.atomic():
                record.save()
        except IntegrityError:
            if existing.exists():
                return JsonResponse({"received": True, "duplicate": True})
            raise
        enqueue(
            registration.handler_job,
            organization_id=organization_id,
            payload={"delivery_id": str(record.pk)},
            idempotency_key=f"inbound:{record.pk}",
        )
    return JsonResponse({"received": True})
