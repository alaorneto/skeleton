"""G4 (#894): E032 for core models, E013 for portal/user routes, and production SKELETON_DEV_APPS isolation."""

import sys
import types
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.http import HttpResponse
from django.urls import path

from skeleton.conf.dev_apps import DevAppFinder
from skeleton.conf.profiles import production_settings
from skeleton.system.checks import frozen_operations, personal_fields_checks
from skeleton.system.presentation.model_validation import _validate_application_routes


def test_e032_checks_core_model_personal_fields(monkeypatch):
    assert personal_fields_checks() == []

    ops, technical, lifecycle = frozen_operations(from_migrations=True)
    # Strip personal_fields from a core model's frozen specification -> E032 fires.
    user_op = ops["sk_accounts.user"]
    mutated_spec = dict(user_op.specification)
    mutated_spec.pop("personal_fields", None)
    mutated = dict(ops)
    mutated["sk_accounts.user"] = type(user_op)(user_op.app_label, user_op.model_name, mutated_spec)
    monkeypatch.setattr(
        "skeleton.system.checks.extensions._frozen_operations",
        lambda *, from_migrations=False: (mutated, technical, lifecycle),
    )
    errors = personal_fields_checks()
    assert [e.id for e in errors] == ["skeleton.E032"]
    assert "sk_accounts.User" in errors[0].msg


def test_e013_validates_portal_portal_api_and_user_urls(monkeypatch):
    def foreign_view(request):
        return HttpResponse("x")

    foreign_view.__module__ = "other_pkg.views"

    bad_mod = types.ModuleType("example_bad_portal_urls")
    bad_mod.app_name = "sk_system_portal"
    bad_mod.urlpatterns = [path("x/", foreign_view, name="x")]
    monkeypatch.setitem(sys.modules, "example_bad_portal_urls", bad_mod)

    manifest = SimpleNamespace(
        app_label="sk_system",
        bundled=False,
        urls=None,
        api_urls=None,
        portal_urls="example_bad_portal_urls",
        portal_api_urls=None,
        user_urls=None,
    )
    with pytest.raises(ValidationError):
        _validate_application_routes(manifest)

    # Non-bundled app declaring user_urls is refused.
    user_manifest = SimpleNamespace(
        app_label="sk_system",
        bundled=False,
        urls=None,
        api_urls=None,
        portal_urls=None,
        portal_api_urls=None,
        user_urls="example_bad_portal_urls",
    )
    with pytest.raises(ValidationError, match="bundled"):
        _validate_application_routes(user_manifest)


def test_production_profile_refuses_dev_apps_without_mutating_meta_path(tmp_path):
    before = [f for f in sys.meta_path if isinstance(f, DevAppFinder)]
    with pytest.raises(ImproperlyConfigured, match="SKELETON_DEV_APPS"):
        production_settings({"SKELETON_DEV_APPS": (str(tmp_path / "demo"),)})
    after = [f for f in sys.meta_path if isinstance(f, DevAppFinder)]
    assert len(after) == len(before)
