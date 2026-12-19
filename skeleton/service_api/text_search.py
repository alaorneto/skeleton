"""Busca pública para apps. Não concede acesso (#1366, desde 0.34.0)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db.models import CharField, TextField

from skeleton.common.search_sql import TEXT_SEARCH_CORE_MINIMUM
from skeleton.common.text_match import Match, match_text, stem, trigrams
from skeleton.common.text_query import TextQuery, fold, parse_query

__all__ = [
    "TEXT_SEARCH_CORE_MINIMUM",
    "Match",
    "TextQuery",
    "fold",
    "match_text",
    "parse_query",
    "search_queryset",
    "stem",
    "trigrams",
]


def search_queryset(queryset: Any, *, fields: Iterable[str], term: str, config: str = "portuguese") -> Any:
    """Filtra e ordena um queryset já autorizado pela app. Nunca autoriza nem remove filtros.

    Recusa campos fora do contrato de leitura, sensíveis, relações e tipos não textuais.
    """
    from skeleton.system.registry import get_spec
    from skeleton.system.search import apply_search, filter_text

    model = queryset.model
    names = tuple(fields)
    try:
        spec = get_spec(model._meta.label_lower)
    except KeyError:
        raise ValidationError("A tabela não tem contrato de leitura.") from None
    if not names or isinstance(fields, str):
        raise ValidationError("Informe os campos da busca.")
    for name in names:
        try:
            field = model._meta.get_field(name)
        except (FieldDoesNotExist, TypeError):
            raise ValidationError("Campo de busca inválido.") from None
        if (
            name not in spec.read_fields
            or name in spec.sensitive_fields
            or field.is_relation
            or not field.concrete
            or not isinstance(field, (CharField, TextField))
        ):
            raise ValidationError("Use apenas campos textuais legíveis, sem relações ou dados sensíveis.")
    if config == "portuguese" and names == tuple(spec.search_fields):
        return apply_search(queryset, spec, term)
    return filter_text(queryset, names, parse_query(term, config=config), individual=config == "simple")
