"""The search of the help center (#1284): an inverted index in memory, built once per catalog.

Why in memory: the articles ship with the apps and never change while the process runs, so the
index is built from the catalog (``skeleton.system.help.help_catalog``) the first time it is
needed and reused. Each request only filters the hits by the articles the person may see.

How a query is answered:

1. The text is **folded**: accents removed (NFKD), lower case, split on anything that is not a
   letter or digit. "Fatura", "faturas" and "FATURA" become ``fatura``/``faturas``.
2. Every term of the query must match (AND); a term matches an indexed word equal to it or that
   starts with it, so a half-typed word still finds the article.
3. Each match adds the weight of the field where the word was found: title > keywords > summary >
   headings > body. An exact word counts more than a prefix. The best score comes first; ties keep
   the catalog order (category, then article order).

The query is never logged nor put in a URL: the views receive it by POST.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from threading import Lock
from typing import Any

WEIGHTS = {"title": 12, "keywords": 8, "summary": 4, "headings": 3, "body": 1}
EXACT_BONUS = 2
MAX_TERMS = 8
MAX_QUERY = 200
MIN_PREFIX = 2
_WORD = re.compile(r"[a-z0-9]+")
_MARKUP = re.compile(r"[`*_#>\[\]()!|~-]+")


def fold(text: str) -> str:
    """Lower case without accents: the form both the index and the query use."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def words(text: str) -> list[str]:
    return _WORD.findall(fold(_MARKUP.sub(" ", text)))


def query_terms(query: str) -> tuple[str, ...]:
    """The distinct terms of a query, in order, at most ``MAX_TERMS``; ``()`` for nothing searchable."""
    seen: list[str] = []
    for term in words(query[:MAX_QUERY]):
        if term not in seen:
            seen.append(term)
    return tuple(seen[:MAX_TERMS])


@dataclass(frozen=True)
class Hit:
    key: str
    score: int


class SearchIndex:
    """``word -> {article key: weight}`` with the sorted vocabulary for prefix lookups."""

    def __init__(self, articles: Any) -> None:
        from skeleton.common.markdown import headings

        postings: dict[str, dict[str, int]] = defaultdict(dict)
        self.order: dict[str, int] = {}
        for position, article in enumerate(articles):
            self.order[article.key] = position
            fields = {
                "title": article.title,
                "keywords": " ".join(article.keywords),
                "summary": article.summary,
                "headings": " ".join(item.text for item in headings(article.body)),
                "body": article.body,
            }
            for field, text in fields.items():
                for word in set(words(text)):
                    weights = postings[word]
                    weights[article.key] = max(weights.get(article.key, 0), WEIGHTS[field])
        self.postings = dict(postings)
        self.vocabulary = sorted(self.postings)

    def _term(self, term: str) -> dict[str, int]:
        """Each article's score for one term: the exact word, plus words starting with it."""
        scores: dict[str, int] = {}
        exact = self.postings.get(term)
        if exact:
            for key, weight in exact.items():
                scores[key] = weight * EXACT_BONUS
        if len(term) >= MIN_PREFIX:
            start = bisect_left(self.vocabulary, term)
            for word in self.vocabulary[start:]:
                if not word.startswith(term):
                    break
                if word == term:
                    continue
                for key, weight in self.postings[word].items():
                    scores[key] = max(scores.get(key, 0), weight)
        return scores

    def search(self, query: str, *, allowed: frozenset[str] | None = None, limit: int = 50) -> list[Hit]:
        terms = query_terms(query)
        if not terms:
            return []
        # Every term must match (AND): the first term's scores, narrowed and summed by the others.
        total = self._term(terms[0])
        for term in terms[1:]:
            if not total:
                break
            scores = self._term(term)
            total = {key: total[key] + score for key, score in scores.items() if key in total}
        hits = [Hit(key, score) for key, score in total.items() if allowed is None or key in allowed]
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
