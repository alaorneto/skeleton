"""Índice invertido por catálogo. A avaliação completa só lê candidatos visíveis."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from threading import Lock
from typing import Any

from django.core.exceptions import ValidationError

from skeleton.service_api.text_search import fold, match_text, parse_query, stem, trigrams

WEIGHTS = {"title": 12, "keywords": 8, "summary": 4, "headings": 3, "body": 1}
MAX_QUERY = 200
_WORD = re.compile(r"[^\W_]+")
_MARKUP = re.compile(r"[`*_#>\[\]()!|~-]+")


def words(text: str) -> list[str]:
    return _WORD.findall(fold(_MARKUP.sub(" ", text)))


@dataclass(frozen=True)
class Hit:
    key: str
    score: int


class SearchIndex:
    """Radicais, dois primeiros caracteres e trigramas apontam para chaves de artigo."""

    def __init__(self, articles: Any) -> None:
        from skeleton.common.markdown import headings

        self.documents: dict[str, dict[str, int]] = {}
        self.order: dict[str, int] = {}
        self.postings: dict[str, set[str]] = defaultdict(set)
        for position, article in enumerate(articles):
            self.order[article.key] = position
            fields = {
                "title": article.title,
                "keywords": " ".join(article.keywords),
                "summary": article.summary,
                "headings": " ".join(item.text for item in headings(article.body)),
                "body": article.body,
            }
            document: dict[str, int] = {}
            for field, text in fields.items():
                document.setdefault(text, WEIGHTS[field])
            self.documents[article.key] = document
            for word in set(words(" ".join(document))):
                for key in (":" + stem(word), word[:1], word[:2], *trigrams(word)):
                    self.postings[key].add(article.key)

    def _candidates(self, value: str) -> set[str]:
        tokens = words(value)
        if not tokens:
            return set(self.documents)
        word = tokens[0]
        keys = [":" + stem(word), word[:2]]
        # Todo fragmento de três letras e toda aproximação compartilham trigramas.
        if len(word) >= 3:
            keys.extend(trigrams(word))
        return set().union(*(self.postings.get(k, ()) for k in keys))

    def search(self, query: str, *, allowed: frozenset[str] | None = None, limit: int = 50) -> list[Hit]:
        try:
            parsed = parse_query(query)
        except ValidationError:
            return []
        candidates: set[str] = set()
        for group in parsed.groups:
            sets = [self._candidates(t.text) for t in group if not t.excluded]
            candidates.update(set.intersection(*sets))
        if allowed is not None:
            candidates.intersection_update(allowed)
        hits = []
        for key in candidates:
            score = match_text(parsed, self.documents[key]).score
            if score:
                hits.append(Hit(key, score))
        hits.sort(key=lambda hit: (-hit.score, self.order[hit.key]))
        return hits[:limit]


_lock = Lock()
_built: dict[str, Any] = {"catalog": None, "index": None}


def index_for(catalog: Any) -> SearchIndex:
    """The index of the full catalog object; rebuilt only when the catalog object changes."""
    with _lock:
        if _built["catalog"] is not catalog:
            _built["index"] = SearchIndex(catalog.articles)
            _built["catalog"] = catalog
        return _built["index"]
