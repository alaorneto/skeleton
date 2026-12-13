"""Unit tests for the organization setup wizard registry, checks, and templates (#1106)."""

from contextlib import nullcontext

import pytest
from django.core.exceptions import ValidationError
from django.template.loader import render_to_string

from skeleton.service_api.access import AccessService
from skeleton.service_api.setup_wizard import SetupWizardService
from skeleton.system.checks.setup_wizard import setup_wizard_checks
from skeleton.system.setup_wizard import (
    SetupStep,
    all_setup_steps,
    register_setup_step,
    setup_progress,
    unregister_setup_steps,
)
from skeleton.testing.registries import isolated_setup_steps
from skeleton.testing.service_api import assert_service_contract


def _always_true(actor):
    return True


def _always_false(actor):
    return False


def test_register_setup_step_validation_and_ordering():
    with isolated_setup_steps():
        step_b = SetupStep(
            code="example_notes.second",
            label="Segundo passo",
            order=20,
            url_name="example_notes:home",
            is_done=_always_false,
            owner_app="example_notes",
        )
        step_a = SetupStep(
            code="example_notes.first",
            label="Primeiro passo",
            order=10,
            url_name="example_notes:home",
            is_done=_always_true,
            owner_app="example_notes",
        )
        step_tie = SetupStep(
            code="example_notes.alpha",
            label="Empate alfabético",
            order=20,
            url_name="example_notes:home",
            is_done=_always_false,
            owner_app="example_notes",
        )
        register_setup_step(step_b)
        register_setup_step(step_a)
        register_setup_step(step_tie)
        # Idempotent re-registration with identical object succeeds.
        register_setup_step(step_a)

        assert [s.code for s in all_setup_steps()] == [
            "example_notes.first",
            "example_notes.alpha",
            "example_notes.second",
        ]

        # Conflicting code fails.
        with pytest.raises(ValidationError, match="Duplicate"):
            register_setup_step(
                SetupStep(
                    code="example_notes.first",
                    label="Outro rótulo",
                    order=10,
                    url_name="example_notes:home",
                    is_done=_always_true,
                    owner_app="example_notes",
                )
            )

        # Prefix mismatch fails.
        with pytest.raises(ValidationError, match="owner_app"):
            register_setup_step(
                SetupStep(
                    code="other.step",
                    label="Inválido",
                    order=10,
                    url_name="example_notes:home",
                    is_done=_always_true,
                    owner_app="example_notes",
                )
            )

        # Namespace mismatch fails.
        with pytest.raises(ValidationError, match="namespace"):
            register_setup_step(
                SetupStep(
                    code="example_notes.bad_url",
                    label="URL errada",
                    order=10,
                    url_name="other:home",
                    is_done=_always_true,
                    owner_app="example_notes",
                )
            )

        # Boolean order fails (bool is subclass of int).
        with pytest.raises(ValidationError, match="integer"):
            register_setup_step(
                SetupStep(
                    code="example_notes.bool_order",
                    label="Ordem booleana",
                    order=True,
                    url_name="example_notes:home",
                    is_done=_always_true,
                    owner_app="example_notes",
                )
            )

        unregister_setup_steps("example_notes")
        assert all_setup_steps() == ()


def test_setup_wizard_checks_e060():
    with isolated_setup_steps():
        # Unregistered app -> E060.
        register_setup_step(
            SetupStep(
                code="ghost_app.step",
                label="Fantasma",
                order=10,
                url_name="ghost_app:step",
                is_done=_always_true,
                owner_app="ghost_app",
            )
        )
        errors = setup_wizard_checks()
        assert any(e.id == "skeleton.E060" and "ghost_app" in e.msg for e in errors)

    with isolated_setup_steps():
        # Registered example_notes app (when enabled) with invalid route, capability, table_key.
        from skeleton.system.app_registry import get_app

        try:
            get_app("example_notes")
        except KeyError:
            pytest.skip("SKELETON_ENABLE_EXAMPLE_APP not enabled")

        register_setup_step(
            SetupStep(
                code="example_notes.valid",
                label="Válido",
                order=10,
                url_name="example_notes:home",
                is_done=_always_true,
                owner_app="example_notes",
            )
        )
        assert setup_wizard_checks() == []

        register_setup_step(
            SetupStep(
                code="example_notes.broken",
                label="Quebrado",
                order=20,
                url_name="example_notes:does-not-exist",
                is_done=_always_true,
                owner_app="example_notes",
                capability="nope.cap",
                table_key="nope.table",
                action="bogus",
            )
        )
        errors = setup_wizard_checks()
        assert all(e.id == "skeleton.E060" for e in errors)
        messages = " | ".join(e.msg for e in errors)
        assert "does-not-exist" in messages
        assert "nope.cap" in messages
        assert "nope.table" in messages
        assert "bogus" in messages


def test_setup_progress_sequential_unlock_and_fail_closed(monkeypatch):
    from skeleton.system import setup_wizard as mod

    monkeypatch.setattr(mod.transaction, "atomic", lambda *a, **kw: nullcontext())

    def boom(actor):
        raise RuntimeError("app exploded")

    step1 = SetupStep("a.one", "Um", 10, "a:one", _always_true, "a")
    step2 = SetupStep("a.two", "Dois", 20, "a:two", boom, "a")
    step3 = SetupStep("a.three", "Três", 30, "a:three", _always_true, "a")

    # Empty steps -> ready.
    monkeypatch.setattr(mod, "effective_setup_steps", lambda: ())
    empty = setup_progress(actor=object())
    assert empty.ready is True and empty.total == 0 and empty.current_code is None

    # Step 1 done, step 2 raises (fails closed -> pending), step 3 stays locked even though raw is_done=True.
    monkeypatch.setattr(mod, "effective_setup_steps", lambda: (step1, step2, step3))
    progress = setup_progress(actor=object())
    assert progress.ready is False
    assert progress.total == 3
    assert progress.completed == 1
    assert progress.current_number == 2
    assert progress.current_code == "a.two"
    assert [(s.code, s.done, s.current, s.unlocked) for s in progress.steps] == [
        ("a.one", True, False, True),
        ("a.two", False, True, True),
        ("a.three", False, False, False),
    ]

    # When all steps are done -> ready=True and every step is unlocked.
    step2_done = SetupStep("a.two", "Dois", 20, "a:two", _always_true, "a")
    monkeypatch.setattr(mod, "effective_setup_steps", lambda: (step1, step2_done, step3))
    done_progress = setup_progress(actor=object())
    assert done_progress.ready is True
    assert done_progress.completed == 3
    assert done_progress.current_code is None
    assert all(s.done and s.unlocked and not s.current for s in done_progress.steps)


def test_flow_steps_template_renders_links_only_for_done_and_current():
    html = render_to_string(
        "skeleton/web/components/flow-steps.html",
        {
            "steps": [
                {"number": 1, "label": "Consultórios", "done": True, "current": False, "url": "/o/1/setup/1/"},
                {"number": 2, "label": "Equipe", "done": False, "current": True, "url": "/o/1/setup/2/"},
                {"number": 3, "label": "Calendário", "done": False, "current": False, "url": "/o/1/setup/3/"},
            ]
        },
    )
    assert 'href="/o/1/setup/1/"' in html
    assert 'href="/o/1/setup/2/"' in html
    assert 'href="/o/1/setup/3/"' not in html
    assert "Calendário" in html


def test_service_contracts_setup_wizard_and_access():
    assert_service_contract(SetupWizardService)
    assert_service_contract(AccessService)
