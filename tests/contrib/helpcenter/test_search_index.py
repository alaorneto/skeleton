"""The help center's search index (#1284): folding, AND of terms, prefixes and weights."""

from skeleton.contrib.helpcenter.search import SearchIndex, fold
from skeleton.system.help import HelpArticle


def article(key, title, *, keywords=(), summary="", body=""):
    app_label, slug = key.split("/")
    return HelpArticle(
        key=key,
        app_label=app_label,
        app_name=app_label,
        slug=slug,
        title=title,
        category="geral",
        summary=summary,
        keywords=tuple(keywords),
        audience="member",
        routes=(),
        order=0,
        body=body,
    )


ARTICLES = (
    article("billing/faturas", "Emitir faturas", keywords=("cobrança",), body="## Prazo\n\nA fatura vence em 10 dias."),
    article(
        "people/convites", "Convidar pessoas", summary="Envie convites por e-mail.", body="Uma fatura não é necessária."
    ),
    article("people/papeis", "Papéis e permissões", keywords=("acesso",), body="Defina quem administra."),
)


def test_folding_and_terms():
    assert fold("Cobrança ÁGIL") == "cobranca agil"
    index = SearchIndex(ARTICLES)
    assert index.search("!!!") == []
    assert index.search(" ".join(f"t{n}" for n in range(20))) == []


def test_common_operators_and_approximation():
    index = SearchIndex((article("billing/faturas", "Faturas e boletos", body="Segunda via"),))
    for query in ("faturamento", "fatur", "fatrua", '"segunda via"', "outra OU fatura", "atur"):
        assert [hit.key for hit in index.search(query)] == ["billing/faturas"]
    assert index.search("fatura -boleto") == []


def test_weights_prefixes_and_the_allowed_filter(subtests):
    index = SearchIndex(ARTICLES)
    with subtests.test("title before body"):
        assert [hit.key for hit in index.search("fatura")] == ["billing/faturas", "people/convites"]
    with subtests.test("accents and case do not matter"):
        assert [hit.key for hit in index.search("COBRANCA")] == ["billing/faturas"]
        assert [hit.key for hit in index.search("papeis")] == ["people/papeis"]
    with subtests.test("a half word finds the article"):
        assert [hit.key for hit in index.search("conv")] == ["people/convites"]
    with subtests.test("every term must match"):
        assert [hit.key for hit in index.search("fatura convites")] == ["people/convites"]
        assert index.search("fatura inexistente") == []
    with subtests.test("headings count"):
        assert [hit.key for hit in index.search("prazo")] == ["billing/faturas"]
    with subtests.test("only the allowed articles"):
        assert [hit.key for hit in index.search("fatura", allowed=frozenset({"people/convites"}))] == [
            "people/convites"
        ]
    with subtests.test("nothing searchable"):
        assert index.search("  ") == []
