"""The setup steps, the progress through them and the state stored in the instance SQLite (#929)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect
from django.utils.translation import gettext, gettext_lazy

from skeleton.instance import crypto
from skeleton.instance.writer import open_store
from skeleton.system.checks.encryption import KEYRINGS as _ENCRYPTION_KEYRINGS

from . import forms
from .mode import COMPLETED


@dataclass(frozen=True)
class Step:
    """One setup step: ``summary`` is its line on the overview, ``intro`` the paragraph atop it (#463)."""

    name: str
    label: str
    summary: str
    intro: str
    required: bool = True


@dataclass(frozen=True)
class Progress:
    """A step as the templates show it: position, state and texts."""

    name: str
    label: str
    summary: str
    required: bool
    done: bool
    number: int
    skipped: bool = False


STEPS = (
    Step(
        "instance",
        gettext_lazy("Instância"),
        gettext_lazy("Endereço pelo qual o sistema é acessado."),
        gettext_lazy(
            "Diga por qual endereço as pessoas vão acessar o sistema. As chaves secretas internas são geradas"
            " sozinhas nesta etapa e nunca são exibidas."
        ),
    ),
    Step(
        "database",
        gettext_lazy("Banco de dados"),
        gettext_lazy("Conexão com o PostgreSQL usada no dia a dia."),
        gettext_lazy(
            "Informe como o sistema se conecta ao PostgreSQL no dia a dia. Use a role de aplicação"
            " (skeleton_runtime): ela não pode ser superusuário nem dona das tabelas. O banco precisa ter sido"
            " preparado antes com deploy/postgres/bootstrap.sql."
        ),
    ),
    Step(
        "schema",
        gettext_lazy("Tabelas do banco"),
        gettext_lazy("Cria as tabelas, com a credencial dona do schema."),
        gettext_lazy(
            "Agora o setup cria as tabelas. Para isso ele precisa, só nesta tela, da role dona do schema"
            " (skeleton_owner). A senha é usada nesta requisição e não é gravada, não vai para o log nem para a"
            " sessão. Pode levar alguns minutos: não feche nem recarregue a página. Se a página expirar, é seguro"
            " enviar de novo."
        ),
    ),
    Step(
        "email",
        gettext_lazy("E-mail"),
        gettext_lazy("Servidor que envia convites e recuperação de senha."),
        gettext_lazy(
            "O sistema envia convites, recuperação de senha e notificações por e-mail. Uma mensagem de teste é"
            " enviada agora; a etapa só é salva se o servidor aceitar."
        ),
    ),
    Step(
        "storage",
        gettext_lazy("Cache e arquivos"),
        gettext_lazy("Redis e o lugar onde ficam os anexos."),
        gettext_lazy("Defina o cache compartilhado (Redis) e onde os arquivos anexados aos registros ficam guardados."),
    ),
    Step(
        "admin",
        gettext_lazy("Administrador e organização"),
        gettext_lazy("Primeira conta e primeira organização."),
        gettext_lazy(
            "Cria a primeira conta, com acesso total à administração da plataforma, e a primeira organização."
        ),
    ),
)
BY_NAME = {step.name: step for step in STEPS}
SESSION_KEY = "skeleton_setup"
SKIPPED = "skipped"
logger = logging.getLogger("skeleton.setup")
MAX_FAILURES = 5
FAILURE_WINDOW = 15 * 60
# Generated once by the instance step from the same single source of truth as skeleton.E026/E027:
# turning any feature on later never meets an instance without its keyring (#654, #913).
KEYRINGS = tuple(setting.lower() for setting, _ in _ENCRYPTION_KEYRINGS)


def _store():
    return open_store(settings.BASE_DIR)


def _state():
    store, _ = _store()
    return store.setup_state()


def cache_prefix_suggestion(allowed_hosts: str) -> str:
    """A cache prefix from the first allowed host (#675): ``app.example.com`` gives ``app-example-com``."""
    import re

    first = allowed_hosts.split(",")[0].strip().lstrip(".").lower()
    return re.sub(r"[^a-z0-9_-]+", "-", first).strip("-")[:50]


def _stored(key: str) -> str | None:
    store, key_path = _store()
    row = store.settings().get(key)
    if row is None:
        return None
    value, secret = row
    return crypto.decrypt(crypto.load_key(key_path), value) if secret else value


def _mark(step: str) -> None:
    store, _ = _store()
    store.put_setup_state(f"step:{step}", "done")


def _progress():
    state, strict = _state(), _strict()
    return [
        Progress(
            name=step.name,
            label=step.label,
            summary=step.summary,
            # Email may wait outside production; production refuses to start without it (#465).
            required=strict if step.name == "email" else step.required,
            # A skipped step counts as concluded for "Concluir", and is shown as "depois".
            done=state.get(f"step:{step.name}") in {"done", SKIPPED},
            number=number,
            skipped=state.get(f"step:{step.name}") == SKIPPED,
        )
        for number, step in enumerate(STEPS, 1)
    ]


def _strict() -> bool:
    """Whether the process starts with the production rules after the setup (#457, #463)."""
    return forms.production_target()


def _saved(request, name: str) -> None:
    messages.success(request, gettext("Etapa “%(label)s” salva.") % {"label": BY_NAME[name].label})


def _not_completed():
    if _state().get("status") == COMPLETED:
        raise Http404


def setup_page(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        _not_completed()
        if not request.session.get(SESSION_KEY):
            messages.warning(
                request,
                gettext(
                    "Sua sessão do setup expirou. Informe um token para continuar. O que já foi salvo continua"
                    " guardado."
                ),
            )
            return redirect("setup:start")
        return view(request, *args, **kwargs)

    return wrapper


# Steps that need others first; the remaining steps can be done in any order (#466).
PREREQUISITES = {"schema": ("database",), "admin": ("database", "schema")}


def _missing_prerequisite(step: str) -> str | None:
    state = _state()
    for name in PREREQUISITES.get(step, ()):
        if state.get(f"step:{name}") != "done":
            return name
    return None


def _go_to_prerequisite(request, step: str):
    """A redirect to the first step this one needs, with the reason; ``None`` when nothing is missing."""
    missing = _missing_prerequisite(step)
    if missing is None:
        return None
    messages.info(request, gettext("Conclua antes a etapa “%(label)s”.") % {"label": BY_NAME[missing].label})
    return redirect(f"setup:{missing}")
