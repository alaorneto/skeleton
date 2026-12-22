"""Sections and areas that apps declare in the settings rail (#1483): manifest and placement, without a database."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from skeleton.access.capabilities import CAPABILITIES
from skeleton.system import administration
from skeleton.system.packages import PackageError, canonical_json, manifest_template, validate_manifest
from skeleton.system.presentation import SettingsAreaSpec, SettingsSectionSpec
from skeleton.web.navigation import administers, settings_current, settings_navigation, settings_rail

ORGANIZATION = uuid4()


def manifest(floor="0.42.0", *, sections=None, areas=None, area="acme_orders.work"):
    value = manifest_template(
        app_id="org.test.orders", app_label="acme_orders", package_name="acme_orders", publisher="test-publisher"
    )
    value["compatibility"]["skeleton"] = f">={floor},<1.0.0"
    screen = {
        "id": "rules",
        "section_id": "parameters",
        "label": "Regras",
        "scope": "organization",
        "kind": "custom",
        "url_name": "acme_orders:rules",
        "organization_admin_only": True,
    }
    if area:
        screen["settings_area"] = area
    value["runtime"]["administration"] = {
        "sections": [{"id": "parameters", "label": "Parâmetros"}],
        "screens": [screen],
        "settings_sections": [{"id": "work", "label": "Pedidos"}] if sections is None else sections,
        "settings_areas": [{"id": "work", "label": "Trabalho", "section": "acme_orders.work", "icon": "calendar"}]
        if areas is None
        else areas,
    }
    return json.loads(canonical_json(value))


def test_manifest_declares_sections_areas_and_places_screens(subtests):
    validate_manifest(manifest())
    # A screen may name the area of another app without a dependency: the name is only text.
    validate_manifest(manifest(sections=[], areas=[], area="other_app.people"))
    area = {"id": "work", "label": "Trabalho", "section": "acme_orders.work"}
    refused = {
        "floor": manifest("0.41.0"),
        "own area not declared": manifest(area="acme_orders.nothing"),
        "own section not declared": manifest(areas=[{**area, "section": "acme_orders.nothing"}]),
        "name without the app": manifest(area="work"),
        "repeated area": manifest(areas=[area, area]),
        "unknown field": manifest(areas=[{**area, "url": "/x/"}]),
        "area without label": manifest(areas=[{**area, "label": ""}]),
    }
    for case, value in refused.items():
        with subtests.test(case=case), pytest.raises(PackageError):
            validate_manifest(value)


@pytest.fixture
def declared(monkeypatch):
    """Two apps of different packages: ``orders`` declares the section, ``stock`` one more area in it."""
    orders = SimpleNamespace(app_label="orders", navigation=(), administration=None, icons=())
    sections = {"orders.work": (orders, SettingsSectionSpec("work", "Pedidos"))}
    areas = {
        "orders.rules": (orders, SettingsAreaSpec("rules", "Regras do trabalho", "orders.work", icon="calendar")),
        "stock.places": (orders, SettingsAreaSpec("places", "Lugares", "orders.work", order=1)),
    }
    monkeypatch.setattr(administration, "effective_settings_areas", lambda: (sections, areas))
    from skeleton.system import app_icons

    monkeypatch.setattr(
        app_icons, "entry_icon", lambda manifest, area, **kwargs: SimpleNamespace(concept=area.icon, markup="")
    )


def entry(label, area, *, order=0, current=False, app="orders"):
    return {
        "label": label,
        "icon": "",
        "icon_svg": "",
        "description": "",
        "url": f"/{label}/",
        "current": current,
        "order": order,
        "settings_area": area,
        "app_label": app,
        "suite_id": None,
    }


def rail_of(entries, *, admin=True, view_name="orders:rules"):
    groups = settings_navigation(
        ORGANIZATION,
        view_name=view_name,
        capabilities=CAPABILITIES if admin else frozenset(),
        is_admin=admin,
        table_permissions=frozenset(),
        access_sections=[],
        app_entries=entries,
    )
    return groups, [(h["label"], [str(e["label"]) for e in h["entries"]]) for h in settings_rail(groups)]


def test_core_sections_come_in_order_with_the_advanced_one_last():
    groups, rail = rail_of([], view_name="web:organization-admin")
    labels = [str(label) for label, _ in rail]
    assert labels[-1] == "Avançado" and "Pedidos" not in labels
    assert dict((str(k), v) for k, v in rail)["Avançado"][0] == "Aplicativos"
    assert dict((str(k), v) for k, v in rail)["Avançado"][-2:] == ["Dados e histórico", "Integrações"]


def test_an_app_section_stands_above_people_and_access(declared):
    _, rail = rail_of([entry("Prazos", "orders.rules")])
    labels = [str(label) for label, _ in rail]
    assert labels[0] == "" and labels[1] == "Pedidos"
    assert labels[2:] == ["Pessoas e acesso", "Organização", "Avançado"]


def test_screens_of_other_apps_are_tabs_of_a_declared_area(declared):
    groups, rail = rail_of(
        [
            entry("Prazos", "orders.rules", order=20),
            entry("Etiquetas", "orders.rules", order=10, app="stock", current=True),
            entry("Depósitos", "stock.places", app="stock"),
        ]
    )
    assert ("Pedidos", ["Regras do trabalho", "Lugares"]) in rail
    here = settings_current(groups)
    assert [tab["label"] for tab in here["tabs"]] == ["Etiquetas", "Prazos"]
    assert [tab["label"] for tab in here["tabs"] if tab["current"]] == ["Etiquetas"]
    assert here["eyebrow"] == "Pedidos · Regras do trabalho"
    assert sum(1 for heading in settings_rail(groups) for item in heading["entries"] if item["current"]) == 1


def test_a_screen_of_an_area_nobody_declares_stays_loose(declared):
    lost = entry("Avulsa", "gone.area", current=True)
    groups, rail = rail_of([lost])
    # Whoever manages the apps finds it under "Aplicativos"; the rail has no list of app screens.
    assert groups[-1]["list"] and groups[-1]["items"] == [lost]
    assert "Apps" not in [str(label) for label, _ in rail]
    marked = [item["label"] for heading in settings_rail(groups) for item in heading["entries"] if item["current"]]
    assert [str(label) for label in marked] == ["Aplicativos"]
    # Whoever only passes the gate of the screen keeps its link.
    groups, rail = rail_of([lost], admin=False)
    assert ("Apps", ["Avulsa"]) in [(str(label), items) for label, items in rail]
    assert administers(groups)


def test_a_plain_member_administers_nothing():
    groups, rail = rail_of([], admin=False, view_name="web:membership")
    assert [items for _, items in rail] == [["Você"]]
    assert not administers(groups)
