"""Linguagem comum, SQL parametrizado e realce escapado."""

import pytest
from django.core.exceptions import ValidationError
from django.template import Context, Template

from skeleton.common.search_sql import compile_search
from skeleton.common.text_match import match_text
from skeleton.common.text_query import Term, parse_query


def test_text_query_language_and_limits():
    parsed = parse_query('  CONTRÁTO   -"segunda via" OU acordo OR termo')
    assert parsed.groups == ((Term("contrato"), Term("segunda via", True, True)), (Term("acordo"),), (Term("termo"),))
    assert not parse_query("de um para").groups
    assert not parse_query("de OU -segredo").groups
    assert parse_query("de", config="simple").groups
    for bad in (None, "x", "\0a", "x" * 201, "-um -dois", "abc " * 9, "\ud800x"):
        with pytest.raises(ValidationError):
            parse_query(bad)


def test_text_query_sql_binds_searches():
    sql, params = compile_search(
        ['"title"'], parse_query("contrato x%_\\ | '"), individual=False, fragments=True, rank=False
    )
    assert "contrato" not in sql and "contrato" in params
    assert r"%x\%\_\\%" in params
    assert sql.count("%s") == len(params)
    sql, _ = compile_search(['"title"'], parse_query("ab"), individual=False, fragments=True, rank=False)
    assert "LIKE" not in sql
    sql, params = compile_search(
        ['"title"'], parse_query('contrato -locação OU "segunda via"'), individual=False, fragments=False, rank=False
    )
    assert sql.count("@@") == 1 and all(op in sql for op in ("&&", "!!", "||"))
    assert params == ["contrato", "locacao", "segunda via"]


def test_text_match_operators_order_and_positions():
    def score(q, text):
        return match_text(parse_query(q), [text]).score

    assert score("faturamento", "Faturas")
    assert score("fatrua", "Faturas")
    assert score("contr loca", "Contrato de locação")
    assert score("fatura -boleto", "Faturas e boletos") == 0
    assert score('"segunda via" OU nota', "Sua segunda via")
    assert not score('"segunda via"', "via segunda")
    assert not score('fatura -"segunda via"', "segunda via da fatura")
    assert score("fatura", "Fatura") > score("fatura", "Faturas") > score("fatura", "prefaturado")
    assert match_text(parse_query("jaão silv", config="simple"), ["João da Silva"]).score
    assert match_text(parse_query("acao"), ["Ação e ação"]).positions == ((0, 0, 4), (0, 7, 13))


def test_highlight_escapes_every_segment_and_marks_typos():
    template = Template("{% load skeleton_format %}{% highlight value term %}")
    rendered = template.render(Context({"value": "<script> & Fatura", "term": "fatur OU fatrua"}))
    assert rendered == '&lt;script&gt; &amp; <mark class="search-mark">Fatura</mark>'
    assert ">Contrato</mark>" in template.render(Context({"value": "Contrato", "term": "cntrato"}))

    assert ">a_b</mark>" in template.render(Context({"value": "a\u0301 a_b", "term": "a_b"}))
    names = Template("{% load skeleton_format %}{% highlight value term 'skeleton.people' %}")
    assert ">João</mark>" in names.render(Context({"value": "João da Silva", "term": "jaao"}))


def test_text_search_fragment_migration_is_recognized_without_importing():
    from skeleton.system.packaging.build import _uses_fragment_index

    assert _uses_fragment_index(b"from skeleton.common.migration_operations import InstallSearchFragmentIndex as Index")
    assert _uses_fragment_index(b"operations = [skeleton.common.migration_operations.InstallSearchFragmentIndex()]")
    assert not _uses_fragment_index(b"# InstallSearchFragmentIndex\noperations = []")


@pytest.mark.posix
def test_text_search_build_requires_core_with_fragment_migration(tmp_path):
    from pathlib import Path
    from shutil import copytree

    from skeleton.service_api import TEXT_SEARCH_CORE_MINIMUM
    from skeleton.system.packages import build_package, canonical_json, load_manifest, validate_package
    from skeleton.versioning import version_satisfies
    from tests.unit.release_helpers import private_key

    # Keep the real fragment migration but isolate its floor from public-link features (#1453).
    root = copytree(Path(__file__).resolve().parents[2] / "examples" / "notes", tmp_path / "notes")
    manifest = root / "manifest.json"
    source = load_manifest(manifest)
    source["runtime"].pop("public_links", None)
    source["runtime"].pop("requirements", None)  # And from what it asks of the instance (#1546).
    manifest.write_bytes(canonical_json(source))
    private, public = private_key(tmp_path / "publisher.pem")
    artifact = build_package(root, manifest, tmp_path / "notes.skapp", private)
    published = validate_package(artifact, {"skeleton-examples": public}).manifest
    required = published["compatibility"]["skeleton"]
    assert version_satisfies(TEXT_SEARCH_CORE_MINIMUM, required)
    assert not version_satisfies("0.33.0", required)
