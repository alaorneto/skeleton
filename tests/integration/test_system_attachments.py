"""An app's system job attaches the file it took to a record of its own (#1463).

``FileService.attach(actor=None)`` in ``system_context`` of an organization: the calling app must own
the table; type, size, quota and the seal rules stay those of every attachment.
"""

import io

import pytest

from skeleton.service_api.errors import ContextRequired, Forbidden, InvalidInput, NotFound
from skeleton.service_api.files import FileService
from skeleton.system.registry import AttachmentPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.registries import table_spec_override
from skeleton.testing.service_api import build_service_scenario
from tests.integration.test_core_application_service import as_module

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
KEY = "example_notes.note"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


@pytest.fixture
def scenario():
    from examples.notes.models import Note

    with table_spec_override(KEY, attachments=AttachmentPolicy(max_bytes=200, types=("image/png",))):
        yield build_service_scenario(Note, slug="system-attach")


def attach(module, note, content=PNG, name="photo.png"):
    return as_module(module, FileService().attach)(
        actor=None, table_key=KEY, record_id=note.pk, filename=name, stream=io.BytesIO(content)
    )


def in_job(organization, function):
    with system_context(reason="job:example_notes.media", organization_id=organization.pk):
        return function()


def test_the_owning_app_attaches_in_its_job_and_people_read_it(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="SA-1", title="T", visibility="organization")
    attached = in_job(scenario.a, lambda: attach("examples.notes.integrations", note))
    assert (attached.filename, attached.content_type, attached.record_id) == ("photo.png", "image/png", note.pk)
    listed = scenario.caller(lambda actor: FileService().list(actor=actor, table_key=KEY, record_id=note.pk))()
    assert [item.sysid for item in listed.items] == [attached.sysid]


def test_the_rules_of_every_attachment_still_apply(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="SA-2", title="T", visibility="organization")
    for content, name in ((PNG + b"\x00" * 300, "photo.png"), (b"%PDF-1.7\n" + b"x" * 40, "doc.pdf")):
        with pytest.raises(InvalidInput):
            in_job(
                scenario.a,
                lambda content=content, name=name: attach("examples.notes.integrations", note, content, name),
            )


def test_another_app_another_organization_and_no_context_are_refused(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="SA-3", title="T", visibility="organization")
    with pytest.raises(Forbidden) as other_app:
        in_job(scenario.a, lambda: attach("tests.anything", note))
    assert other_app.value.code == "caller_not_owner"
    with pytest.raises(NotFound):
        in_job(scenario.b, lambda: attach("examples.notes.integrations", note))
    with pytest.raises(ContextRequired):
        attach("examples.notes.integrations", note)  # Outside any context.
    with scenario.as_member():
        with pytest.raises(Forbidden) as without_actor:
            attach("examples.notes.integrations", note)  # A person's context, without the person.
    assert without_actor.value.code == "actor_mismatch"
    with system_context(reason="job:example_notes.media"), pytest.raises(ContextRequired):
        attach("examples.notes.integrations", note)
