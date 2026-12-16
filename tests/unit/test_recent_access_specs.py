"""Recent accesses without a database (#1384): model shape, resolve contract, E070/E075 and sanitization."""

import json
import logging
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError

from skeleton.common.logging import SecurityJSONFormatter
from skeleton.records import search as record_search
from skeleton.system import recent_access
from skeleton.system import search_providers as providers
from skeleton.system.models import RecentAccess
from skeleton.system.search_providers import ProviderHit, ProviderResults, SearchProvider, SearchSignal
from skeleton.testing.registries import isolated_search_providers


def _found_nothing(*, actor, term, limit):
    return ProviderResults(hits=())


def _resolve_nothing(*, actor, refs):
    return {}


def _e070():
    from skeleton.system.checks.search_providers import search_provider_checks

    return [error.msg for error in search_provider_checks(None) if error.id == "skeleton.E070"]


def _e075():
    from skeleton.system.checks.search_providers import search_provider_checks

    return [error.msg for error in search_provider_checks(None) if error.id == "skeleton.E075"]


def test_recent_access_model_stores_no_label_detail_or_url():
    """The operational table stores only organization, user, concept, ref and timestamps."""
    field_names = {field.name for field in RecentAccess._meta.concrete_fields}
    assert field_names == {
        "sysid",
        "created_at",
        "updated_at",
        "organization",
        "user",
        "concept",
        "ref",
        "accessed_at",
        "cleared_at",
    }
    for forbidden in ("label", "title", "detail", "url", "href", "path"):
        assert forbidden not in field_names


def test_core_recent_signal_passes_e075_and_apps_cannot_use_wildcard():
    assert _e075() == []
    assert providers.get_search_signal(recent_access.SIGNAL_NAME) is not None
    with isolated_search_providers(keep_existing=False):
        providers.register_search_signal(
            SearchSignal(
                name="example_notes.all",
                owner_app="example_notes",
                concept="*",
                annotate=lambda *, actor, refs: {},
            )
        )
        assert providers.search_signals() == ()
        assert any("concept must be" in msg for msg in _e075())


def test_provider_resolve_validation_in_e070(subtests):
    def bad_sig(actor):
        return {}

    cases = {
        "resolve not callable": (
            SearchProvider(
                name="example_notes.r1",
                owner_app="example_notes",
                label="R1",
                search=_found_nothing,
                concept="example_notes.thing",
                resolve="not-callable",
            ),
            "resolve is not callable",
        ),
        "resolve wrong kwargs": (
            SearchProvider(
                name="example_notes.r2",
                owner_app="example_notes",
                label="R2",
                search=_found_nothing,
                concept="example_notes.thing",
                resolve=bad_sig,
            ),
            "resolve must accept the keyword arguments",
        ),
        "resolve without concept": (
            SearchProvider(
                name="example_notes.r3",
                owner_app="example_notes",
                label="R3",
                search=_found_nothing,
                resolve=_resolve_nothing,
            ),
            "resolve requires concept to be set",
        ),
    }
    for name, (invalid, problem) in cases.items():
        with subtests.test(name), isolated_search_providers(keep_existing=False):
            providers.register_search_provider(invalid)
            assert providers.search_providers() == ()
            assert len(_e070()) == 1 and problem in _e070()[0]


def test_sanitize_resolved_hits_drops_invalid_urls_and_unrequested_refs(caplog):
    r_ok, r_evil, r_empty, r_bad_type, r_extra = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    prov = SearchProvider(
        name="example_notes.patients",
        owner_app="example_notes",
        label="Pacientes",
        search=_found_nothing,
        concept="example_notes.patient",
        resolve=_resolve_nothing,
    )
    with caplog.at_level(logging.WARNING, logger="skeleton.security"):
        cleaned = record_search.sanitize_resolved_hits(
            prov,
            "example_notes.patient",
            {
                r_ok: ProviderHit(label="  Maria   Silva ", url="/o/x/patients/1/", detail="  CPF  ok  "),
                r_evil: ProviderHit(label="Secreto Externo", url="https://evil.test/o/x/"),
                r_empty: ProviderHit(label="   ", url="/o/x/patients/2/"),
                r_bad_type: {"label": "Dict", "url": "/o/x/3/"},
                r_extra: ProviderHit(label="Não pedido", url="/o/x/patients/9/"),
            },
            (r_ok, r_evil, r_empty, r_bad_type),
        )
    assert cleaned == {
        ("example_notes.patient", r_ok): (
            "example_notes.patients",
            "Pacientes",
            "Maria Silva",
            "/o/x/patients/1/",
            "CPF ok",
        )
    }
    records = [r for r in caplog.records if getattr(r, "event", "") == record_search.RECENT_DISCARDED_EVENT]
    assert len(records) == 1
    payload = json.loads(SecurityJSONFormatter().format(records[0]))
    assert payload["reason_code"] == "example_notes.patients" and payload["count"] == 3
    dumped = json.dumps(payload).casefold()
    assert "secreto" not in dumped and "evil.test" not in dumped

    with pytest.raises(TypeError):
        record_search.sanitize_resolved_hits(prov, "example_notes.patient", ["not-a-mapping"], (r_ok,))


def test_validate_concept_and_ref():
    assert recent_access._validate_concept("example_notes.note") == "example_notes.note"
    uid = uuid4()
    assert recent_access._validate_ref(uid) == uid
    for bad in ("", "Bad", "no_dot", "a." + "x" * 50, 123):
        with pytest.raises(ValidationError):
            recent_access._validate_concept(bad)
    for bad_ref in ("not-a-uuid", str(uid), None, 42):
        with pytest.raises(ValidationError):
            recent_access._validate_ref(bad_ref)
