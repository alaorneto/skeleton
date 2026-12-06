"""ApplicationService: availability and activation of apps, and the caller app's own configuration (#105)."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext

from .base import ServiceAPI, service_method
from .errors import Conflict, Forbidden, InvalidInput, Unavailable
from .errors import NotFound as NotFoundError
from .identity import _user

_SKIPPED_PREFIXES = ("skeleton.service_api", "skeleton.testing", "django.", "functools", "contextlib")


@dataclass(frozen=True, slots=True)
class ConfigurationValue:
    name: str
    value: str | int | bool


@dataclass(frozen=True, slots=True)
class AppConfiguration:
    """The organization's configuration of one app, with every declared field resolved to a value."""

    app_label: str
    values: tuple[ConfigurationValue, ...]

    def get(self, name: str) -> str | int | bool:
        for item in self.values:
            if item.name == name:
                return item.value
        raise KeyError(name)


def _manifest_for(app_id: str) -> Any:
    from skeleton.system.app_registry import all_apps

    if not isinstance(app_id, str) or not app_id:
        raise InvalidInput({"app_id": [gettext("Informe o app_id ou o app_label.")]})
    return next((item for item in all_apps() if app_id in (item.app_id, item.app_label)), None)


def calling_app_label() -> str | None:
    """The registered app whose module called the service, from the call stack.

    The first frame outside the service API, the test kit and Django decides. Only
    apps registered with a manifest qualify; core modules and scripts return None.
    """
    from skeleton.system.app_registry import registered_app_of_module

    frame = inspect.currentframe()
    try:
        frame = frame.f_back if frame else None
        while frame is not None:
            module = frame.f_globals.get("__name__", "")
            if not module.startswith(_SKIPPED_PREFIXES):
                label: str | None = registered_app_of_module(module)
                return label
            frame = frame.f_back
    finally:
        del frame
    return None


def require_owning_app(owner_app: str, message: str) -> None:
    """Only the registered app that owns a type may use it; a type without an owner belongs to nobody (#272).

    Comparing ``calling_app_label()`` with ``owner_app or None`` let a caller that is not an
    app use a type without an owner, and left that type unusable by any app. This frame lives
    in ``skeleton.service_api``, so ``calling_app_label`` still finds the service's caller.
    """
    caller = calling_app_label()
    if not owner_app or caller is None or caller != owner_app:
        raise Forbidden(message)


def require_portal_owner(owner_app: str, message: str) -> None:
    """In the portal, only an ``allow_external`` method of the owning app reaches the surface (#741).

    Outside an external context nothing changes. Inside one, a call that did not come from an
    ``allow_external`` service method of an app is ``external_not_allowed`` (as before), and one
    from another app's method is refused like any other app (``Forbidden``). The owner comes from
    the call chain (``portal_caller_app``), never from an argument; the caller's module is still
    checked by ``require_owning_app``.
    """
    from skeleton.tenancy.context import current_context

    from .base import portal_caller_app

    if not current_context().external:
        return
    app = portal_caller_app()
    if app is None:
        raise Forbidden(gettext("Operação indisponível no portal."), code="external_not_allowed")
    if not owner_app or app != owner_app:
        raise Forbidden(message)


def _enabled(app_label: str) -> bool:
    from skeleton.system.applications import require_application_enabled

    try:
        require_application_enabled(app_label)
    except PermissionDenied:
        return False
    return True


class ApplicationService(ServiceAPI):
    """Whether an app can be used in the organization; configuration only for the app itself."""

    @service_method(read_only=True, since="0.1.0")
    def is_enabled(self, *, actor: AbstractBaseUser, app_id: str) -> bool:
        """Whether an app is installed, available to the organization and enabled, with its dependencies.

        Autorização: vínculo ativo do ator; não revela configuração.
        Erros: InvalidInput para identificador vazio. App desconhecida responde ``False``.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import active_membership

        active_membership(_user(actor))
        manifest = _manifest_for(app_id)
        return manifest is not None and _enabled(manifest.app_label)

    @service_method(read_only=True, since="0.1.0")
    def require_enabled(self, *, actor: AbstractBaseUser, app_id: str) -> None:
        """Raise the standard ``Unavailable`` unless the app can be used in the organization.

        Autorização: vínculo ativo do ator.
        Erros: Unavailable se a app não estiver instalada, disponível ou ativa (inclusive dependências).
        Efeitos: nenhum.
        """
        if not self.is_enabled(actor=actor, app_id=app_id):
            raise Unavailable()

    @service_method(read_only=True, since="0.1.0")
    def my_configuration(self, *, actor: AbstractBaseUser, app_label: str) -> AppConfiguration:
        """Return the organization's configuration of the calling app.

        Autorização: só a própria app: o módulo que chama precisa pertencer a ``app_label``.
        Uma app nunca lê a configuração de outra.
        Erros: Forbidden se a app chamadora for outra (ou não for uma app registrada);
        Unavailable se a app estiver desativada ou indisponível.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import active_membership
        from skeleton.system.applications import application_state

        active_membership(_user(actor))
        if calling_app_label() != app_label:
            raise Forbidden(gettext("Uma app só lê a própria configuração."))
        if not _enabled(app_label):
            raise Unavailable()
        state = application_state(app_label)
        values = tuple(ConfigurationValue(name, value) for name, value in sorted(state["configuration"].items()))
        return AppConfiguration(app_label=app_label, values=values)


@dataclass(frozen=True, slots=True)
class ApplicationState:
    """An installed app as the organization administers it."""

    app_label: str
    app_id: str
    label: str
    description: str
    version: str
    available: bool
    enabled: bool
    configuration: tuple[ConfigurationValue, ...]
    revision: int
    sysid: str | None
    # False when the stored configuration no longer fits the manifest (#251): the app stays closed.
    configuration_valid: bool = True
    # Offered by the platform but not contracted by the organization (billing, #404).
    contract_required: bool = False
    # ``enabled`` and configuration fields the platform locked (#701, since 0.6.0).
    locked_fields: tuple[str, ...] = ()
    # The installed suite the app belongs to (#1150, since 0.20.0); empty for a standalone app.
    suite_id: str = ""


def _state(app_label: str) -> ApplicationState:
    from skeleton.system.applications import application_state

    return _state_of(application_state(app_label))


def _state_of(state: dict[str, Any]) -> ApplicationState:
    from skeleton.system.app_registry import get_app, suite_of
    from skeleton.system.applications import platform_fields
    from skeleton.tenancy.setting_locks import locked_fields

    app_label = state["app_label"]
    suite = suite_of(app_label)
    return ApplicationState(
        app_label=state["app_label"],
        app_id=state["app_id"],
        label=state["label"],
        description=state["description"],
        version=state["version"],
        available=state["available"],
        enabled=state["enabled"],
        configuration=tuple(ConfigurationValue(name, value) for name, value in state["configuration"].items()),
        revision=state["revision"],
        sysid=state["sysid"],
        configuration_valid=state["configuration_valid"],
        contract_required=state["contract_required"],
        locked_fields=tuple(
            sorted(
                {*locked_fields(f"apps.{app_label}"), *(field.name for field in platform_fields(get_app(app_label)))}
            )
        ),
        suite_id=suite.suite_id if suite is not None else "",
    )


def _require_administrator(actor: Any) -> None:
    """The app manager (``apps.manage``) or the administrator; everyone else sees NotFound (#24)."""
    from skeleton.access.capabilities import APPS_MANAGE, capabilities_for

    if APPS_MANAGE not in capabilities_for(_user(actor)):
        raise NotFoundError()


def _require_application(app_label: str) -> None:
    """An installed app the organization may choose; a first-party library answers like a missing app (#792)."""
    from skeleton.system.app_registry import get_app

    try:
        manifest = get_app(app_label)
    except KeyError:
        raise NotFoundError() from None
    if manifest.library:
        raise NotFoundError()


def _visible(state: ApplicationState) -> bool:
    """Available apps, and enabled ones the platform withdrew (the organization may still close them)."""
    return state.available or state.enabled or state.contract_required


class ApplicationAdministrationService(ServiceAPI):
    """Activation and configuration of apps by the app manager (surfaces of /o/<org>/apps/)."""

    @service_method(read_only=True, since="0.1.0")
    def applications(self, *, actor: AbstractBaseUser) -> tuple[ApplicationState, ...]:
        """The apps the organization can choose from, with availability, activation and configuration.

        Lista as apps disponíveis para a organização e as ativas que a plataforma retirou
        (``available=False``, para que possam ser desativadas); as demais não aparecem.
        Autorização: capacidade ``apps.manage`` (gestor de apps ou administrador).
        Erros: NotFound para quem não tem ``apps.manage``.
        Efeitos: nenhum.
        """
        from skeleton.system.app_registry import all_apps

        _require_administrator(actor)
        # First-party libraries (#792) are never chosen: they follow the apps that use them.
        states = (_state(manifest.app_label) for manifest in all_apps() if not manifest.library)
        return tuple(state for state in states if _visible(state))

    @service_method(read_only=True, since="0.1.0")
    def application(self, *, actor: AbstractBaseUser, app_label: str) -> ApplicationState:
        """One app the organization can choose.

        Autorização: capacidade ``apps.manage``.
        Erros: NotFound para app não instalada ou indisponível (e não ativa), para uma biblioteca
        first-party (desde 0.7.0) e para quem não tem ``apps.manage``.
        Efeitos: nenhum.
        """
        _require_administrator(actor)
        _require_application(app_label)
        state = _state(app_label)
        if not _visible(state):
            raise NotFoundError()
        return state

    @service_method(read_only=False, since="0.1.0")
    def configure(
        self,
        *,
        actor: AbstractBaseUser,
        app_label: str,
        enabled: bool,
        configuration: tuple[tuple[str, str | int | bool], ...],
        expected_revision: int,
    ) -> ApplicationState:
        """Enable, disable or configure an app in the organization with CAS (virtual revision 0).

        Autorização: capacidade ``apps.manage``; a app precisa estar disponível para ativar ou
        configurar (indisponível, só a desativação de uma app ativa é aceita).
        Erros: NotFound para app não instalada ou biblioteca first-party (desde 0.7.0); InvalidInput
        para configuração, dependência ou
        app indisponível (``app_unavailable``); Conflict("stale_revision"); Conflict("setting_locked")
        para a ativação ou um campo travado pela plataforma (desde 0.6.0).
        Efeitos: grava ``AppInstallation`` (auditado) na transação do chamador.
        """
        from skeleton.system.applications import configure_application

        _require_administrator(actor)
        _require_application(app_label)
        current = _state(app_label)
        if not current.available and (enabled is not False or not current.enabled):
            raise InvalidInput({"enabled": ["Aplicativo indisponível para esta organização."]})
        values = dict(configuration) if isinstance(configuration, tuple) else configuration
        from django.core.exceptions import ValidationError

        from .organizations import is_setting_locked

        try:
            configure_application(
                app_label, user=actor, enabled=enabled, configuration=values, revision=expected_revision
            )
        except ValidationError as exc:
            if is_setting_locked(exc):
                raise Conflict("setting_locked") from None
            raise
        return _state(app_label)
