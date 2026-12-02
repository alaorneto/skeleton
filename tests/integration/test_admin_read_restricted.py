"""Container declared with TableSpec.admin_reads=False (#1083).

Runs on PostgreSQL with the runtime role: proves that an administrator without a record grant
receives 404/empty across generic surfaces (attachment download, comments, REST API, global search,
CSV export and audit) for the container and its derived records, still manages access on the
container, and reads everywhere once granted. Also proves that a container without admin_reads=False
keeps the default administrative read shortcut.
"""

import io

import pytest
from django.urls import reverse

from skeleton.access.policies import authorized_audit_queryset
from skeleton.files.storage import storage_for_key
from skeleton.service_api.access import AccessService
from skeleton.service_api.audit import AuditService
from skeleton.service_api.comments import CommentService
from skeleton.service_api.errors import NotFound
from skeleton.service_api.files import FileService
from skeleton.system.registry import AttachmentPolicy, CommentPolicy, GlobalSearchPolicy
from skeleton.tenancy.context import system_context
from skeleton.testing.derived import assert_admin_read_restricted_contract
from skeleton.testing.service_api import FIXTURE_PASSWORD, acting_as, build_service_scenario
from skeleton.transfer.exports import request_export, run_export
from tests import support
from tests.integration.derived_support import child, derived_tables

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
WORKSPACE = "example_notes.workspace"
ITEM = "example_notes.workitem"
PDF = b"%PDF-1.7\n" + b"c" * 64


@pytest.fixture
def restricted_world(owner_schema_editor):
    workspace_spec = {
        "admin_reads": False,
        "attachments": AttachmentPolicy(max_bytes=1000, types=("application/pdf",)),
        "comments": CommentPolicy(),
        "search_fields": ("title",),
        "global_search": GlobalSearchPolicy(order=10),
    }
    item_spec = {
        "attachments": AttachmentPolicy(max_bytes=1000, types=("application/pdf",)),
        "comments": CommentPolicy(),
    }
    with derived_tables(owner_schema_editor, workspace_spec=workspace_spec, item_spec=item_spec) as tables:
        scenario = build_service_scenario(tables.workspace, slug="admin-no-read")
        space = scenario.create(scenario.a, owner=scenario.member, visibility="private", title="Prontuario Sigiloso")
        item = child(tables.item, scenario.a, workspace=space, title="Evolucao Clinica")
        with acting_as(scenario.member, scenario.a) as member:
            att_child = FileService().attach(
                actor=member, table_key=ITEM, record_id=item.pk, filename="exame.pdf", stream=io.BytesIO(PDF)
            )
            att_container = FileService().attach(
                actor=member, table_key=WORKSPACE, record_id=space.pk, filename="termo.pdf", stream=io.BytesIO(PDF)
            )
            comment_child = CommentService().add_comment(
                actor=member, table_key=ITEM, record_id=item.pk, body="Nota clinica reservada"
            )
            comment_container = CommentService().add_comment(
                actor=member, table_key=WORKSPACE, record_id=space.pk, body="Comentario no prontuario"
            )
        yield tables, scenario, space, item, att_child, att_container, comment_child, comment_container


def test_admin_without_grant_cannot_read_generic_surfaces_and_still_manages_access(restricted_world):
    tables, scenario, space, item, att_child, att_container, comment_child, comment_container = restricted_world
    admin = scenario.admin_a
    client = support.login(admin, password=FIXTURE_PASSWORD)

    download_child_url = reverse(
        "files:download",
        kwargs={
            "organization_id": scenario.a.pk,
            "table_key": ITEM,
            "sysid": item.pk,
            "attachment_id": att_child.sysid,
        },
    )
    download_container_url = reverse(
        "files:download",
        kwargs={
            "organization_id": scenario.a.pk,
            "table_key": WORKSPACE,
            "sysid": space.pk,
            "attachment_id": att_container.sysid,
        },
    )
    rest_detail = reverse(
        "api:record", kwargs={"organization_id": scenario.a.pk, "table_key": WORKSPACE, "sysid": space.pk}
    )
    rest_list = reverse("api:records", kwargs={"organization_id": scenario.a.pk, "table_key": WORKSPACE})
    rest_attachments = reverse(
        "api:attachments", kwargs={"organization_id": scenario.a.pk, "table_key": WORKSPACE, "sysid": space.pk}
    )
    rest_comments = reverse(
        "api:comments", kwargs={"organization_id": scenario.a.pk, "table_key": WORKSPACE, "sysid": space.pk}
    )
    rest_search = reverse("api:search", kwargs={"organization_id": scenario.a.pk})
    rest_access = reverse(
        "api:record-access", kwargs={"organization_id": scenario.a.pk, "table_key": WORKSPACE, "sysid": space.pk}
    )

    # Without a grant: 404/empty across every generic read surface.
    assert client.get(download_child_url).status_code == 404
    assert client.get(download_container_url).status_code == 404
    assert client.get(rest_detail).status_code == 404
    assert client.get(rest_list).json()["results"] == []
    assert client.get(rest_attachments).status_code == 404
    assert client.get(rest_comments).status_code == 404
    assert client.get(rest_search, {"q": "Prontuario"}).json()["results"] == []

    with acting_as(admin, scenario.a) as actor:
        with pytest.raises(NotFound):
            CommentService().comments(actor=actor, table_key=ITEM, record_id=item.pk)
        with pytest.raises(NotFound):
            FileService().list(actor=actor, table_key=ITEM, record_id=item.pk)
        with pytest.raises(NotFound):
            AuditService().history(actor=actor, table_key=ITEM, record_id=item.pk)
        with pytest.raises(NotFound):
            AuditService().history(actor=actor, table_key=WORKSPACE, record_id=space.pk)
        assert not authorized_audit_queryset(actor).filter(record_sysid__in=[space.pk, item.pk]).exists()

        # CSV export produces 0 rows for the ungranted administrator.
        transfer = request_export(user=actor, table_key=WORKSPACE, params={})
    with acting_as(admin, scenario.a) as actor:
        run_export(actor=actor, transfer_id=transfer.pk)
    with system_context(reason="test:admin-export-check", organization_id=scenario.a.pk):
        transfer.refresh_from_db()
        assert transfer.state == transfer.State.READY
        assert transfer.row_count == 0
        with storage_for_key(transfer.file_key).open(transfer.file_key, "rb") as stream:
            assert "Prontuario Sigiloso" not in stream.read().decode("utf-8")

    # Access management remains with the administrator even without a read grant.
    access_response = client.get(rest_access)
    assert access_response.status_code == 200
    assert access_response.json()["owner"] == str(scenario.member.pk)

    with acting_as(admin, scenario.a) as actor:
        AccessService().grant_record_access(
            actor=actor,
            table_key=WORKSPACE,
            record_id=space.pk,
            action="read",
            membership_user_id=admin.pk,
        )
        grants = AccessService().record_grants(actor=actor, table_key=WORKSPACE, record_id=space.pk)
        assert any(g.membership_user_id == admin.pk and g.action == "read" for g in grants)

    # With a read grant: the administrator reads every generic surface.
    downloaded = client.get(download_child_url)
    assert downloaded.status_code == 200 and b"".join(downloaded.streaming_content) == PDF
    assert client.get(rest_detail).status_code == 200
    assert len(client.get(rest_list).json()["results"]) == 1
    assert len(client.get(rest_attachments).json()["results"]) == 1
    assert [row["sysid"] for row in client.get(rest_comments).json()["results"]] == [str(comment_container.sysid)]
    assert len(client.get(rest_search, {"q": "Prontuario"}).json()["results"]) == 1

    with acting_as(admin, scenario.a) as actor:
        child_comments = CommentService().comments(actor=actor, table_key=ITEM, record_id=item.pk).items
        assert [row.sysid for row in child_comments] == [comment_child.sysid]
        child_files = FileService().list(actor=actor, table_key=ITEM, record_id=item.pk).items
        assert [row.sysid for row in child_files] == [att_child.sysid]
        # Revoking the grant closes reading again immediately.
        AccessService().revoke_record_access(
            actor=actor,
            table_key=WORKSPACE,
            record_id=space.pk,
            action="read",
            membership_user_id=admin.pk,
        )

    assert client.get(download_child_url).status_code == 404
    assert client.get(rest_detail).status_code == 404


def test_default_container_still_allows_admin_reads_without_grant(owner_schema_editor):
    item_spec = {
        "attachments": AttachmentPolicy(max_bytes=1000, types=("application/pdf",)),
        "comments": CommentPolicy(),
    }
    with derived_tables(owner_schema_editor, item_spec=item_spec) as tables:
        scenario = build_service_scenario(tables.workspace, slug="admin-default-read")
        space = scenario.create(scenario.a, owner=scenario.member, visibility="private", title="Espaco Normal")
        item = child(tables.item, scenario.a, workspace=space, title="Item Normal")
        with acting_as(scenario.member, scenario.a) as member:
            att = FileService().attach(
                actor=member, table_key=ITEM, record_id=item.pk, filename="ok.pdf", stream=io.BytesIO(PDF)
            )
            CommentService().add_comment(actor=member, table_key=ITEM, record_id=item.pk, body="Oi")

        client = support.login(scenario.admin_a, password=FIXTURE_PASSWORD)
        url = reverse(
            "files:download",
            kwargs={"organization_id": scenario.a.pk, "table_key": ITEM, "sysid": item.pk, "attachment_id": att.sysid},
        )
        response = client.get(url)
        assert response.status_code == 200 and b"".join(response.streaming_content) == PDF
        rest_detail = reverse(
            "api:record", kwargs={"organization_id": scenario.a.pk, "table_key": WORKSPACE, "sysid": space.pk}
        )
        assert client.get(rest_detail).status_code == 200


def test_testing_kit_assert_admin_read_restricted_contract(owner_schema_editor):
    with derived_tables(owner_schema_editor, workspace_spec={"admin_reads": False}) as tables:
        scenario = build_service_scenario(tables.workspace, slug="admin-kit")
        assert_admin_read_restricted_contract(
            anchor_model=tables.workspace,
            make_anchor=lambda organization, owner: tables.workspace.objects.create(
                organization=organization, owner=owner, visibility="private", title="Sigiloso"
            ),
            child_model=tables.item,
            make_child=lambda anchor: tables.item.objects.create(
                organization=anchor.organization, workspace=anchor, title="Derivado"
            ),
            scenario=scenario,
        )
