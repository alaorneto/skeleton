"""One page, one form (#1104): refuse templates with more than one POST form that draws fields.

Exceptions (GET filter/search forms, one-click row action POST forms with only hidden inputs)
are excluded automatically. Legacy multi-form templates of the core are listed below with their
reason so no new screen stacks multiple POST forms silently (just like ``test_page_width.py``).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = [ROOT / "skeleton", ROOT / "examples"]

POST_FORM = re.compile(r"<form\b[^>]*method=[\"']post[\"'][^>]*>(.*?)</form>", re.IGNORECASE | re.DOTALL)
FIELD_MARKER = re.compile(
    r"(?:form-fields\.html|form-field\.html|\{%\s*crispy\b|<textarea\b|<select\b|"
    r"<input\b(?![^>]*\btype=[\"'](?:hidden|submit|button)[\"']))",
    re.IGNORECASE,
)

# Existing multi-form templates of the core, each with the reason it stays in the list until split
# in its own issue (or because the flow is inherently one cohesive panel).
ALLOWED = {
    "skeleton/comments/templates/skeleton/comments/panel.html": "painel de comentários embutido: editar comentário existente e adicionar novo",
    "skeleton/contrib/calendar/templates/skeleton_calendar/calendar_detail.html": "detalhe da agenda: editar agenda e conceder compartilhamento (divisão em issue própria)",
    "skeleton/contrib/ledger/templates/skeleton_ledger/accounts.html": "plano de contas: edição de conta e criação de conta (divisão em issue própria)",
    "skeleton/contrib/ledger/templates/skeleton_ledger/home.html": "visão do livro contábil: criar livro e lançar (divisão em issue própria)",
    "skeleton/flows/templates/skeleton/flows/task.html": "execução de tarefa de fluxo: formulário da tarefa e decisão/comentário no mesmo fluxo",
    "skeleton/web/templates/skeleton/web/billing.html": "cobrança da organização: dados de cobrança e aplicação de voucher (divisão em issue própria)",
    "skeleton/web/templates/skeleton/web/platform/app_availability.html": "disponibilidade de app na plataforma: modo global e concessão por organização",
    "skeleton/web/templates/skeleton/web/platform/appearance/index.html": "aparência da instância: marca, envio de logo/ícone e seleção de tema (divisão em issue própria)",
    "skeleton/web/templates/skeleton/web/platform/billing.html": "cobrança da plataforma: provedores e vouchers em painéis legados (divisão em issue própria)",
    "skeleton/web/templates/skeleton/web/platform/instance.html": "configuração da instância: parâmetros e identidade (divisão em issue própria)",
    "skeleton/web/templates/skeleton/web/platform/notifications/type.html": "tipo de aviso da plataforma: canais padrão e textos por idioma",
    "skeleton/web/templates/skeleton/web/platform/organization.html": "detalhe de organização na plataforma: dados, administrador, limites e apps (divisão em issue própria)",
    "skeleton/web/templates/skeleton/web/platform/organization_billing.html": "cobrança de uma organização na plataforma: conta, assinatura e fatura manual",
    "skeleton/web/templates/skeleton/web/platform/packages.html": "pacotes da plataforma: criação de pacote e edição de preços (divisão em issue própria)",
    "skeleton/web/templates/skeleton/web/platform/updates/operation.html": "operação de atualização: aprovação/recuperação em etapas operacionais",
    "skeleton/web/templates/skeleton/web/platform/updates/publishers.html": "publicadores de apps: cadastro de publicador e token de fonte (divisão em issue própria)",
    "skeleton/web/templates/skeleton/web/platform/user.html": "detalhe de usuário na plataforma: dados da identidade e atribuição de papéis de plataforma",
}


def count_field_post_forms(html: str) -> int:
    """Count ``<form method="post">`` blocks that render editable user inputs."""
    return sum(1 for body in POST_FORM.findall(html) if FIELD_MARKER.search(body))


def _templates():
    for source in SOURCES:
        for path in sorted(source.rglob("*.html")):
            if "static" in path.parts:
                continue
            yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")


def test_every_template_has_at_most_one_post_field_form():
    problems = []
    for relative, text in _templates():
        if relative in ALLOWED:
            continue
        count = count_field_post_forms(text)
        if count > 1:
            problems.append(f"{relative}: {count} POST forms with fields")
    assert problems == []


def test_the_allowlist_has_no_stale_entries():
    multi = {relative for relative, text in _templates() if count_field_post_forms(text) > 1}
    assert set(ALLOWED) <= multi


def test_detector_refuses_two_post_field_forms_and_allows_exceptions():
    two_forms = (
        '<form method="post"><input type="text" name="a"><button>Salvar A</button></form>'
        '<form method="post"><select name="b"><option>1</option></select><button>Salvar B</button></form>'
    )
    assert count_field_post_forms(two_forms) == 2

    # GET filter + one POST field form + one-click hidden-only row action POST form: allowed (1).
    allowed = (
        '<form method="get"><input type="search" name="q"><button>Filtrar</button></form>'
        '<form method="post"><input type="text" name="title"><button>Salvar</button></form>'
        '<form method="post"><input type="hidden" name="revision" value="1"><button>Arquivar</button></form>'
    )
    assert count_field_post_forms(allowed) == 1
