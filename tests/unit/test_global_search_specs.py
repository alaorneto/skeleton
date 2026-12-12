"""Global search without a database (#581, #1245): marked tables, search providers and the request."""

from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.http import QueryDict

from skeleton.records import search
from skeleton.system import search_providers as providers
from skeleton.system.registry import GlobalSearchPolicy
from skeleton.system.search_providers import ProviderHit, ProviderResults, SearchProvider


def fake_spec(key, *, label, order=None, search_fields=("title",)):
    return SimpleNamespace(
        label=label,
        search_fields=search_fields,
        global_search=GlobalSearchPolicy(order=order) if order is not None else None,
        model=SimpleNamespace(_meta=SimpleNamespace(label_lower=key, verbose_name_plural=key)),
    )


def test_searchable_specs_keep_marked_tables_in_order_then_label_then_key(monkeypatch):
    from skeleton.records import services

    specs = [
        fake_spec("app.unmarked", label="Aaa"),
        fake_spec("app.no_fields", label="Aab", order=1, search_fields=()),
        fake_spec("app.zeta", label="Zeta", order=10),
        fake_spec("app.later", label="Alfa", order=50),
        fake_spec("app.b", label="beta", order=10),
        fake_spec("app.a", label="Beta", order=10),
    ]
    monkeypatch.setattr(services, "readable_specs", lambda user: specs)
    keys = [spec.model._meta.label_lower for spec in search.searchable_specs(object())]
    assert keys == ["app.a", "app.b", "app.zeta", "app.later"]


def test_parse_request_accepts_only_q_and_limit_once(subtests):
    assert search.parse_request(QueryDict("q=contr")) == ("contr", 5)
    assert search.parse_request(QueryDict("q=%20contrato%20%20loc%20&limit=20")) == ("contrato loc", 20)
    for raw in (
        "q=contr&page=1",
        "q=contr&q=loc",
        "q=contr&limit=1&limit=2",
        "limit=5",
        "q=a",
        "q=",
        "q=contr&limit=abc",
    ):
        with subtests.test(raw=raw), pytest.raises(ValidationError):
            search.parse_request(QueryDict(raw))
    for value in ("0", "21", "-1"):
        with subtests.test(limit=value), pytest.raises(ValidationError):
            search.parse_request(QueryDict(f"q=contr&limit={value}"))
    with pytest.raises(ValidationError):
        search.parse_request(QueryDict("q=" + "x" * 201))


def test_limit_refuses_bool_strings_and_out_of_range(subtests):
    assert search._limit(1) == 1 and search._limit(20) == 20
    for value in (True, False, "5", 0, 21, 5.0, None):
        with subtests.test(value=value), pytest.raises(ValidationError):
            search._limit(value)


def test_global_search_declared_reads_only_the_registry(monkeypatch):
    from skeleton.system import registry
    from skeleton.testing.registries import isolated_search_providers

    monkeypatch.setattr(registry, "all_specs", lambda: [fake_spec("app.a", label="A")])
    assert search.global_search_declared() is True  # The core's own provider, "Pessoas", is registered.
    with isolated_search_providers(keep_existing=False):
        assert search.global_search_declared() is False
    monkeypatch.setattr(registry, "all_specs", lambda: [fake_spec("app.a", label="A", order=0)])
    assert search.global_search_declared() is True


# --- Search providers (#1245): the registry, check E070 and what the gateway accepts from an app. ---


def found_nothing(*, actor, term, limit):
    return ProviderResults(hits=())


def provider(name="example_notes.things", owner_app="example_notes", **changes):
    values = {"label": "Coisas", "search": found_nothing, **changes}
    return SearchProvider(name=name, owner_app=owner_app, **values)


def e070():
    from skeleton.system.checks.search_providers import search_provider_checks

    return [error.msg for error in search_provider_checks(None) if error.id == "skeleton.E070"]


@pytest.fixture
def registry_of_the_test():
    from skeleton.testing.registries import isolated_search_providers

    with isolated_search_providers(keep_existing=False):
        yield


def test_the_registered_providers_pass_the_check():
    """What the core and the installed apps register in ready() is valid."""
    assert e070() == []
    assert providers.get_search_provider("skeleton.people").owner_app == "skeleton"


def test_register_keeps_the_order_and_is_idempotent(registry_of_the_test):
    later, first, same_order = provider(order=200), provider("example_notes.a", order=5), provider("example_notes.b")
    for item in (later, first, same_order, provider("example_notes.c", order=200)):
        assert providers.register_search_provider(item) is item
    assert providers.register_search_provider(later) is later  # A second ready() changes nothing.
    assert providers.register_search_provider(provider(order=200)) is later  # An equal one is the same provider.
    names = [item.name for item in providers.search_providers()]
    assert names == ["example_notes.a", "example_notes.b", "example_notes.c", "example_notes.things"]
    assert providers.get_search_provider("example_notes.a") is first
    assert providers.get_search_provider("example_notes.none") is None
    assert e070() == []


def test_a_registration_that_does_not_fit_is_left_out_and_reported(registry_of_the_test, subtests):
    def positional(actor, term):
        return ProviderResults(hits=())

    cases = {
        "name without the owner": (provider("things"), "name must be '<owner_app>.<slug>'"),
        "name of another app": (provider("other_app.things"), "name must start with its owner_app"),
        "slug with other characters": (provider("example_notes.Things-1"), "name must be '<owner_app>.<slug>'"),
        "name that is not text": (provider(None), "name must be '<owner_app>.<slug>'"),
        "search not callable": (provider(search="notes_by_code"), "search is not callable"),
        "search without the keywords": (provider(search=positional), "search must accept the keyword arguments"),
        "negative order": (provider(order=-1), "order must be an integer from 0 to 9999"),
        "order too large": (provider(order=10000), "order must be an integer from 0 to 9999"),
        "bool order": (provider(order=True), "order must be an integer from 0 to 9999"),
        "text order": (provider(order="5"), "order must be an integer from 0 to 9999"),
        "gate that is not text": (provider(table_key=None), "table_key must be text"),
    }
    for name, (invalid, problem) in cases.items():
        with subtests.test(name):
            providers._rejected.clear()
            providers.register_search_provider(invalid)  # Never raises: one app never stops the instance.
            assert providers.search_providers() == ()
            assert len(e070()) == 1 and problem in e070()[0]
    with subtests.test("another provider under a registered name"):
        providers._rejected.clear()
        first = providers.register_search_provider(provider())
        assert providers.register_search_provider(provider(label="Outras coisas")) is first
        assert providers.search_providers() == (first,)
        assert e070() == ["example_notes.things: another search provider is already registered under this name"]
        providers.register_search_provider(provider(label="Outras coisas"))  # Reported once.
        assert len(e070()) == 1


def test_the_check_reproves_what_the_registry_cannot_see(registry_of_the_test, monkeypatch, subtests):
    from skeleton.system import app_registry

    cases = {
        "owner app not installed": (provider("ghost_app.things", "ghost_app"), "is not an installed app"),
        "table without a TableSpec": (provider(table_key="example_notes.nothing"), "has no registered TableSpec"),
        "action that is not of tables": (provider(table_key="", action="explode"), "is not a table action"),
        "unknown capability": (provider(capability="things.rule"), "is not an organization capability"),
        "empty label": (provider(label="  "), "label is empty"),
        "core owner outside the core": (provider("skeleton.things", "skeleton"), "is reserved to the core"),
    }
    for name, (invalid, problem) in cases.items():
        with subtests.test(name):
            providers._registry.clear()
            providers.register_search_provider(invalid)
            assert providers.search_providers() == (invalid,)
            assert len(e070()) == 1 and problem in e070()[0] and invalid.name in e070()[0]
    with subtests.test("owner is a first-party library"):
        providers._registry.clear()
        providers.register_search_provider(provider())
        monkeypatch.setattr(app_registry, "is_library", lambda label: label == "example_notes")
        assert len(e070()) == 1 and "is a first-party library" in e070()[0]


def test_declared_counts_a_provider_and_its_gate(registry_of_the_test, monkeypatch):
    from skeleton.system import registry

    monkeypatch.setattr(registry, "all_specs", lambda: [fake_spec("app.a", label="A")])  # No marked table.
    assert search.global_search_declared() is False
    providers.register_search_provider(provider(table_key="example_notes.note"))
    providers.register_search_provider(provider("example_notes.managed", capability="members.view"))
    read = frozenset({("example_notes.note", "read")})
    assert search.global_search_declared() is True  # Nothing known about the person: any provider counts.
    assert search.global_search_declared(capabilities=frozenset(), table_permissions=frozenset()) is False
    assert search.global_search_declared(capabilities=frozenset(), table_permissions=read) is True
    assert search.global_search_declared(capabilities=frozenset({"members.view"}), table_permissions=frozenset())
    other_action = frozenset({("example_notes.note", "update")})
    assert search.global_search_declared(capabilities=frozenset(), table_permissions=other_action) is False


def test_parse_page_request_takes_the_group_and_the_csrf_token(subtests):
    assert search.parse_page_request(QueryDict("q=contr")) == ("contr", 5, None)
    assert search.parse_page_request(QueryDict("q=contr&csrfmiddlewaretoken=abc&group=")) == ("contr", 5, None)
    posted = QueryDict("q=%20contrato%20%20loc&limit=20&group=example_notes.codes&csrfmiddlewaretoken=abc")
    assert search.parse_page_request(posted) == ("contrato loc", 20, "example_notes.codes")
    for raw in ("q=contr&page=1", "q=contr&group=a&group=b", "q=c", "q=contr&limit=21", "q=contr&group=" + "x" * 101):
        with subtests.test(raw=raw[:40]), pytest.raises(ValidationError):
            search.parse_page_request(QueryDict(raw))
    with pytest.raises(ValidationError):  # The REST search still takes only q and limit.
        search.parse_request(QueryDict("q=contr&group=example_notes.codes"))


LOCAL = "/o/acme/notes/1/"


def group_of(results, *, term="s-1", limit=5):
    return search.provider_group(provider(), results, term=term, limit=limit)


def test_provider_group_keeps_what_the_app_found(subtests):
    with subtests.test("title, detail and address"):
        group = group_of(ProviderResults(hits=(ProviderHit(label="Contrato", url=LOCAL, detail="S-1"),)))
        assert group == search.Group(
            key="example_notes.things",
            label="Coisas",
            hits=(search.Hit(sysid=None, label="Contrato", url=LOCAL, detail="S-1"),),
            has_more=False,
        )
        assert group.table_key == "" and group.more_url == ""
    with subtests.test("nothing found, no group"):
        assert group_of(ProviderResults(hits=())) is None
    with subtests.test("what goes beyond the limit is cut"):
        many = tuple(ProviderHit(label=f"Nota {index}", url=f"/o/acme/notes/{index}/") for index in range(4))
        group = group_of(ProviderResults(hits=many), limit=2)
        assert [hit.label for hit in group.hits] == ["Nota 0", "Nota 1"] and group.has_more is True
        exact = group_of(ProviderResults(hits=many[:2]), limit=2)
        assert len(exact.hits) == 2 and exact.has_more is False
    with subtests.test("more_url only with has_more"):
        hits = (ProviderHit(label="Contrato", url=LOCAL),)
        assert (
            group_of(ProviderResults(hits=hits, has_more=True, more_url="/o/acme/notes/")).more_url == "/o/acme/notes/"
        )
        assert group_of(ProviderResults(hits=hits, more_url="/o/acme/notes/")).more_url == ""
    with subtests.test("one line of at most 200 characters"):
        long = ProviderHit(label="Linha 1\n  linha 2 " + "x" * 300, url=LOCAL, detail=("d" * 300))
        hit = group_of(ProviderResults(hits=(long,))).hits[0]
        assert hit.label.startswith("Linha 1 linha 2 x") and len(hit.label) == 200 and len(hit.detail) == 200
        assert (
            group_of(ProviderResults(hits=(ProviderHit(label="Contrato", url=LOCAL, detail=7),))).hits[0].detail == ""
        )
    for name, results in (
        ("a list", [ProviderHit(label="Contrato", url=LOCAL)]),
        ("a dict", {"hits": ()}),
        ("hits that are not ProviderHit", ProviderResults(hits=({"label": "Contrato", "url": LOCAL},))),
    ):
        with subtests.test("not the contract", shape=name), pytest.raises(TypeError):
            group_of(results)


def test_provider_group_discards_addresses_outside_the_origin_and_logs_only_the_count(caplog, subtests):
    import json
    import logging

    from skeleton.common.logging import SecurityJSONFormatter

    kept = ProviderHit(label="Fica", url=LOCAL)
    refused = (
        "https://evil.test/o/acme/",
        "http://evil.test/",
        "//evil.test/o/acme/",
        "javascript:alert(1)",
        "o/acme/notes/1/",
        "/\\evil.test",
        "/o/acme/\nnotes/",
        "",
        None,
        "/o/acme/notes/?q=Segredo%20Do%20Termo",  # The term never goes back into an address.
        "/o/acme/notes/?page=2&busca=segredo+do++termo",
    )
    for url in refused:
        with subtests.test(url=url):
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="skeleton.security"):
                hits = (ProviderHit(label="Some", url=url), kept)
                group = group_of(ProviderResults(hits=hits), term="segredo do termo")
            assert [hit.label for hit in group.hits] == ["Fica"]
            records = [record for record in caplog.records if getattr(record, "event", "") == search.DISCARDED_EVENT]
            payload = json.loads(SecurityJSONFormatter().format(records[0]))
            assert payload["reason_code"] == "example_notes.things" and payload["count"] == 1
            assert "segredo" not in json.dumps(payload).casefold() and "evil.test" not in json.dumps(payload)
    with subtests.test("another query string is fine"):
        group = group_of(
            ProviderResults(hits=(ProviderHit(label="Fica", url="/o/acme/notes/?page=2"),)), term="segredo"
        )
        assert group.hits[0].url == "/o/acme/notes/?page=2"
    with subtests.test("hit without a title"):
        for label in ("", "   ", None, 7):
            assert group_of(ProviderResults(hits=(ProviderHit(label=label, url=LOCAL),))) is None
    with subtests.test("more_url outside the origin"):
        hits = (kept,)
        for more_url in ("https://evil.test/", "//evil.test", "javascript:alert(1)", "/o/acme/notes/?q=segredo"):
            group = group_of(ProviderResults(hits=hits, has_more=True, more_url=more_url), term="segredo")
            assert group.has_more is True and group.more_url == ""
    with subtests.test("only invalid hits, no group"):
        assert group_of(ProviderResults(hits=(ProviderHit(label="Some", url="https://evil.test/"),))) is None


def test_the_search_post_is_a_read_for_a_restricted_organization(subtests):
    """Only ``POST /o/<org>/search/`` itself reads by POST (``READ_BY_POST_SEGMENTS``)."""
    from django.test import RequestFactory

    from skeleton.tenancy.middleware import _reads

    factory = RequestFactory()
    organization = "3f0c4a52-9a55-4d6c-8a4e-0d3b0f1a2b3c"
    assert _reads(factory.get(f"/o/{organization}/notes/")) is True
    assert _reads(factory.head(f"/o/{organization}/notes/")) is True
    assert _reads(factory.post(f"/o/{organization}/search/", {"q": "contr"})) is True
    for path in (
        f"/o/{organization}/notes/",
        f"/o/{organization}/search/extra/",
        f"/o/{organization}/records/example_notes.note/search/",
        f"/api/v1/o/{organization}/search/",
        "/search/",
    ):
        with subtests.test(path=path):
            assert _reads(factory.post(path, {"q": "contr"})) is False
    for method in ("put", "patch", "delete"):
        with subtests.test(method=method):
            assert _reads(getattr(factory, method)(f"/o/{organization}/search/")) is False
