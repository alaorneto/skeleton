"""SetupWizardService: read the organization's app-contributed setup wizard progress (#1106)."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.base_user import AbstractBaseUser

from .base import ServiceAPI, service_method
from .identity import _user


@dataclass(frozen=True, slots=True)
class SetupStepInfo:
    """One evaluated step of the organization setup wizard (#1106)."""

    code: str
    label: str
    description: str
    order: int
    number: int
    url_name: str
    owner_app: str
    done: bool
    current: bool
    unlocked: bool


@dataclass(frozen=True, slots=True)
class SetupProgressInfo:
    """Progress of the organization setup wizard across all effective apps (#1106)."""

    steps: tuple[SetupStepInfo, ...]
    total: int
    completed: int
    current_number: int
    current_code: str | None
    ready: bool


class SetupWizardService(ServiceAPI):
    """Read the organization's setup wizard progress over the effective apps (#1106)."""

    @service_method(read_only=True, since="0.18.0")
    def progress(self, *, actor: AbstractBaseUser) -> SetupProgressInfo:
        """Return the ordered setup steps and whether the organization is ready for use (#1106).

        Autorização: vínculo ativo do ator na organização atual. Apenas passos de apps efetivas
        entram no resultado, ordenados por ``(order, code)``; cada passo é avaliado no contexto
        do ator e da organização atual.
        Erros: Forbidden sem vínculo ativo; ContextRequired sem organização no contexto.
        Efeitos: nenhum.
        """
        from skeleton.access.policies import active_membership
        from skeleton.system.setup_wizard import setup_progress

        user = _user(actor)
        active_membership(user)
        state = setup_progress(user)
        return SetupProgressInfo(
            steps=tuple(
                SetupStepInfo(
                    code=item.code,
                    label=item.label,
                    description=item.description,
                    order=item.order,
                    number=item.number,
                    url_name=item.url_name,
                    owner_app=item.owner_app,
                    done=item.done,
                    current=item.current,
                    unlocked=item.unlocked,
                )
                for item in state.steps
            ),
            total=state.total,
            completed=state.completed,
            current_number=state.current_number,
            current_code=state.current_code,
            ready=state.ready,
        )
