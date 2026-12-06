"""SuiteService: the suites installed as one unit and the suite of an app (#1149)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.contrib.auth.base_user import AbstractBaseUser
from django.utils.translation import gettext

from .applications import _enabled, _manifest_for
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
