"""SuiteService: the suites installed as one unit and the suite of an app (#1149)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from .applications import ApplicationState, _enabled, _manifest_for, _require_administrator, _state_of
from .base import ServiceAPI, service_method
from .errors import InvalidInput, NotFound
from .identity import _user


@dataclass(frozen=True, slots=True)
class SuiteMember:
    """One member of an installed suite, as the organization of the context sees it."""

    app_id: str
    app_label: str
    name: str
    version: str
    optional: bool
    enabled: bool


@dataclass(frozen=True, slots=True)
class SuiteInfo:
    """An installed suite: identity, version and members in the order of its manifest.

    ``active`` is true when every required member is enabled in the organization of the context
    (with its dependencies). Never carries a path, a digest or the publisher's key.
    """

    suite_id: str
    name: str
    description: str
    version: str
    members: tuple[SuiteMember, ...]
    active: bool


def _suite_info(suite: Any) -> SuiteInfo:
    from skeleton.system.app_registry import get_app, suite_member_labels

    labels = suite_member_labels(suite)
    optional = set(suite.optional)
    members = []
    for app_id in suite.members:
        label = labels.get(app_id)
        manifest = get_app(label) if label else None
        members.append(
            SuiteMember(
                app_id=app_id,
                app_label=label or "",
                name=manifest.label if manifest else app_id,
                version=manifest.version if manifest else "",
                optional=app_id in optional,
                enabled=bool(label) and _enabled(label),
            )
        )
    required = [member for member in members if not member.optional]
    return SuiteInfo(
        suite_id=suite.suite_id,
        name=suite.name,
        description=suite.description,
        version=suite.version,
        members=tuple(members),
        active=all(member.enabled for member in required),
    )


def _member(actor: Any) -> None:
    from skeleton.access.policies import active_membership

    active_membership(_user(actor))


class SuiteService(ServiceAPI):
    """The suites installed in the instance and whether they are active in the organization."""

    @service_method(read_only=True, since="0.20.0")
    def suites(self, *, actor: AbstractBaseUser) -> tuple[SuiteInfo, ...]:
        """Every installed suite, ordered by ``suite_id``.

        Autorização: vínculo ativo do ator na organização do contexto.
        Erros: Forbidden sem vínculo ativo; ContextRequired sem organização.
        Efeitos: nenhum.
        """
        from skeleton.system.app_registry import all_suites

        _member(actor)
        return tuple(_suite_info(suite) for suite in all_suites())

    @service_method(read_only=True, since="0.20.0")
    def suite(self, *, actor: AbstractBaseUser, suite_id: str) -> SuiteInfo:
        """One installed suite.

        Autorização: vínculo ativo do ator.
        Erros: InvalidInput para identificador vazio; NotFound para suíte não instalada.
        Efeitos: nenhum.
        """
        from skeleton.system.app_registry import get_suite

        _member(actor)
        if not isinstance(suite_id, str) or not suite_id:
            raise InvalidInput({"suite_id": [gettext("Informe o suite_id.")]})
        try:
            return _suite_info(get_suite(suite_id))
        except KeyError:
            raise NotFound() from None

    @service_method(read_only=True, since="0.20.0")
    def suite_of(self, *, actor: AbstractBaseUser, app_id: str) -> SuiteInfo | None:
        """The installed suite of an app (``app_id`` or ``app_label``), or None for a standalone app.

        Autorização: vínculo ativo do ator.
        Erros: InvalidInput para identificador vazio. App desconhecida responde ``None``.
        Efeitos: nenhum.
        """
        from skeleton.system.app_registry import suite_of

        _member(actor)
        manifest = _manifest_for(app_id)
        suite = suite_of(manifest.app_label) if manifest is not None else None
        return _suite_info(suite) if suite is not None else None


@dataclass(frozen=True, slots=True)
class SuiteActivation:
    """An installed suite as the organization administers it (#1150).

    ``enabled`` when every required member is enabled; ``available`` when every required member
    is available to the organization. ``members`` are the members' own states, required first;
    ``optional`` names the app labels the organization may switch on and off while the suite is
    on. ``expected_revision`` of ``configure`` is ``revision``.
    """

    suite_id: str
    name: str
    description: str
    version: str
    available: bool
    contract_required: bool
    enabled: bool
    revision: int
    members: tuple[ApplicationState, ...]
    optional: tuple[str, ...]
    complete: bool


def _activation(state: dict[str, Any]) -> SuiteActivation:
    return SuiteActivation(
        suite_id=state["suite_id"],
        name=state["name"],
        description=state["description"],
        version=state["version"],
        available=state["available"],
        contract_required=state["contract_required"],
        enabled=state["enabled"],
        revision=state["revision"],
        members=tuple(_state_of(member) for member in state["members"]),
        optional=tuple(member["app_label"] for member in state["members"] if member["optional"]),
        complete=state["complete"],
    )


def _visible_suite(state: dict[str, Any]) -> bool:
    """Suites the organization can choose, and suites on that the platform withdrew (to switch off)."""
    return bool(state["available"] or state["enabled"] or state["contract_required"])


class SuiteAdministrationService(ServiceAPI):
    """Activation of a suite as one unit by the app manager (surfaces of /o/<org>/apps/)."""

    @service_method(read_only=True, since="0.20.0")
    def suites(self, *, actor: AbstractBaseUser) -> tuple[SuiteActivation, ...]:
        """The suites the organization can choose from, with the state of each member.

        Autorização: capacidade ``apps.manage`` (gestor de apps ou administrador).
        Erros: NotFound para quem não tem ``apps.manage``.
        Efeitos: nenhum.
        """
        from skeleton.system.suites import suite_states

        _require_administrator(actor)
        return tuple(_activation(state) for state in suite_states() if _visible_suite(state))

    @service_method(read_only=True, since="0.20.0")
    def suite(self, *, actor: AbstractBaseUser, suite_id: str) -> SuiteActivation:
        """One suite the organization can choose.

        Autorização: capacidade ``apps.manage``.
        Erros: NotFound para suíte não instalada ou indisponível (e desligada) e para quem não tem
        ``apps.manage``.
        Efeitos: nenhum.
        """
        from skeleton.system.suites import suite_state

        _require_administrator(actor)
        try:
            state = suite_state(suite_id)
        except (KeyError, StopIteration):
            raise NotFound() from None
        if not _visible_suite(state):
            raise NotFound()
        return _activation(state)

    @service_method(read_only=False, since="0.20.0")
    def configure(
        self, *, actor: AbstractBaseUser, suite_id: str, enabled: bool, expected_revision: int
    ) -> SuiteActivation:
        """Switch the whole suite on or off in the organization, with CAS on ``revision``.

        Ligar ativa todos os membros obrigatórios na ordem das dependências; desligar desativa
        os opcionais e depois os obrigatórios. A configuração de cada membro é preservada.
        Autorização: capacidade ``apps.manage``.
        Erros: NotFound para suíte não instalada ou oculta; InvalidInput para suíte indisponível,
        incompleta, dependência fora da suíte desligada ou app de fora que depende de um membro
        (``app_unavailable``, ``suite_incomplete``); Conflict("stale_revision");
        Conflict("setting_locked") para a ativação de um membro travada pela plataforma.
        Efeitos: grava ``AppInstallation`` de cada membro (auditado, eventos ``app.enabled`` e
        ``app.disabled``) na transação do chamador.
        """
        from django.core.exceptions import ValidationError

        from skeleton.system.suites import configure_suite

        from .errors import Conflict
        from .organizations import is_setting_locked

        current = self.suite(actor=actor, suite_id=suite_id)
        if not current.available and (enabled is not False or not current.enabled):
            raise InvalidInput({"enabled": [gettext("Suíte indisponível para esta organização.")]})
        try:
            configure_suite(suite_id, user=actor, enabled=enabled, revision=expected_revision)
        except ValidationError as exc:
            if is_setting_locked(exc):
                raise Conflict("setting_locked") from None
            raise
        return self.suite(actor=actor, suite_id=suite_id)
