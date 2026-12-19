"""Linguagem fechada da busca (#1359). Cada alternativa só restringe o conjunto autorizado."""

from __future__ import annotations

import re
from dataclasses import dataclass
from unicodedata import normalize

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

MIN_TERM = 2
MAX_TERM = 200
MAX_TERMS = 8
_TOKEN = re.compile(r'(-?)("[^"]*"?|[^"\s]+)')
_WORD = re.compile(r"[^\W_]+")
# tsearch_data/portuguese.stop do PostgreSQL 16. O vetor recebe o texto já sem acentos.
_STOP = frozenset(
    """
de a o que e do da em um para com uma os no se na por mais as dos como mas ao ele das seu sua ou quando
muito nos eu pelo pela isso ela entre depois sem mesmo aos seus quem nas me esse eles essa num nem suas
meu minha numa pelos elas qual lhe deles essas esses pelas este dele tu te vos lhes meus minhas teu tua
teus tuas nosso nossa nossos nossas dela delas esta estes estas aquele aquela aqueles aquelas isto aquilo
estou estamos estive esteve estivemos estiveram estava estavam estivera esteja estejamos estejam
estivesse estivessem estiver estivermos estiverem hei havemos houve houvemos houveram houvera haja
hajamos hajam houvesse houvessem houver houvermos houverem houverei houveremos houveria houveriam sou
somos era eram fui foi fomos foram fora seja sejamos sejam fosse fossem for formos forem serei seremos
seria seriam tenho tem temos tinha tinham tive teve tivemos tiveram tivera tenha tenhamos tenham tivesse
tivessem tiver tivermos tiverem terei teremos teria teriam
""".split()
)


@dataclass(frozen=True, slots=True)
class Term:
    text: str
    phrase: bool = False
    excluded: bool = False

    @property
    def literal(self) -> bool:
        return not self.phrase and any(c in self.text for c in "%_\\@")


@dataclass(frozen=True, slots=True)
class TextQuery:
    groups: tuple[tuple[Term, ...], ...]
    config: str
    text: str


def fold(value: str) -> str:
    return "".join(c for c in normalize("NFD", value.lower()) if not 0x300 <= ord(c) <= 0x36F)


def parse_query(term: str, *, config: str = "portuguese", minimum: int = MIN_TERM) -> TextQuery:
    """Espaço une, OU separa grupos. Um grupo sem palavra positiva nunca amplia o resultado."""
    if config not in ("portuguese", "simple"):
        raise ValueError("Configuração de busca inválida.")
    if not isinstance(term, str) or "\x00" in term or any(0xD800 <= ord(c) <= 0xDFFF for c in term):
        raise ValidationError({"q": gettext("Informe um texto.")})
    text = " ".join(normalize("NFC", term).split())
    if not minimum <= len(text) <= MAX_TERM:
        raise ValidationError({"q": gettext("Use de 2 a 200 caracteres.")})
    groups: list[list[Term]] = [[]]
    count = 0
    positive = False
    for minus, raw in _TOKEN.findall(text):
        if not minus and raw.upper() in {"OU", "OR"}:
            if groups[-1]:
                groups.append([])
            continue
        phrase = raw.startswith('"')
        value = fold(raw.strip('"').strip())
        if not value:
            continue
        count += 1
        if count > MAX_TERMS:
            raise ValidationError({"q": gettext("Use no máximo 8 termos.")})
        positive |= not minus
        item = Term(value, phrase, bool(minus))
        words = _WORD.findall(value)
        if not item.literal and (not words or (config == "portuguese" and all(w in _STOP for w in words))):
            continue
        groups[-1].append(item)
    if count and not positive:
        raise ValidationError({"q": gettext("Informe ao menos uma palavra a procurar.")})
    return TextQuery(tuple(tuple(g) for g in groups if any(not t.excluded for t in g)), config, text)
