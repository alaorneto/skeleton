"""Access profiles in the manifest (#1059): shape, ownership, table actions only and the core floor."""

import json
from dataclasses import replace

import pytest

from skeleton.system.app_registry import AccessProfile, ProfileContribution, ProfilePermission, get_app
from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest
from skeleton.system.packaging.limits import ACCESS_PROFILES_CORE_MINIMUM

CLERK = {
    "id": "acme_orders.clerk",
    "label": "Atendente",
    "description": "Registra clientes e pedidos",
    "table_permissions": [
        {"table_key": "acme_orders.order", "actions": ["read", "create", "update"]},
        {"table_key": "acme_orders.customer", "actions": ["read"]},
    ],
}
SALES = {"profile": "acme_crm.sales", "table_permissions": [{"table_key": "acme_orders.order", "actions": ["read"]}]}


def manifest(floor="0.14.0", profiles=(CLERK,), contributions=(SALES,)):
    value = manifest_template(
        app_id="org.test.orders", app_label="acme_orders", package_name="acme_orders", publisher="test-publisher"
    )
    value["compatibility"]["skeleton"] = f">={floor},<1.0.0"
    value["runtime"]["access_profiles"] = list(profiles)
    value["runtime"]["access_profile_contributions"] = list(contributions)
    return json.loads(canonical_json(value))


def test_profiles_and_contributions_are_accepted_from_the_floor():
    assert ACCESS_PROFILES_CORE_MINIMUM == "0.14.0"
    accepted = validate_manifest(manifest())
    assert accepted["runtime"]["access_profiles"][0]["id"] == "acme_orders.clerk"
    assert accepted["runtime"]["access_profile_contributions"][0]["profile"] == "acme_crm.sales"
    validate_manifest(manifest(profiles=(), contributions=()))  # Empty lists need no profile at all.
    with pytest.raises(PackageError, match="core minimum of 0.14.0"):
        validate_manifest(manifest(floor="0.13.0"))
    with pytest.raises(PackageError, match="core minimum of 0.14.0"):
        validate_manifest(manifest(floor="0.13.0", profiles=()))  # A contribution alone needs it too.


def permission(table_key="acme_orders.order", actions=("read",)):
    return {"table_key": table_key, "actions": list(actions)}


@pytest.mark.parametrize(
    ("case", "profiles", "contributions"),
    [
        ("table of another app", [{**CLERK, "table_permissions": [permission("acme_crm.lead")]}], []),
        ("contribution on another app's table", [], [{**SALES, "table_permissions": [permission("acme_crm.lead")]}]),
        ("capability", [{**CLERK, "capabilities": ["access.manage"]}], []),
        ("capability in a permission", [{**CLERK, "table_permissions": [{**permission(), "capability": "x"}]}], []),
        ("capability in a contribution", [], [{**SALES, "capabilities": ["apps.manage"]}]),
        ("ID outside the prefix", [{**CLERK, "id": "acme_crm.clerk"}], []),
        ("ID without a name", [{**CLERK, "id": "acme_orders"}], []),
        ("ID too long", [{**CLERK, "id": "acme_orders." + "a" * 60}], []),
        ("action of no table", [{**CLERK, "table_permissions": [permission(actions=("apps.manage",))]}], []),
        ("repeated action", [{**CLERK, "table_permissions": [permission(actions=("read", "read"))]}], []),
        ("no action", [{**CLERK, "table_permissions": [permission(actions=())]}], []),
        ("no permission", [{**CLERK, "table_permissions": []}], []),
        ("repeated table", [{**CLERK, "table_permissions": [permission(), permission()]}], []),
        ("repeated profile", [CLERK, CLERK], []),
        ("no label", [{key: value for key, value in CLERK.items() if key != "label"}], []),
        ("contribution to its own profile", [CLERK], [{**SALES, "profile": "acme_orders.clerk"}]),
        ("contribution to a malformed ID", [], [{**SALES, "profile": "sales"}]),
        ("repeated contribution", [], [SALES, SALES]),
    ],
)
def test_invalid_profiles_are_refused(case, profiles, contributions):
    with pytest.raises(PackageError):
        validate_manifest(manifest(profiles=profiles, contributions=contributions))


def test_the_check_reports_what_the_reconciliation_could_not_do_safely():
    """``skeleton.E055`` over loaded manifests (an AppManifest built in code skips the packager)."""
    from skeleton.system.checks.access_profiles import access_profile_checks, profile_problems

    notes = get_app("example_notes")
    own = ProfilePermission("example_notes.note", ("read", "create"))
    valid = replace(
        notes,
        access_profiles=(AccessProfile("example_notes.clerk", "Atendente", "", (own,)),),
        access_profile_contributions=(ProfileContribution("acme_base.reviewer", (own,)),),
    )
    assert profile_problems([valid]) == []
    assert not any(error.id == "skeleton.E055" for error in access_profile_checks())
    broken = replace(
        notes,
        access_profiles=(
            AccessProfile("other_app.clerk", "Atendente", "", (own,)),
            AccessProfile("example_notes.clerk", "Outro atendente", "", (own,)),
            AccessProfile("example_notes.admin", "Admin", "", (ProfilePermission("sk_access.role", ("read",)),)),
            AccessProfile(
                "example_notes.missing", "Faltando", "", (ProfilePermission("example_notes.gone", ("read",)),)
            ),
            AccessProfile(
                "example_notes.power", "Poder", "", (ProfilePermission("example_notes.note", ("apps.manage",)),)
            ),
        ),
        access_profile_contributions=(
            ProfileContribution("example_notes.clerk", (own,)),
            ProfileContribution("acme_base.reviewer", (ProfilePermission("sk_access.role", ("read",)),)),
        ),
    )
    problems = [problem for _, problem in profile_problems([broken, replace(valid, app_label="example_notes")])]
    assert any("não usa o prefixo example_notes" in problem for problem in problems)
    assert any("sk_access.role é de outra app" in problem for problem in problems)
    assert any("example_notes.gone não está registrada" in problem for problem in problems)
    assert any("ações que não são de tabela: apps.manage" in problem for problem in problems)
    assert any("não nomeia perfil de outra app" in problem for problem in problems)
    assert any("contribuição para acme_base.reviewer: a tabela sk_access.role" in problem for problem in problems)
    assert any("já é oferecido por example_notes" in problem for problem in problems)  # The same ID twice.
