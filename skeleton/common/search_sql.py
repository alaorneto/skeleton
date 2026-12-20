"""SQL of the full-text search (#91): the unaccent function, vectors and labels (#927).

Used both by the migration operation that installs the indexes and by ``skeleton.system.search``
at query time, so the DDL and the queries always agree. Columns come from model metadata only.
"""

from __future__ import annotations

from typing import Any

TEXT_SEARCH_CORE_MINIMUM = "0.34.0"
UNACCENT = "skeleton.immutable_unaccent"
CONFIG = "portuguese"
ACCENTED = "áàâãäåéèêëíìîïóòôõöúùûüçñýÿÁÀÂÃÄÅÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑÝ"
PLAIN = "aaaaaaeeeeiiiiooooouuuucnyyAAAAAAEEEEIIIIOOOOOUUUUCNY"


def unaccent_function_sql() -> str:
    """DDL of the immutable unaccent function (lower-cased, accents removed)."""
    return (
        f"CREATE OR REPLACE FUNCTION {UNACCENT}(value text) RETURNS text "
        "LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT "
        f"AS $$ SELECT translate(lower(value), '{ACCENTED}', '{PLAIN}') $$"
    )


def _column(model: Any, name: str, *, qualified: bool) -> str:
    column = model._meta.get_field(name).column
    if qualified:
        return f'"{model._meta.db_table}"."{column}"'
    return f'"{column}"'


def joined_sql(columns: list[str]) -> str:
    joined = " || ' ' || ".join(f"coalesce({column}, '')" for column in columns)
    return f"{UNACCENT}({joined})"


def fragment_sql(model: Any, fields: tuple[str, ...], *, qualified: bool = True) -> str:
    return joined_sql([_column(model, name, qualified=qualified) for name in fields])


def vector_sql(model: Any, fields: tuple[str, ...], *, qualified: bool = True) -> str:
    return f"to_tsvector('{CONFIG}'::regconfig, {fragment_sql(model, fields, qualified=qualified)})"


def label_sql(model: Any, name: str, *, qualified: bool = True) -> str:
    return f"{UNACCENT}({_column(model, name, qualified=qualified)})"


def escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def candidate_pattern(value: str, *, simple: bool) -> str | None:
    """Condição necessária e barata para texto latino sob RLS (#1361).

    O PostgreSQL 16 não antecipa @@, LIKE ou <% à política da linha. Para evitar
    vetorizar cada linha do tenant, descartamos antes palavras que não podem casar.
    Radical e prefixo preservam o início. Com similaridade >= 0,6 um termo com
    seis trigramas distintos precisa partilhar pelo menos um trigram interno
    (só três tocam as bordas). Para termos menores basta um par de letras.
    """
    from .text_match import stem, swaps, trigrams

    if not value.isascii() or not value.isalnum() or not 3 <= len(value) <= 32:
        return None
    if value.isdigit():
        return value
    if not value.isalpha():
        return None
    n = 3 if len(set(trigrams(value))) >= 6 else 2
    needles = {value[i : i + n] for i in range(len(value) - n + 1)}
    if not simple:
        needles.add(stem(value)[:n])
    for swap in swaps(value):
        if not any(needle in swap for needle in needles):
            needles.add(swap[:n])

    # A expressão só contém letras da geometria fixa abaixo e ASCII alfanumérico.
    def alternatives(letter: str) -> str:
        accents = "".join(a for a, b in zip(ACCENTED, PLAIN, strict=True) if b == letter)
        return f"[{letter}{accents}]" if accents else letter

    return "|".join("".join(map(alternatives, word)) for word in sorted(needles)) or None


def compile_search(
    columns: list[str], query: Any, *, individual: bool, fragments: bool, rank: bool, tenant: bool = False
) -> tuple[str, list[str]]:
    """SQL sobre colunas resolvidas pelo ORM. Só o compilador produz operadores (#1359).

    Os marcadores são substituídos em ordem de ocorrência, inclusive quando uma expressão
    aparece tanto na decisão de nível quanto no desempate. Os valores nunca entram no SQL.
    """
    import re

    from .text_match import swaps

    params: list[str] = []

    def bind(text: str) -> str:
        params.append(text)
        return f"@{len(params) - 1}@"

    config = {"simple": "simple", "portuguese": "portuguese"}[query.config]
    fields = [f"{UNACCENT}({c})" for c in columns]
    texts = fields if individual else [joined_sql(columns)]

    def vector(text: str, language: str = config) -> str:
        return f"to_tsvector('{language}'::regconfig, {text})"

    def tsquery(item: Any, *, exact: bool = False, language: str = config) -> str:
        fn = "phraseto_tsquery" if item.phrase else "plainto_tsquery"
        plain = f"{fn}('{language}'::regconfig, {bind(item.text)})"
        if item.phrase or exact:
            return plain
        # O PostgreSQL já tokenizou e escapou o texto. Só acrescentamos :* aos lexemas.
        return f"(replace(NULLIF(({plain})::text,''), ' & ', ':* & ') || ':*')::tsquery"

    def contains(text: str, value: str) -> str:
        return f"{text} LIKE {bind('%' + escape_like(value) + '%')} ESCAPE '\\'"

    def predicate(item: Any, text: str) -> str:
        value = item.text
        if item.literal:
            return contains(text, value) if fragments else "FALSE"
        lexical = f"{vector(text)} @@ {tsquery(item)}"
        if not fragments or item.phrase or item.excluded or len(value) < 3:
            return lexical
        options = [contains(text, value)]
        if config != "simple":
            options.append(lexical)
        if value.isalpha():
            options.append(f"{bind(value)} <%% {text}")
            # Uma troca adjacente em uma palavra curta pode perder quatro trigramas.
            for candidate in swaps(value):
                pattern = r"\m" + candidate
                options.append(f"{text} ~ {bind(pattern)}")
            if config == "simple" and len(value) == 4:
                # Um erro interno em nomes curtos (jaão → joão), com as extremidades fixas.
                options.extend(f"{text} ~ {bind(pattern)}" for pattern in short_patterns(value))
        return "(" + " OR ".join(options) + ")"

    def score(item: Any) -> str:
        exact = tsquery(item, exact=True, language="simple")
        stemmed = tsquery(item, exact=True)
        prefix = tsquery(item)
        per_field = []
        weighted = []
        for i, text in enumerate(fields):
            weight = "ABCD"[min(i, 3)]
            field_vector = vector(f"coalesce({text}, '')")
            weighted.append(f"setweight({field_vector},'{weight}')")
            value = item.text
            tests = [f"WHEN {vector(text, 'simple')} @@ {exact} THEN 5"]
            if config != "simple":
                tests.append(f"WHEN {vector(text)} @@ {stemmed} THEN 4")
            tests.append(f"WHEN {vector(text)} @@ {prefix} THEN 3")
            if fragments and (len(value) >= 3 or item.literal):
                tests.append(f"WHEN {contains(text, value)} THEN 2")
            if fragments and not item.phrase and value.isalpha() and len(value) >= 3:
                tests.append(f"WHEN {predicate(item, text)} THEN 1")
            bonus = max(1, 4 - i)
            per_field.append(f"(CASE {' '.join(tests)} ELSE 0 END * 100 + {bonus})")
        level = "GREATEST(1," + ", ".join(per_field) + ")"
        return f"({level} + coalesce(ts_rank({' || '.join(weighted)}, {prefix}, 32), 0))"

    def group_sql(group: Any) -> str:
        if not rank:
            return group_filter(group)
        total = "(" + " + ".join(score(t) for t in group if not t.excluded) + ")"
        if len(query.groups) == 1:
            return total
        # Uma alternativa incompleta não deve contribuir para a relevância.
        return f"(CASE WHEN {group_filter(group)} THEN {total} ELSE 0 END)"

    def group_filter(group: Any) -> str:
        parts = []
        for item in group:
            if tenant and not item.excluded and not item.phrase and fragments:
                pattern = candidate_pattern(item.text, simple=config == "simple")
                if pattern:
                    raw = " || ' ' || ".join(f"coalesce({column}, '')" for column in columns)
                    if item.text.isdigit():
                        parts.append(f"(strpos({raw}, {bind(pattern)}) > 0)")
                    else:
                        parts.append(f"(({raw}) ~* {bind(pattern)})")
            any_field = " OR ".join(predicate(item, text) for text in texts)
            parts.append(f"({any_field})" if not item.excluded else f"NOT COALESCE(({any_field}),FALSE)")
        return "(" + " AND ".join(parts) + ")"

    # No caminho somente léxico, um único @@ usa o vetor GIN histórico.
    lexical_only = not individual and all(
        not item.literal and (not fragments or item.phrase or item.excluded or len(item.text) < 3)
        for group in query.groups
        for item in group
    )
    if lexical_only and not rank:
        alternatives = []
        for group in query.groups:
            terms = [("!!" if item.excluded else "") + tsquery(item) for item in group]
            alternatives.append("(" + " && ".join(terms) + ")")
        sql = f"{vector(texts[0])} @@ (" + " || ".join(alternatives) + ")"
    else:
        groups = [group_sql(group) for group in query.groups]
        sql = "GREATEST(" + ", ".join(groups) + ")" if rank else "(" + " OR ".join(groups) + ")"
    values = []

    def replace(match: re.Match[str]) -> str:
        values.append(params[int(match[1])])
        return "%s"

    return re.sub(r"@(\d+)@", replace, sql), values


def short_patterns(word: str) -> tuple[str, str]:
    return (rf"\m{word[0]}[[:alpha:]]{word[2:]}\M", rf"\m{word[:2]}[[:alpha:]]{word[3]}\M")
