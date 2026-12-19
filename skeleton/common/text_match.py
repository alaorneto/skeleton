"""Avaliação em memória e intervalos no texto original, sem produzir HTML (#1365)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import snowballstemmer

from .text_query import Term, TextQuery, fold

_WORD = re.compile(r"(?:[^\W_][\u0300-\u036f]*)+")


@dataclass(frozen=True, slots=True)
class Match:
    score: int
    positions: tuple[tuple[int, int, int], ...]  # campo, início, fim exclusivo


def stem(word: str) -> str:
    # O buffer mutável do Snowball não deve reter a última palavra de uma requisição.
    return str(snowballstemmer.stemmer("portuguese").stemWord(word))


def trigrams(word: str) -> tuple[str, ...]:
    padded = "  " + word + " "
    return tuple(padded[i : i + 3] for i in range(len(word) + 1))


def similar(term: str, word: str) -> bool:
    """word_similarity >= 0,6 em uma palavra (melhor intervalo contíguo de trigramas)."""
    wanted = set(trigrams(term))
    grams = trigrams(word)
    if 5 * len(wanted.intersection(grams)) < 3 * len(wanted):
        return False
    for start, gram in enumerate(grams):
        if gram not in wanted:
            continue
        seen: set[str] = set()
        hits = 0
        for i in range(start, len(grams)):
            if grams[i] not in seen:
                seen.add(grams[i])
                hits += grams[i] in wanted
                if 5 * hits >= 3 * (len(wanted) + len(seen) - hits):
                    return True
                if 3 * (len(seen) - hits) > 2 * len(wanted):
                    break
    return False


def swaps(value: str) -> tuple[str, ...]:
    """Uma inversão adjacente em palavra curta, que perde muitos trigramas."""
    if not 5 <= len(value) <= 8 or not value.isalpha():
        return ()
    return tuple(
        value[:i] + value[i + 1] + value[i] + value[i + 2 :] for i in range(len(value) - 1) if value[i] != value[i + 1]
    )


def quality(term: Term, word: str, config: str, radical: str) -> int:
    value = term.text
    if value == word:
        return 5
    if config == "portuguese" and stem(word) == radical:
        return 4
    if not term.phrase and word.startswith(value):
        return 3
    if not term.excluded and not term.phrase and len(value) >= 3:
        if value in word:
            return 2
        if similar(value, word) or word.startswith(swaps(value)):
            return 1
        if config == "simple" and len(value) == len(word) == 4 and value.isalpha() and word.isalpha():
            if (
                value[0] == word[0]
                and value[-1] == word[-1]
                and sum(a != b for a, b in zip(value, word, strict=True)) == 1
            ):
                return 1
    return 0


def _matches(term: Term, text: str, config: str, words: list[tuple[str, int, int]]) -> Iterable[tuple[int, int, int]]:
    if term.literal:
        # As posições do texto normalizado podem divergir após acentos decompostos.
        offsets = [i for i, char in enumerate(text) for _ in fold(char)]
        offsets.append(len(text))
        for hit in re.finditer(re.escape(term.text), fold(text)):
            yield 2, offsets[hit.start()], offsets[hit.end()]
        return
    parts = _WORD.findall(term.text)
    if not parts:
        return
    radicals = [stem(p) if config == "portuguese" else "" for p in parts]
    for i in range(len(words) - len(parts) + 1):
        best = 5
        for j, part in enumerate(parts):
            score = quality(Term(part, term.phrase, term.excluded), words[i + j][0], config, radicals[j])
            if not score:
                break
            best = min(best, score)
        else:
            yield best, words[i][1], words[i + len(parts) - 1][2]


def match_text(query: TextQuery, fields: Iterable[str] | Mapping[str, int], *, partial: bool = False) -> Match:
    """Campos em ordem de peso ou mapa texto → peso. partial realça apenas o trecho visível."""
    entries = (
        list(fields.items()) if isinstance(fields, Mapping) else [(s, max(1, 4 - i)) for i, s in enumerate(fields)]
    )
    tokens = [[(fold(m[0]), m.start(), m.end()) for m in _WORD.finditer(s)] for s, _ in entries]
    best = 0
    positions: set[tuple[int, int, int]] = set()
    for group in query.groups:
        total = 0
        spans = set()
        for term in group:
            if term.excluded and partial:
                continue
            score = 0
            for index, (text, weight) in enumerate(entries):
                for level, start, end in _matches(term, text, query.config, tokens[index]):
                    spans.add((index, start, end))
                    score = max(score, level * 100 + min(99, weight))
            if not partial and term.excluded == bool(score):
                break
            total += score
        else:
            best = max(best, total)
            positions.update(spans)
    return Match(best, tuple(sorted(positions)))
