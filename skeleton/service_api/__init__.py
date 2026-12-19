"""In-process service API shared by applications (docs/service-api.md)."""

from .base import Deprecation, ServiceAPI, ServiceMethodSpec, deprecated, service_method
from .dto import MAX_OFFSET, MAX_PAGE_SIZE, Page, as_utc, as_uuid, paginate
from .errors import Conflict, ContextRequired, Forbidden, InvalidInput, NotFound, ServiceError, Unavailable
from .memo import REQUEST_MEMO_CORE_MINIMUM, request_memo
from .text_search import TEXT_SEARCH_CORE_MINIMUM, match_text, parse_query, search_queryset

__all__ = [
    "TEXT_SEARCH_CORE_MINIMUM",
    "match_text",
    "parse_query",
    "search_queryset",
    "MAX_OFFSET",
    "MAX_PAGE_SIZE",
    "REQUEST_MEMO_CORE_MINIMUM",
    "Conflict",
    "ContextRequired",
    "Deprecation",
    "Forbidden",
    "InvalidInput",
    "NotFound",
    "Page",
    "ServiceAPI",
    "ServiceError",
    "ServiceMethodSpec",
    "Unavailable",
    "as_utc",
    "as_uuid",
    "deprecated",
    "paginate",
    "request_memo",
    "service_method",
]
