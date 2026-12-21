"""A public link issued for the person in the portal by the app that owns the scope (#1457).

An ``allow_external`` method of ``example_notes`` hands the external person a link of a note it
authorized them for; the link opens like any other. A portal view calling ``issue`` directly, a
method of another app or a member's call stay as before. Runs on PostgreSQL with the runtime role.
"""

from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from skeleton.integrations.public_links.models import PublicLink
from skeleton.service_api import Forbidden, NotFound
from skeleton.service_api.public_links import PublicLinkService
from skeleton.tenancy.context import system_context, tenant_context
from skeleton.testing.external import acting_external, external_scenario

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
APP = "example_notes"
NOTE = "example_notes.note"

APP_SOURCE = '''
from datetime import timedelta

from django.utils import timezone

from skeleton.service_api import NotFound, ServiceAPI, service_method
from skeleton.service_api.external import ExternalAccessService
from skeleton.service_api.public_links import PublicLinkService

LINKS = {}


class NotesPortal(ServiceAPI):
    app_label = "example_notes"

    @service_method(read_only=False, since="0.6.0", allow_external=True)
    def confirm_link(self, *, actor, note_id) -> str:
        """The link that confirms the reading of a note linked to the person.

        Autorização: só no portal, pela ligação da app ao acesso da pessoa.
        Erros: Forbidden fora do portal; NotFound para nota não ligada.
        Efeitos: emite o link na transação do chamador.
        """
        access = ExternalAccessService().me(actor=actor)
        if note_id not in LINKS.get(access.sysid, ()):
            raise NotFound()
        return PublicLinkService().issue(
            actor=actor,
            scope="confirm",
            table_key="example_notes.note",
            record_id=note_id,
            expires_at=timezone.now() + timedelta(hours=1),
        ).path


def direct(function, **kwargs):
    """The app's code calling the core outside any of its service methods (a portal view)."""
    return function(**kwargs)
'''


def load(source, name):
    namespace = {"__name__": name}
    exec(source, namespace)  # noqa: S102 - fixed test source, run as the module named
    return namespace


APP_CODE = load(APP_SOURCE, "examples.notes.portal_links")
NotesPortal = APP_CODE["NotesPortal"]
LINKS = APP_CODE["LINKS"]
# The same method in a module of no app: what another app's code would be to ``example_notes``.
FOREIGN_CODE = load(APP_SOURCE.replace('app_label = "example_notes"', "app_label = None"), "elsewhere.portal_links")
FOREIGN_CODE["LINKS"] = LINKS  # The same links: only the calling module differs.


@pytest.fixture
def scenario():
    from examples.notes.models import Note
    from skeleton.tenancy.models import ExternalAccess
    from skeleton.testing.applications import activate_app, open_app

    found = external_scenario("portal-links")
    open_app(APP)
    for organization in (found.a, found.b):
        activate_app(APP, organization.pk)
    with system_context(reason="test:portal-link-note", organization_id=found.a.pk):
        note = Note(organization=found.a, owner=found.admin_a, code="N-1", title="Leia")
        note.save()
        access = ExternalAccess.objects.get(user=found.external)
    LINKS.clear()
    LINKS[access.pk] = (note.pk,)
    yield found, note
    LINKS.clear()


def stored(organization):
    with system_context(reason="test:portal-links", organization_id=organization.pk):
        return list(PublicLink.objects.all())


def test_the_apps_portal_method_issues_a_link_that_opens(scenario):
    found, note = scenario
    with acting_external(found.external, found.a) as actor:
        path = NotesPortal().confirm_link(actor=actor, note_id=note.pk)
    [link] = stored(found.a)
    assert (link.app_label, link.scope, link.record_id, link.max_uses) == (APP, "confirm", note.pk, 1)
    assert path.startswith(f"/l/{found.a.pk}/") and path.rsplit("/", 2)[-2] not in str(link.__dict__)
    page = Client().get(path)
    assert page.status_code == 200 and "Leia" in page.content.decode()


def test_outside_the_apps_portal_method_the_portal_issues_nothing(scenario):
    found, note = scenario
    values = {
        "scope": "confirm",
        "table_key": NOTE,
        "record_id": note.pk,
        "expires_at": timezone.now() + timedelta(hours=1),
    }
    with acting_external(found.external, found.a) as actor:
        for call in (
            lambda: APP_CODE["direct"](PublicLinkService().issue, actor=actor, **values),
            lambda: PublicLinkService().issue(actor=actor, **values),
        ):
            with pytest.raises(Forbidden) as error:
                call()
            assert error.value.code in ("external_not_allowed", "caller_not_app")
        with pytest.raises(Forbidden):
            FOREIGN_CODE["NotesPortal"]().confirm_link(actor=actor, note_id=note.pk)
    with tenant_context(organization_id=found.a.pk, actor=found.member, source="test:portal-member"):
        with pytest.raises(Forbidden) as error:
            NotesPortal().confirm_link(actor=found.member, note_id=note.pk)  # A member is not in the portal.
        assert error.value.code == "external_only"
    assert stored(found.a) == []


def test_the_person_of_another_organization_gets_no_link_of_a(scenario):
    from skeleton.tenancy.models import ExternalAccess
    from skeleton.testing.external import grant_external_access

    found, note = scenario
    grant_external_access(found.b, found.outsider)
    with system_context(reason="test:portal-b-link", organization_id=found.b.pk):
        LINKS[ExternalAccess.objects.get(user=found.outsider).pk] = (note.pk,)  # A forged link to A's note.
    with acting_external(found.outsider, found.b) as actor, pytest.raises(NotFound):
        NotesPortal().confirm_link(actor=actor, note_id=note.pk)
    assert stored(found.a) == [] and stored(found.b) == []
