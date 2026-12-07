"""The placeholders of document texts (#1184): ``{campo}`` of a closed grammar, never a template.

The grammar is the one of notification texts (``skeleton.notifications.texts.parse``): ``{name}``
is a placeholder, ``{{`` and ``}}`` are literal braces, any other brace is an error, and there is
no attribute access, index or format spec. A value replaces its placeholder **as text**: every
ASCII punctuation sign of the value is escaped for Markdown before the text is rendered, so a
value never opens a link, a heading or an emphasis. The page placeholders exist only in the
header, the footer and the format of the page number, where they become the page counters of the
PDF.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from skeleton.notifications.texts import parse

__all__ = [
    "BODY_FIXED",
    "PAGE",
    "PAGE_MARK",
    "PAGES_MARK",
    "escape_markdown",
    "fill",
    "placeholders",
    "strip_marks",
    "validate_text",
]

# Filled by the core at each issue: the public name of the organization, the title and the number
# of the document and the date of issue.
BODY_FIXED = ("organizacao", "titulo", "numero", "data")
# The current page and the page count: counters of the PDF, only in the header and the footer.
PAGE = ("pagina", "paginas")
# Private-use characters that stand for the page counters between the Markdown and the HTML; a
# person cannot type them (strip_marks removes them from every text and value).
PAGE_MARK = ""
PAGES_MARK = ""
_MARKS = {"pagina": PAGE_MARK, "paginas": PAGES_MARK}
_PUNCTUATION = re.compile(r"([!-/:-@\[-`{-~])")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def strip_marks(text: str) -> str:
    """Remove the private marks of the page counters from ``text``."""
    return text.replace(PAGE_MARK, "").replace(PAGES_MARK, "")


def placeholders(text: str) -> frozenset[str]:
    return frozenset(segment.name for segment in parse(text) if segment.name)


def validate_text(text: str, *, allowed: Collection[str]) -> str:
    """Return ``text`` with normalized line breaks, or raise ``ValidationError`` with a ``code``.

    Codes: ``invalid_placeholder`` and ``unbalanced_brace`` (from the grammar) and
    ``unknown_placeholder`` for a well-formed placeholder outside ``allowed``.
    """
    if not isinstance(text, str):
        raise ValidationError(gettext("Informe um texto."), code="invalid")
    text = strip_marks(text.replace("\r\n", "\n").replace("\r", "\n"))
    if _CONTROL.search(text):
        raise ValidationError(gettext("O texto tem caracteres de controle."), code="control_char")
    unknown = sorted(placeholders(text) - set(allowed))
    if unknown:
        names = ", ".join("{" + name + "}" for name in unknown)
        raise ValidationError(
            gettext("Marcadores que este documento não tem: %(names)s.") % {"names": names},
            code="unknown_placeholder",
        )
    return text


def escape_markdown(value: Any) -> str:
    """The value as literal Markdown text: one line, every ASCII punctuation sign escaped."""
    text = strip_marks("" if value is None else str(value))
    text = _CONTROL.sub("", text.replace("\r\n", " ").replace("\r", " ").replace("\n", " "))
    return _PUNCTUATION.sub(r"\\\1", text)


def fill(text: str, values: Mapping[str, Any], *, page_counters: bool = False) -> str:
    """Markdown ``text`` with each placeholder replaced by its escaped value.

    With ``page_counters``, ``{pagina}`` and ``{paginas}`` become the private marks that the HTML
    turns into the counters. A placeholder without value becomes empty; validate first.
    """
    parts = []
    for segment in parse(strip_marks(text)):
        if not segment.name:
            parts.append(segment.text)
        elif page_counters and segment.name in _MARKS:
            parts.append(_MARKS[segment.name])
        else:
            parts.append(escape_markdown(values.get(segment.name)))
    return "".join(parts)
