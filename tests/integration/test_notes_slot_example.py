"""The slot of the Notes example (#1056): example_notes.note_highlights and its contribution.

The note page declares the slot and draws it; the contribution "Atualizada há N dias" passes the
slot contract kit and shows on the page. PostgreSQL with the runtime role.
"""

from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone

from examples.notes.models import Note
from skeleton.testing.service_api import build_service_scenario
from skeleton.testing.slots import SLOT_CONTRACT_STEPS, assert_slot_contract, render_slot_for

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
SLOT = "example_notes.note_highlights"


@pytest.fixture
def scenario():
    return build_service_scenario(Note, slug="notes-slot")


def make_note(scenario, organization, title="Nota"):
    return scenario.create(organization, title=title, code=f"N-{uuid4().hex[:6]}")


def test_the_freshness_contribution_passes_the_slot_contract(scenario):
    steps = assert_slot_contract(
        "example_notes.freshness",
        scenario=scenario,
        subject_factory=lambda organization: {"note_id": make_note(scenario, organization).pk},
        allowed_actor=scenario.member,
        denied_actor=scenario.denied,
    )
    assert steps == tuple(SLOT_CONTRACT_STEPS)


def test_the_note_page_shows_the_highlight(scenario, client, subtests, monkeypatch):
    note = make_note(scenario, scenario.a, "Revisar contrato")
    url = reverse("example_notes:note", kwargs={"organization_id": scenario.a.pk, "note_id": note.pk})
    with subtests.test("the member sees the highlight on the note page"):
        client.force_login(scenario.member)
        page = client.get(url)
        assert page.status_code == 200
        html = page.content.decode()
        assert 'aria-label="Destaques da anotação"' in html and "Atualizada há" in html
        assert "Revisar contrato" in html
    with subtests.test("a note of another organization answers 404"):
        foreign = make_note(scenario, scenario.b, "Outra")
        other = reverse("example_notes:note", kwargs={"organization_id": scenario.a.pk, "note_id": foreign.pk})
        assert client.get(other).status_code == 404
    with subtests.test("an old note gets the warning tone"):
        later = timezone.now() + timedelta(days=120)
        monkeypatch.setattr("examples.notes.slots.timezone", SimpleNamespace(now=lambda: later))
        html = render_slot_for(SLOT, actor=scenario.member, organization=scenario.a, note_id=note.pk)
        assert "120" in html and "Considere revisar o conteúdo." in html and "Atenção:" in html


def test_the_note_page_opens_without_slots_on_an_older_core(scenario, client, monkeypatch):
    """A core before 0.15.0 has no ``skeleton.system.slots`` (#1063): the page opens without highlights."""
    monkeypatch.setattr("examples.notes.views.slots_available", lambda: False)
    note = make_note(scenario, scenario.a, "Sem encaixes")
    client.force_login(scenario.member)
    page = client.get(reverse("example_notes:note", kwargs={"organization_id": scenario.a.pk, "note_id": note.pk}))
    assert page.status_code == 200
    html = page.content.decode()
    assert "Sem encaixes" in html and "Destaques da anotação" not in html and "Atualizada há" not in html


def test_slots_are_detected_by_the_module_of_the_core(monkeypatch):
    from examples.notes import slots

    assert slots.slots_available()
    monkeypatch.setattr(slots, "find_spec", lambda name: None)
    assert not slots.slots_available()
