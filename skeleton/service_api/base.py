"""Base class and decorators of the in-process service API (docs/service-api.md).

A service never opens a context: it runs inside the caller's ``tenant_context`` (or
``system_context`` for ``allow_system`` methods). ``service_method`` refuses an ``actor`` that
differs from ``current_context().actor``, so an app cannot act on behalf of someone else, and
translates internal exceptions into ``skeleton.service_api.errors``.
"""

import dataclasses
import functools
import inspect
import logging
import warnings
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, ClassVar, ParamSpec, TypeVar

from django.core.exceptions import ObjectDoesNotExist, PermissionDenied
from django.http import Http404
from django.utils.translation import gettext

from skeleton.tenancy.context import current_context

from .errors import Conflict, ContextRequired, Forbidden, InvalidInput, NotFound, ServiceError, Unavailable

P = ParamSpec("P")
R = TypeVar("R")

logger = logging.getLogger("skeleton.service_api")

SPEC_ATTRIBUTE = "__service_method__"
DEPRECATION_ATTRIBUTE = "__service_deprecation__"
_MAX_RESULT_DEPTH = 8


@dataclass(frozen=True, slots=True)
class ServiceMethodSpec:
    name: str
    read_only: bool
    allow_system: bool
    tenant: bool
    since: str
    # Callable by an external person in the portal (#531); every other method refuses that context.
    allow_external: bool = False


@dataclass(frozen=True, slots=True)
class Deprecation:
    since: str
    removal: str


@dataclass(frozen=True, slots=True)
class _Call:
    """One service method running now, and the service method that called it (#741)."""

    app_label: str | None
    allow_external: bool
    caller: "_Call | None"


# The chain of service methods of this execution context; set only by ``service_method``.
_running: ContextVar[_Call | None] = ContextVar("skeleton_service_call", default=None)


def portal_caller_app() -> str | None:
    """In the portal, the app whose ``allow_external`` method called the running service method (#741).

    ``None`` outside an external context, for a call that did not come from a service method (a
    view, a test, a script) and for a calling method that is not ``allow_external`` or belongs to
    no app. A core surface opened to the portal for the calling app's own resources (a sequence,
    an event type, a managed calendar) accepts the external context only when this names the
    owner. The value comes from the call chain kept by ``service_method``, never from an argument.
    """
    if not current_context().external:
        return None
    running = _running.get()
    caller = running.caller if running is not None else None
    if caller is None or not caller.allow_external or caller.app_label is None:
        return None
    return caller.app_label


class ServiceAPI:
    """Stateless base of a service class; consumers instantiate it without arguments.

    ``app_label`` names the provider application. When set, every method first requires the
    application to be installed and enabled (with its dependencies) in the organization and
    raises ``Unavailable`` otherwise. Core services leave it ``None``.
    """

    __slots__ = ()
    app_label: ClassVar[str | None] = None
    # Services that settle the organization's account stay usable while its access is limited (#395).
    access_exempt: ClassVar[bool] = False

    @classmethod
    def service_methods(cls) -> dict[str, ServiceMethodSpec]:
        result: dict[str, ServiceMethodSpec] = {}
        for name, member in inspect.getmembers(cls, callable):
            spec = getattr(member, SPEC_ATTRIBUTE, None)
            if isinstance(spec, ServiceMethodSpec):
                result[name] = spec
        return result

    @classmethod
    def deprecations(cls) -> dict[str, Deprecation]:
        result: dict[str, Deprecation] = {}
        for name, member in inspect.getmembers(cls, callable):
            deprecation = getattr(member, DEPRECATION_ATTRIBUTE, None)
            if isinstance(deprecation, Deprecation):
                result[name] = deprecation
        return result


def _validate_signature(function: Callable[..., Any]) -> None:
    parameters = list(inspect.signature(function).parameters.values())
    if not parameters or parameters[0].name != "self":
        raise TypeError(f"{function.__qualname__}: service methods are instance methods.")
    for parameter in parameters[1:]:
        if parameter.kind is not inspect.Parameter.KEYWORD_ONLY:
            raise TypeError(f"{function.__qualname__}: service method arguments must be keyword-only.")
    if not any(parameter.name == "actor" for parameter in parameters[1:]):
        raise TypeError(f"{function.__qualname__}: service methods receive the explicit keyword 'actor'.")


def _check_caller(spec: ServiceMethodSpec, actor: object) -> None:
    context = current_context()
    if context.external and not spec.allow_external:
        raise Forbidden(gettext("Operação indisponível no portal."), code="external_not_allowed")
    if spec.tenant and context.organization_id is None:
        raise ContextRequired()
    if actor is None:
        if not (spec.allow_system and context.system):
            raise Forbidden(gettext("A operação exige um ator."), code="actor_mismatch")
        return
    if context.actor is None or getattr(actor, "pk", None) != context.actor:
        raise Forbidden(gettext("O ator não corresponde ao contexto da chamada."), code="actor_mismatch")


def _require_organization_access(spec: ServiceMethodSpec, service: type[ServiceAPI]) -> None:
    """The billing standing of the organization (#395): read only when restricted, apps closed when suspended.

    Infrastructure (``system_context``) is not limited; core reads stay available so the pages
    that settle the account still render.
    """
    from skeleton.common.entitlements import AccessLevel, limited_code, organization_access, writes_allowed

    context = current_context()
    if context.organization_id is None or context.system or service.access_exempt:
        return
    level = organization_access(context.organization_id)
    if writes_allowed(level):
        return
    if not spec.read_only or (level is AccessLevel.SUSPENDED and service.app_label is not None):
        raise Unavailable(code=limited_code(level))


def _require_provider(app_label: str) -> None:
    from skeleton.system.app_registry import get_app
    from skeleton.system.applications import require_application_enabled

    try:
        get_app(app_label)
        require_application_enabled(app_label)
    except (KeyError, PermissionDenied):
        raise Unavailable() from None


def _translate(exc: Exception) -> ServiceError | None:
    """The public error for an internal exception; ``None`` lets it propagate unchanged.

    The classification is shared with the REST and the forms (``internal_errors``, #325); only
    "not found" and "forbidden" are decided here, because each surface answers them its own way.
    """
    from .internal_errors import classify

    internal = classify(exc)
    if internal is not None:
        if internal.kind == "conflict":
            return Conflict(internal.code)
        if internal.kind == "invalid":
            return InvalidInput(internal.fields or {})
        return ContextRequired()
    if isinstance(exc, ObjectDoesNotExist | Http404):
        return NotFound()
    if isinstance(exc, PermissionDenied):  # ApplicationUnavailable included, as before.
        return Forbidden()
    return None


def require_boundary_value(value: object, *, where: str, depth: int = 0) -> None:
    """Accept only what the contract allows: primitives, text enums, tuples and frozen DTOs (#272).

    An allow-list, the same types ``assert_service_contract`` requires of the annotations: a
    generator over a queryset, a float or a plain object would otherwise cross the boundary, and a
    lazy value could read the database after the service context ended. ``bytes`` crosses since
    0.30.0 (#1356): immutable and already read, like ``str``; ``bytearray`` and ``memoryview`` do not.
    """
    import enum
    from datetime import date
    from decimal import Decimal
    from uuid import UUID

    if depth > _MAX_RESULT_DEPTH:
        raise TypeError(f"{where}: service result is nested too deeply.")
    if isinstance(value, enum.Enum):
        if not isinstance(value, str):
            raise TypeError(f"{where}: enums crossing the boundary must be text enums.")
        return
    if value is None or isinstance(value, bool | int | str | bytes | Decimal | date | UUID):
        return
    if isinstance(value, tuple):
        for item in value:
            require_boundary_value(item, where=where, depth=depth + 1)
        return
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        if not type(value).__dataclass_params__.frozen:  # type: ignore[attr-defined]
            raise TypeError(f"{where}: DTOs must be frozen dataclasses.")
        for field in dataclasses.fields(value):
            require_boundary_value(getattr(value, field.name), where=where, depth=depth + 1)
        return
    raise TypeError(f"{where}: service methods return DTOs, pages, tuples or primitives, not {type(value).__name__}.")


def _run_command[T](function: Callable[..., T], args: tuple[Any, ...], kwargs: dict[str, Any]) -> T:
    """Run a command inside a savepoint of the caller's transaction (#232).

    A command that raises leaves nothing it wrote, and the caller's transaction stays usable.
    Without an open transaction (unit tests with a fake context) the call runs as is: opening
    ``atomic`` there would start and commit a transaction, which a service never does.
    """
    from django.db import connections, transaction

    using = current_context().using
    if not connections[using].in_atomic_block:
        return function(*args, **kwargs)
    with transaction.atomic(using=using):
        return function(*args, **kwargs)


def service_method(
    *, read_only: bool, since: str, allow_system: bool = False, tenant: bool = True, allow_external: bool = False
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Mark a public service method and enforce the caller contract on every call.

    - ``actor`` (keyword) must be the actor of ``current_context()``; ``actor=None`` is accepted
      only with ``allow_system=True`` inside ``system_context``.
    - ``tenant=True`` (default) requires an organization in the context (``ContextRequired``).
    - ``read_only`` and ``since`` are contract metadata for checks and documentation.
    - ``allow_external=True`` lets an external person in the portal call it (#531); without it, an
      external context gets ``Forbidden("external_not_allowed")``. Such a method authorizes by the
      app's own link to the person (``ExternalAccessService().me``), never by ``authorized_queryset``.
    """
    if (
        type(read_only) is not bool
        or type(allow_system) is not bool
        or type(tenant) is not bool
        or type(allow_external) is not bool
    ):
        raise TypeError("service_method flags must be booleans.")
    if not isinstance(since, str) or not since:
        raise TypeError("service_method requires the version that introduced it (since=...).")

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        _validate_signature(function)
        spec = ServiceMethodSpec(
            name=function.__name__,
            read_only=read_only,
            allow_system=allow_system,
            tenant=tenant,
            since=since,
            allow_external=allow_external,
        )

        @functools.wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            if len(args) != 1 or not isinstance(args[0], ServiceAPI):
                raise TypeError(f"{function.__qualname__}: call it on a ServiceAPI with keyword arguments.")
            if "actor" not in kwargs:
                raise TypeError(f"{function.__qualname__}: the 'actor' keyword is required.")
            _check_caller(spec, kwargs["actor"])
            _require_organization_access(spec, type(args[0]))
            provider = type(args[0]).app_label
            call = _running.set(_Call(provider, spec.allow_external, _running.get()))
            try:
                if provider is not None:
                    _require_provider(provider)
                result = function(*args, **kwargs) if spec.read_only else _run_command(function, args, kwargs)
            except ServiceError:
                raise
            except Exception as exc:
                translated = _translate(exc)
                if translated is None:
                    raise
                raise translated from exc
            finally:
                _running.reset(call)
            require_boundary_value(result, where=function.__qualname__)
            return result

        setattr(wrapper, SPEC_ATTRIBUTE, spec)
        return wrapper

    return decorate


def deprecated(*, since: str, removal: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Keep a method for at least one minor version before the major that removes it."""
    if not since or not removal:
        raise TypeError("deprecated() requires since=... and removal=....")
    deprecation = Deprecation(since=since, removal=removal)

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        message = f"{function.__qualname__} is deprecated since {since} and will be removed in {removal}."

        @functools.wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            logger.warning(
                "service_api.deprecated_call",
                extra={"service_method": function.__qualname__, "since": since, "removal": removal},
            )
            warnings.warn(message, DeprecationWarning, stacklevel=2)
            return function(*args, **kwargs)

        setattr(wrapper, DEPRECATION_ATTRIBUTE, deprecation)
        return wrapper

    return decorate
