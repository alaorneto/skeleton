"""The words a person reads for a table, its columns and one of its records.

One place for what the record pages, the history, the audit and the spreadsheets say (#1488), so
the same column never has two names. Pure presentation: a label never widens what a person reads.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import FieldDoesNotExist
from django.utils.text import capfirst
from django.utils.translation import gettext, gettext_lazy

# The access fields of SecuredRecord keep Django's default verbose names in the abstract model
# (changing them would touch every migration); the screens name them here (#945).
ACCESS_LABELS = {
    "owner": gettext_lazy("Responsável"),
    "visibility": gettext_lazy("Visibilidade"),
    "owning_group": gettext_lazy("Grupo responsável"),
}
# System columns in Portuguese (#1301): the model's verbose_name is the English column name, and
# renaming it would be a migration on every table.
SYSTEM_LABELS = {
    "sysid": gettext_lazy("Identificador"),
    "created_at": gettext_lazy("Criado em"),
    "updated_at": gettext_lazy("Atualizado em"),
    "revision": gettext_lazy("Versão"),
    "deleted_at": gettext_lazy("Removido em"),
    "created_by": gettext_lazy("Criado por"),
    "updated_by": gettext_lazy("Atualizado por"),
    "deleted_by": gettext_lazy("Removido por"),
}

# The columns of the core's own tables, in words (#174, #1488): the access forms and the audit. The
# other ones belong to the machinery (keys, digests, counters) and are read as "Dado interno".
CORE_LABELS = {
    "user": gettext_lazy("Pessoa"),
    "is_active": gettext_lazy("Ativo"),
    "code": gettext_lazy("Código"),
    "name": gettext_lazy("Nome"),
    "description": gettext_lazy("Descrição"),
    "email": gettext_lazy("E-mail"),
    "role": gettext_lazy("Papel"),
    "membership": gettext_lazy("Pessoa"),
    "group": gettext_lazy("Grupo"),
    "table": gettext_lazy("Tabela"),
    "action": gettext_lazy("Ação"),
    "record_sysid": gettext_lazy("Registro"),
    "managed_by_app": gettext_lazy("Cuidado pelo aplicativo"),
    "profile_id": gettext_lazy("Perfil de acesso"),
    "is_builtin": gettext_lazy("Papel do sistema"),
    "enabled": gettext_lazy("Ligado"),
    "is_enabled": gettext_lazy("Ligado"),
    "configuration": gettext_lazy("Configuração"),
    "app_label": gettext_lazy("Aplicativo"),
    "suite_id": gettext_lazy("Conjunto de aplicativos"),
    "brand_color": gettext_lazy("Cor da marca"),
    "business_hours": gettext_lazy("Horário de funcionamento"),
    "default_language": gettext_lazy("Idioma"),
    "default_timezone": gettext_lazy("Fuso horário"),
    "display_name": gettext_lazy("Nome para mostrar"),
    "holidays": gettext_lazy("Feriados"),
    "mfa_policy": gettext_lazy("Verificação em duas etapas"),
    "site_enabled": gettext_lazy("Endereço próprio"),
    "logo_key": gettext_lazy("Logo"),
    "icon_key": gettext_lazy("Ícone"),
    "domain": gettext_lazy("Domínio"),
    "admission": gettext_lazy("Entrada pelo domínio"),
    "allowed_email_domains": gettext_lazy("Domínios de e-mail aceitos"),
    "default_role": gettext_lazy("Papel de quem entra"),
    "request_default_role": gettext_lazy("Papel de quem pede para entrar"),
    "discoverable": gettext_lazy("Aparece na busca"),
    "domain_join_enabled": gettext_lazy("Entrada por domínio"),
    "join_links_enabled": gettext_lazy("Links de ingresso"),
    "join_requests_enabled": gettext_lazy("Pedidos para entrar"),
    "signup_via_link_enabled": gettext_lazy("Cadastro pelo link"),
    "jit_provisioning": gettext_lazy("Entrada pela conta da empresa"),
    "jit_requires_approval": gettext_lazy("Entrada pela conta da empresa pede aprovação"),
    "invitation_ttl_hours": gettext_lazy("Validade do convite (horas)"),
    "accepted_at": gettext_lazy("Aceito em"),
    "accepted_by": gettext_lazy("Aceito por"),
    "expires_at": gettext_lazy("Vale até"),
    "revoked_at": gettext_lazy("Revogado em"),
    "decided_at": gettext_lazy("Decidido em"),
    "decided_by": gettext_lazy("Decidido por"),
    "verified_at": gettext_lazy("Confirmado em"),
    "last_used_at": gettext_lazy("Usado em"),
    "last_seen_at": gettext_lazy("Visto em"),
    "completed_at": gettext_lazy("Concluído em"),
    "completed_by": gettext_lazy("Concluído por"),
    "sealed_at": gettext_lazy("Selado em"),
    "sealed_by": gettext_lazy("Selado por"),
    "published_at": gettext_lazy("Publicado em"),
    "disabled_at": gettext_lazy("Desligado em"),
    "starts_at": gettext_lazy("Começa em"),
    "ends_at": gettext_lazy("Termina em"),
    "due_at": gettext_lazy("Prazo"),
    "edited_at": gettext_lazy("Editado em"),
    "issued_at": gettext_lazy("Emitido em"),
    "paid_at": gettext_lazy("Pago em"),
    "rendered_at": gettext_lazy("Gerado em"),
    "sent_at": gettext_lazy("Enviado em"),
    "state": gettext_lazy("Situação"),
    "status": gettext_lazy("Situação"),
    "title": gettext_lazy("Título"),
    "label": gettext_lazy("Nome"),
    "message": gettext_lazy("Mensagem"),
    "body": gettext_lazy("Texto"),
    "body_markdown": gettext_lazy("Texto"),
    "text": gettext_lazy("Texto"),
    "subject": gettext_lazy("Assunto"),
    "comment": gettext_lazy("Comentário"),
    "note": gettext_lazy("Observação"),
    "number": gettext_lazy("Número"),
    "filename": gettext_lazy("Arquivo"),
    "size": gettext_lazy("Tamanho"),
    "content_type": gettext_lazy("Tipo de arquivo"),
    "url": gettext_lazy("Endereço"),
    "event_types": gettext_lazy("Eventos"),
    "max_uses": gettext_lazy("Limite de usos"),
    "uses": gettext_lazy("Usos"),
    "use_count": gettext_lazy("Usos"),
    "phone": gettext_lazy("Telefone"),
    "amount": gettext_lazy("Valor"),
    "total": gettext_lazy("Total"),
    "currency": gettext_lazy("Moeda"),
    "quantity": gettext_lazy("Quantidade"),
    "document": gettext_lazy("Conteúdo"),
    "published": gettext_lazy("Publicado"),
    "language": gettext_lazy("Idioma"),
    "mode": gettext_lazy("Modo"),
    "assignee": gettext_lazy("Responsável"),
    "substitute": gettext_lazy("Quem substitui"),
    "groups": gettext_lazy("Grupos"),
    "people": gettext_lazy("Pessoas"),
    "template": gettext_lazy("Modelo"),
    "requested_by": gettext_lazy("Pedido por"),
    "requester": gettext_lazy("Pedido por"),
    "is_default": gettext_lazy("Usado por padrão"),
    "page_size": gettext_lazy("Papel"),
    "orientation": gettext_lazy("Orientação"),
    "font_family": gettext_lazy("Fonte"),
    "font_size_pt": gettext_lazy("Tamanho da fonte"),
    "line_height": gettext_lazy("Entrelinha"),
    "header_markdown": gettext_lazy("Cabeçalho"),
    "footer_markdown": gettext_lazy("Rodapé"),
    "page_numbers": gettext_lazy("Numeração das páginas"),
    "page_number_format": gettext_lazy("Texto da numeração"),
    "page_count": gettext_lazy("Páginas"),
    "margin_top_mm": gettext_lazy("Margem superior"),
    "margin_bottom_mm": gettext_lazy("Margem inferior"),
    "margin_left_mm": gettext_lazy("Margem esquerda"),
    "margin_right_mm": gettext_lazy("Margem direita"),
    "logo_height_mm": gettext_lazy("Altura do logo"),
    "logo_position": gettext_lazy("Posição do logo"),
    "letterhead_key": gettext_lazy("Papel timbrado"),
    "letterhead_pages": gettext_lazy("Páginas com papel timbrado"),
    "legal_name": gettext_lazy("Razão social"),
    "tax_id": gettext_lazy("CPF ou CNPJ"),
    "billing_email": gettext_lazy("E-mail de cobrança"),
    "country": gettext_lazy("País"),
    "payment_method_label": gettext_lazy("Forma de pagamento"),
    "access_state": gettext_lazy("Situação do acesso"),
    "row_count": gettext_lazy("Linhas"),
    "error_count": gettext_lazy("Linhas com erro"),
    "created_count": gettext_lazy("Criados"),
    "updated_count": gettext_lazy("Alterados"),
}


def model_field(spec: Any, column: str) -> Any | None:
    """The concrete field of ``column``, given by its name or by its database attribute."""
    options = spec.model._meta
    try:
        return options.get_field(column)
    except FieldDoesNotExist:
        return next((item for item in options.concrete_fields if item.attname == column), None)


def field_label(spec: Any, column: str) -> str:
    """The label a person reads for a column: the form's, the core's, or the model's."""
    from skeleton.system.presentation import get_model_ui

    field = model_field(spec, column)
    if field is None:
        return column
    for section in get_model_ui(spec.model._meta.label_lower).form.sections:
        for item in section.fields:
            if item.name == field.name and item.label is not None:
                return str(item.label)
    known = ACCESS_LABELS.get(field.name) or SYSTEM_LABELS.get(field.name)
    core = spec.model._meta.app_label.startswith("sk_")
    if known is None and core:
        known = CORE_LABELS.get(field.name)
        if known is None and str(field.verbose_name) == field.name.replace("_", " "):
            known = gettext("Dado interno")
    return str(known) if known is not None else capfirst(str(field.verbose_name))


def table_label(spec: Any) -> str:
    """The name of the table, in the plural: "Fornecedores"."""
    return str(spec.label or capfirst(str(spec.model._meta.verbose_name_plural)))


def table_label_of(model_label: str) -> str:
    """The name of a table given by its key; the key itself when the table is unknown."""
    from skeleton.system.registry import get_spec

    try:
        return table_label(get_spec(model_label))
    except (KeyError, LookupError):
        return model_label


def record_noun(spec: Any) -> str:
    """What one record of the table is called: the model's ``verbose_name`` when it was declared.

    Without a declared name Django derives one from the class ("work order"), which nobody reads as
    a word of the product, so the pages say "registro".
    """
    options = spec.model._meta
    if "verbose_name" in options.original_attrs:
        name = str(options.verbose_name)
        return name if name[1:2].isupper() else name[:1].lower() + name[1:]  # "Contato", but "NF" stays.
    return gettext("registro")


def record_reference(spec: Any, record: Any) -> str:
    """The line under the name of a record: "Contato C-0012", or "" for a table without a code."""
    if "code" not in spec.read_fields or record_title_field(spec) == "code":
        return ""
    code = str(getattr(record, "code", "") or "")
    if not code:
        return ""
    noun = record_noun(spec) if "verbose_name" in spec.model._meta.original_attrs else field_label(spec, "code")
    return f"{capfirst(noun)} {code}"


def record_title_field(spec: Any) -> str | None:
    """The readable field that names a record, or ``None`` (the record is then known by its sysid)."""
    from skeleton.system.presentation import get_model_ui

    configured = get_model_ui(spec.model._meta.label_lower).list.title_field
    if configured:
        return configured
    return next(
        (
            name
            for name in ("title", "name", "code")
            if name in spec.read_fields and not spec.model._meta.get_field(name).is_relation
        ),
        None,
    )


def join_words(words: list[str]) -> str:
    """ "nome", "nome e preço", "nome, preço e cidade"."""
    if len(words) < 2:
        return "".join(words)
    return gettext("%(first)s e %(last)s") % {"first": ", ".join(words[:-1]), "last": words[-1]}
