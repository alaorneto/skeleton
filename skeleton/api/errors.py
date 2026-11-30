import re
from contextlib import contextmanager

from django.utils.translation import gettext
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler as drf_exception_handler


class BoundaryError(APIException):
    def __init__(self, code, detail, status=400, fields=None):
        self.code = code
        self.status_code = status
        self.detail = {"code": code, "detail": detail}
        if fields:
            self.detail["fields"] = fields


def parse_revision(value, *, composite=False, allow_zero=False):
    if value is None:
        raise BoundaryError("revision_required", gettext("Envie If-Match com a revisão atual."), 428)
    if composite:
        pattern = r'"([1-9][0-9]{0,18})-([1-9][0-9]{0,18})"'
    elif allow_zero:
        pattern = r'"(0|[1-9][0-9]{0,18})"'
    else:
        pattern = r'"([1-9][0-9]{0,18})"'
    match = re.fullmatch(pattern, value)
    if not match:
        raise BoundaryError("invalid_revision", gettext("If-Match inválido."))
    revisions = tuple(int(item) for item in match.groups())
    return revisions if composite else revisions[0]


def require_revision(request, record):
    if parse_revision(request.headers.get("If-Match")) != record.revision:
        raise BoundaryError("revision_conflict", gettext("O registro foi alterado por outra operação."), 412)


def validation_conflict(error):
    """Kept for callers of the REST module; the rule lives in the shared classifier (#325)."""
    from skeleton.service_api.internal_errors import is_unique_conflict

    return is_unique_conflict(error)


def service_error_response(exc):
    """Map a public service API error to the REST boundary; ``ContextRequired`` stays a 500."""
    from skeleton.service_api import errors

    if isinstance(exc, errors.NotFound | errors.Unavailable):
        # Unavailable is neutral on purpose: a disabled integration looks like a missing route.
        return BoundaryError("not_found", "Not found.", 404)
    if isinstance(exc, errors.Forbidden):
        return BoundaryError("permission_denied", exc.detail, 403)
    if isinstance(exc, errors.InvalidInput):
        return BoundaryError(
            "validation_error", exc.detail, 400, {field: list(items) for field, items in exc.errors.items()}
        )
    if isinstance(exc, errors.Conflict):
        return BoundaryError(exc.code, exc.detail, 409)
    return None


@contextmanager
def if_match_precondition():
    """Core resources that take If-Match answer a stale revision with 412, as the gateway does.

    Service errors otherwise keep the published mapping (``Conflict`` → 409).
    """
    from skeleton.service_api import errors

    try:
        yield
    except errors.Conflict as exc:
        if exc.code != "stale_revision":
            raise
        raise BoundaryError("revision_conflict", gettext("O registro foi alterado por outra operação."), 412) from exc


def _internal_error_response(exc):
    """REST presentation of a classified internal exception (``internal_errors``, #325)."""
    from skeleton.service_api.internal_errors import classify

    internal = classify(exc)
    if internal is None or internal.kind == "context":
        return None  # MissingTenantContext and unknown errors stay a 500.
    if internal.kind == "invalid":
        return BoundaryError("validation_error", gettext("Verifique os campos informados."), 400, internal.fields)
    if internal.code == "integrity_conflict" and internal.fields is not None:
        return BoundaryError("integrity_conflict", gettext("Verifique os campos informados."), 409, internal.fields)
    status, code, detail = {
        "stale_revision": (412, "revision_conflict", gettext("O registro foi alterado por outra operação.")),
        "live_references": (409, "live_references", gettext("Existem vínculos ativos com este registro.")),
        "record_sealed": (409, "record_sealed", gettext("O registro está selado e não pode mais ser alterado.")),
        "managed_by_app": (
            409,
            "managed_by_app",
            gettext("Oferecido por um aplicativo: só os membros do grupo mudam aqui."),
        ),
        "last_administrator": (
            409,
            "last_administrator",
            gettext("A organização precisa manter ao menos um administrador ativo."),
        ),
        "last_platform_administrator": (
            409,
            "last_platform_administrator",
            gettext("A plataforma precisa manter ao menos um administrador ativo."),
        ),
        "integrity_conflict": (409, "integrity_conflict", gettext("A operação conflita com os dados existentes.")),
    }[internal.code]
    return BoundaryError(code, detail, status)


def exception_handler(exc, context):
    from skeleton.common.exceptions import ApplicationUnavailable
    from skeleton.service_api.errors import ServiceError

    if isinstance(exc, ApplicationUnavailable):
        exc = BoundaryError("not_found", "Not found.", 404)
    if isinstance(exc, ServiceError):
        mapped = service_error_response(exc)
        if mapped is None:
            return None  # ContextRequired and unknown service errors are programming errors (500).
        exc = mapped
    exc = _internal_error_response(exc) or exc
    response = drf_exception_handler(exc, context)
    if response is not None and not isinstance(exc, BoundaryError):
        codes = {
            400: "invalid_request",
            403: "permission_denied",
            404: "not_found",
            405: "method_not_allowed",
            429: "rate_limited",
        }
        response.data = {
            "code": codes.get(response.status_code, "request_failed"),
            "detail": response.data.get("detail", gettext("A operação não pôde ser concluída.")),
        }
    return response
