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
    return str(known) if known is not None else capfirst(str(field.verbose_name))


def table_label(spec: Any) -> str:
    """The name of the table, in the plural: "Fornecedores"."""
    return str(spec.label or capfirst(str(spec.model._meta.verbose_name_plural)))


def record_noun(spec: Any) -> str:
    """What one record of the table is called: the model's ``verbose_name`` when it was declared.

    Without a declared name Django derives one from the class ("work order"), which nobody reads as
    a word of the product, so the pages say "registro".
    """
    options = spec.model._meta
    if "verbose_name" in options.original_attrs:
        return str(options.verbose_name)
    return gettext("registro")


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
