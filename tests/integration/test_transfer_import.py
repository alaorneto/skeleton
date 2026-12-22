"""CSV import with preview, all-or-nothing application and CAS by sysid and revision (#183)."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from skeleton.tenancy.context import system_context
from skeleton.testing.jobs import run_pending_jobs
from skeleton.testing.service_api import FIXTURE_PASSWORD, build_service_scenario
from skeleton.transfer.csvio import read_csv
from tests import support

pytestmark = [pytest.mark.usefixtures("skeleton_db"), pytest.mark.needs_example_app]
TABLE = "example_notes.note"


@pytest.fixture
def scenario():

    from examples.notes.models import Note

    return build_service_scenario(Note, slug="import")


def login(user):
    return support.login(user, password=FIXTURE_PASSWORD, csrf=False)


def upload(client, organization, text, name="notas.csv"):
    url = reverse("transfer:import", kwargs={"organization_id": organization.pk, "table_key": TABLE})
    return client.post(url, {"file": SimpleUploadedFile(name, ("﻿" + text).encode("utf-8"))})


def transfer(organization):
    from skeleton.transfer.models import TransferJob

    with system_context(reason="test:import", organization_id=organization.pk):
        return TransferJob.objects.filter(kind="import").order_by("-created_at").first()


def notes(organization):
    from examples.notes.models import Note

    with system_context(reason="test:import-notes", organization_id=organization.pk):
        return {note.code: note for note in Note.objects.all()}


def note_audit_count(organization):
    from skeleton.audit.models import AuditEvent

    with system_context(reason="test:import-audit", organization_id=organization.pk):
        return AuditEvent.objects.filter(table_name="example_notes_note").count()


def apply(client, organization, item):
    url = reverse("transfer:apply", kwargs={"organization_id": organization.pk, "sysid": item.pk})
    return client.post(url)


def report_rows(item):
    from skeleton.files.storage import open_object

    with open_object(item.report_key) as stream:
        header, rows = read_csv(stream.read())
    return [dict(zip(header, row, strict=True)) for row in rows]


def test_revoked_actor_leaves_no_permanently_queued_import(scenario):
    from datetime import timedelta

    from django.utils import timezone

    from skeleton.files.storage import private_storage
    from skeleton.jobs.models import Job
    from skeleton.tenancy.models import Membership
    from skeleton.transfer.retention import clean_transfers, reconcile_transfers

    upload(login(scenario.member), scenario.a, "code;title\nR-1;Revogada\n")
    item = transfer(scenario.a)
    with system_context(reason="test:revoke", organization_id=scenario.a.pk):
        member = Membership.objects.get(user=scenario.member)
        member.is_active = False
        member.save(update_fields={"is_active"})
    run_pending_jobs()
    assert Job.all_objects.get(pk=item.stage_job_id).state == "dead"
    with system_context(reason="test:other", organization_id=scenario.b.pk):
        assert reconcile_transfers() == 0
    with system_context(reason="test:reconcile", organization_id=scenario.a.pk):
        assert reconcile_transfers() == 1
        item.refresh_from_db()
        assert (item.state, item.error_code) == ("failed", "job_terminated")
        assert reconcile_transfers() == 0
        later = timezone.now() + timedelta(days=30)
        assert clean_transfers(now=later) == 1
        assert clean_transfers(now=later) == 0
        assert not private_storage().exists(item.file_key)


def test_reconcile_after_job_retention_and_manual_resend(scenario, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    from skeleton.jobs.models import Job
    from skeleton.jobs.operations import resend_dead_job
    from skeleton.jobs.retention import purge_expired_jobs
    from skeleton.transfer import retention
    from skeleton.transfer.models import TransferJob

    client = login(scenario.member)
    upload(client, scenario.a, "code;title\nM-1;Primeira\n")
    first = transfer(scenario.a)
    upload(client, scenario.a, "code;title\nM-2;Segunda\n")
    second = transfer(scenario.a)
    with system_context(reason="test:missing-job"):
        jobs = Job.objects.filter(pk__in=[first.stage_job_id, second.stage_job_id])
        jobs.update(state="dead", finished_at=timezone.now() - timedelta(days=365))
        dead = jobs.get(pk=second.stage_job_id)
        resend_dead_job(dead.pk, expected_updated_at=dead.updated_at, actor=scenario.admin_a)
        purge_expired_jobs()
        assert not jobs.filter(pk=first.stage_job_id).exists()
    monkeypatch.setattr(retention, "BATCH_SIZE", 1)
    with system_context(reason="test:reconcile", organization_id=scenario.a.pk):
        assert retention.reconcile_transfers() == 1
        first.refresh_from_db()
        second.refresh_from_db()
        assert (first.state, first.error_code) == ("failed", "job_missing")
        assert second.state == "queued"
    run_pending_jobs()
    with system_context(reason="test:reconciled", organization_id=scenario.a.pk):
        assert TransferJob.objects.get(pk=second.pk).state == "previewed"
        assert TransferJob.objects.get(pk=first.pk).state == "failed"


def test_only_the_current_stage_is_reconciled(scenario):
    from skeleton.jobs.models import Job
    from skeleton.transfer.retention import reconcile_transfers

    client = login(scenario.member)
    upload(client, scenario.a, "code;title\nT-1;Teste\n")
    run_pending_jobs()
    preview = transfer(scenario.a)
    assert apply(client, scenario.a, preview).status_code == 302
    current = transfer(scenario.a)
    assert current.stage_job_id != preview.stage_job_id
    with system_context(reason="test:reconcile", organization_id=scenario.a.pk):
        current.stage_job_id = None  # An import queued before the upgrade.
        current.save(update_fields={"stage_job_id"})
        assert reconcile_transfers() == 0
        current.refresh_from_db()
        assert Job.all_objects.get(pk=current.stage_job_id).job_type == "transfer.import_apply"
        Job.all_objects.filter(pk=current.stage_job_id).update(state="cancelled")
        assert reconcile_transfers() == 1
        current.refresh_from_db()
        assert current.state == "failed"
    assert not notes(scenario.a)


def test_expired_preview_is_refused_and_cleanup_skips_a_locked_row(scenario):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta

    from django.core.exceptions import PermissionDenied
    from django.db import connections
    from django.utils import timezone

    from skeleton.files.storage import private_storage
    from skeleton.transfer.imports import confirm_import
    from skeleton.transfer.models import TransferJob
    from skeleton.transfer.retention import clean_transfers

    upload(login(scenario.member), scenario.a, "code;title\nT-1;Teste\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    with system_context(reason="test:expire", organization_id=scenario.a.pk):
        item.expires_at = timezone.now() - timedelta(seconds=1)
        item.save(update_fields={"expires_at"})

    def cleanup():
        try:
            with system_context(reason="test:cleanup", organization_id=scenario.a.pk):
                return clean_transfers()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with system_context(reason="test:confirm", organization_id=scenario.a.pk):
            TransferJob.objects.select_for_update().get(pk=item.pk)
            assert pool.submit(cleanup).result(timeout=10) == 0
            assert private_storage().exists(item.file_key)
            with pytest.raises(PermissionDenied):
                confirm_import(user=scenario.member, transfer=item)
        assert pool.submit(cleanup).result(timeout=10) == 1
    assert transfer(scenario.a) is None


def test_failed_storage_cleanup_keeps_the_reference_for_retry(scenario, monkeypatch):
    from datetime import timedelta

    from django.utils import timezone

    from skeleton.files import storage
    from skeleton.transfer.retention import clean_transfers

    upload(login(scenario.member), scenario.a, "code;title\nS-1;Teste\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    later = timezone.now() + timedelta(days=30)

    def unavailable(key):
        raise storage.StorageError("unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete", unavailable)
        with pytest.raises(storage.StorageError), system_context(reason="test:expire", organization_id=scenario.a.pk):
            clean_transfers(now=later)
    assert transfer(scenario.a).file_key == item.file_key
    with system_context(reason="test:retry", organization_id=scenario.a.pk):
        assert clean_transfers(now=later) == 1
        assert clean_transfers(now=later) == 0


def test_preview_writes_nothing_and_apply_creates_every_row(scenario):
    client = login(scenario.member)
    before = note_audit_count(scenario.a)
    assert upload(client, scenario.a, "code;title\nI-1;Primeira\nI-2;'=1+1\n").status_code == 302
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.row_count, item.error_count) == ("previewed", 2, 0)
    assert notes(scenario.a) == {} and note_audit_count(scenario.a) == before  # Nothing, not even audit.
    assert apply(client, scenario.a, item).status_code == 302
    run_pending_jobs()
    assert transfer(scenario.a).state == "applied"
    created = notes(scenario.a)
    assert set(created) == {"I-1", "I-2"} and created["I-2"].title == "=1+1"  # The writer's apostrophe is removed.
    assert all(note.owner_id == scenario.member.pk for note in created.values())


def test_updates_need_the_current_revision_and_errors_block_the_application(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="U-1", title="Antes")
    client = login(scenario.member)
    text = f"sysid;revision;code;title\n{note.pk};{note.revision};U-1;Depois\n{note.pk};99;U-1;Velha\n"
    upload(client, scenario.a, text)
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.error_count) == ("previewed", 1)
    rows = report_rows(item)
    assert rows[0]["linha"] == "3" and rows[0]["coluna"] == "revision"
    assert apply(client, scenario.a, item).status_code == 409  # Only a preview without errors applies.
    assert notes(scenario.a)["U-1"].title == "Antes"


def test_application_is_all_or_nothing(scenario):
    note = scenario.create(scenario.a, owner=scenario.member, code="A-1", title="Antes")
    client = login(scenario.member)
    upload(client, scenario.a, f"sysid;revision;code;title\n;;A-2;Nova\n{note.pk};{note.revision};A-1;Depois\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.error_count) == ("previewed", 0)
    # Someone changes the record between the preview and the application.
    from examples.notes.models import Note

    with system_context(reason="test:import-race", organization_id=scenario.a.pk):
        current = Note.objects.get(pk=note.pk)
        current.title = "Outra pessoa"
        current.save(update_fields={"title"})
    apply(client, scenario.a, item)
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.error_code, item.error_count) == ("failed", "row_errors", 1)
    assert set(notes(scenario.a)) == {"A-1"}  # The valid new row was rolled back too.
    assert notes(scenario.a)["A-1"].title == "Outra pessoa"


def test_columns_outside_the_write_fields_refuse_the_file(scenario):
    client = login(scenario.member)
    upload(client, scenario.a, f"code;title;owner\nX-1;Um;{scenario.admin_a.pk}\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.error_code) == ("failed", "unknown_columns")
    assert [row["coluna"] for row in report_rows(item)] == ["owner"]
    assert notes(scenario.a) == {}


def test_commas_are_accepted_and_invalid_values_are_reported(scenario):
    client = login(scenario.member)
    upload(client, scenario.a, "code,title\nC-1,Um\n,Sem código\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.row_count, item.error_count) == ("previewed", 2, 1)
    assert report_rows(item)[0]["coluna"] == "code"


@override_settings(SKELETON_IMPORT_MAX_ROWS=1)
def test_above_the_row_limit_the_import_fails(scenario):
    client = login(scenario.member)
    upload(client, scenario.a, "code;title\nL-1;Um\nL-2;Dois\n")
    run_pending_jobs()
    assert (transfer(scenario.a).state, transfer(scenario.a).error_code) == ("failed", "too_many_rows")


def test_only_people_who_create_records_import_and_only_the_requester_sees_the_report(scenario):
    url = reverse("transfer:import", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE})
    assert login(scenario.denied).get(url).status_code == 404
    assert login(scenario.admin_b).get(url).status_code == 404
    client = login(scenario.member)
    assert client.get(url).status_code == 200
    upload(client, scenario.a, "code;title\n;Sem código\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    report = reverse("transfer:report", kwargs={"organization_id": scenario.a.pk, "sysid": item.pk})
    assert client.get(report).status_code == 200
    assert login(scenario.admin_a).get(report).status_code == 404
    assert apply(login(scenario.admin_a), scenario.a, item).status_code == 404


def test_non_utf8_uploads_are_refused(scenario):
    client = login(scenario.member)
    url = reverse("transfer:import", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE})
    response = client.post(url, {"file": SimpleUploadedFile("x.csv", "código;título\n".encode("latin-1"))})
    assert response.status_code == 400 and transfer(scenario.a) is None


def detail_url(organization, item, name="detail"):
    return reverse(f"transfer:{name}", kwargs={"organization_id": organization.pk, "sysid": item.pk})


def fragment(client, url):
    response = client.get(url, headers={"X-Skeleton-Fragment": "1"})
    assert response.status_code == 200
    return response.content.decode()


def test_the_check_and_the_button_that_applies_share_one_page(scenario):
    """The check says what happens to each line and holds the button (#1488); its GET writes nothing."""
    note = scenario.create(scenario.a, owner=scenario.member, code="C-1", title="Antes")
    client = login(scenario.member)
    text = f"Identificador;Versão;Código;Título\n;;C-2;Dois\n;;C-3;Três\n{note.pk};{note.revision};C-1;Depois\n"
    response = upload(client, scenario.a, text)
    item = transfer(scenario.a)
    url = detail_url(scenario.a, item)
    assert response.status_code == 302 and response["Location"] == url
    waiting = client.get(url).content.decode()
    assert "Conferindo a planilha" in waiting and "Aplicar importação" not in waiting
    assert client.get(detail_url(scenario.a, item, "status")).json()["state"] == "running"
    run_pending_jobs()
    assert client.get(detail_url(scenario.a, item, "status")).json() == {
        "state": "done",
        "message": "",
        "next_url": url,
    }
    item = transfer(scenario.a)
    assert (item.state, item.row_count, item.created_count, item.updated_count) == ("previewed", 3, 2, 1)
    page = client.get(url).content.decode()
    apply_url = detail_url(scenario.a, item, "apply")
    assert f'action="{apply_url}"' in page and "As 3 linhas são gravadas de uma vez" in page
    lines = fragment(client, detail_url(scenario.a, item, "lines"))
    assert lines.count("Criar") == 2 and "Alterar título" in lines and "Dois" in lines
    assert str(note.pk) not in lines  # Technical columns stay out of the table.
    assert client.get(apply_url)["Location"] == url  # An old link leads to the check.
    assert set(notes(scenario.a)) == {"C-1"} and notes(scenario.a)["C-1"].title == "Antes"

    assert apply(client, scenario.a, item)["Location"] == url
    assert "Gravando as linhas" in client.get(url).content.decode()
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.created_count, item.updated_count) == ("applied", 2, 1)
    result = client.get(url).content.decode()
    assert "3 linhas gravadas" in result and "2 registros criados" in result and "e 1 alterado" in result
    assert reverse("web:records", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE}) in result
    assert apply(client, scenario.a, item).status_code == 409  # Applied once.
    assert client.get(detail_url(scenario.a, item, "lines")).status_code == 404


def test_the_pages_of_an_import_belong_to_who_sent_it(scenario):
    from skeleton.access.models import TablePermission

    client = login(scenario.member)
    upload(client, scenario.a, "code;title\nO-1;Um\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    names = ("detail", "status", "lines", "apply")
    for other in (scenario.admin_a, scenario.admin_b, scenario.denied):
        stranger = login(other)
        assert {stranger.get(detail_url(scenario.a, item, name)).status_code for name in names} == {404}
    with system_context(reason="test:import-revoke", organization_id=scenario.a.pk):
        TablePermission.objects.filter(table__model_label=TABLE, action="read").delete()
    for name in ("detail", "status", "lines"):
        assert client.get(detail_url(scenario.a, item, name)).status_code == 404


def test_errors_are_on_the_screen_with_line_column_and_how_to_fix(scenario):
    client = login(scenario.member)
    upload(client, scenario.a, "Código;Título;Texto\nE-1;Um;<b>segredo</b>\n;<i>Dois</i>;x\nE-3;Três\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.row_count, item.error_count) == ("previewed", 3, 2)
    page = client.get(detail_url(scenario.a, item)).content.decode()
    assert "Nada foi gravado" in page and "2 de 3 linhas com erro" in page and "Aplicar importação" not in page
    problems = fragment(client, detail_url(scenario.a, item, "errors"))
    assert "Linha 3" in problems and "Código" in problems and "&lt;i&gt;Dois&lt;/i&gt;" in problems
    assert "Linha 4" in problems and "A linha tem 2 colunas; o cabeçalho tem 3." in problems
    assert "segredo" not in problems
    assert notes(scenario.a) == {}


def test_a_wrong_sensitive_value_is_never_repeated(scenario):
    client = login(scenario.member)
    note = scenario.create(scenario.a, owner=scenario.member, code="S-1", title="Antes")
    upload(client, scenario.a, f"sysid;revision;Texto\n{note.pk};x;segredo de teste\nnao-e-uuid;1;segredo de teste\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    rows = report_rows(item)
    assert [(row["linha"], row["coluna"], row["valor"]) for row in rows] == [
        ("2", "revision", "x"),
        ("3", "sysid", "nao-e-uuid"),
    ]
    assert not any("segredo de teste" in value for row in rows for value in row.values())


def test_the_same_column_by_its_two_names_refuses_the_file(scenario):
    client = login(scenario.member)
    upload(client, scenario.a, "code;Código;title\nD-1;D-2;Um\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.error_code) == ("failed", "format_header")
    assert "sem repetir" in client.get(detail_url(scenario.a, item)).content.decode()


def test_the_sample_spreadsheet_imports_as_it_comes(scenario):
    kwargs = {"organization_id": scenario.a.pk, "table_key": TABLE}
    client = login(scenario.member)
    page = client.get(reverse("transfer:import", kwargs=kwargs)).content.decode()
    example = reverse("transfer:import-example", kwargs=kwargs)
    assert example in page and "nada é gravado antes disso" in page and "Código (obrigatória)" in page
    response = client.get(example)
    assert response.status_code == 200 and "attachment" in response["Content-Disposition"]
    header, rows = read_csv(response.content)
    assert header[:2] == ["Código", "Título"] and len(list(rows)) == 2
    upload(client, scenario.a, response.content.decode("utf-8-sig"))
    run_pending_jobs()
    item = transfer(scenario.a)
    assert (item.state, item.row_count, item.error_count, item.created_count) == ("previewed", 2, 0, 2)
    assert login(scenario.denied).get(example).status_code == 404
    assert login(scenario.admin_b).get(example).status_code == 404


def test_an_import_starts_from_the_list(scenario):
    start = reverse("transfer:import-start", kwargs={"organization_id": scenario.a.pk})
    client = login(scenario.member)
    listing = client.get(reverse("transfer:list", kwargs={"organization_id": scenario.a.pk})).content.decode()
    assert "Nenhum arquivo ainda" in listing and f'href="{start}"' in listing
    target = reverse("transfer:import", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE})
    assert client.get(start, {"table": TABLE})["Location"] == target
    assert client.get(start, {"table": "sk_accounts.user"}).status_code == 404
    denied = login(scenario.denied)
    assert "Nenhum cadastro para importar" in denied.get(start).content.decode()
    assert denied.get(start, {"table": TABLE}).status_code == 404


def test_the_list_puts_first_what_waits_for_a_decision(scenario):
    client = login(scenario.member)
    upload(client, scenario.a, "code;title\nL-1;Um\n")
    run_pending_jobs()
    waiting = transfer(scenario.a)
    upload(client, scenario.a, "code;title\n;Sem código\n")
    run_pending_jobs()
    wrong = transfer(scenario.a)
    page = client.get(reverse("transfer:list", kwargs={"organization_id": scenario.a.pk})).content.decode()
    first, second = (page.index(detail_url(scenario.a, item)) for item in (waiting, wrong))
    assert first < second and "Falta aplicar" in page and "1 linha com erro" in page and "Ver erros" in page
    assert TABLE not in page  # The table goes by its name.


def test_oversized_csv_field_fails_job_with_report_and_notification(scenario):
    from skeleton.notifications.models import NotificationRecipient

    client = login(scenario.member)
    huge = "a" * (200 * 1024)
    assert upload(client, scenario.a, f"code;title\nBIG-1;{huge}\n").status_code == 302
    run_pending_jobs()
    run_pending_jobs()  # transfer.notify -> fanout
    item = transfer(scenario.a)
    assert item.state == "failed" and item.error_code == "format_csv" and item.report_key
    with system_context(reason="test:csv-error-notify", organization_id=scenario.a.pk):
        assert NotificationRecipient.objects.filter(user=scenario.member).exists()


def test_report_download_reauthorizes_table_read_permission(scenario):
    from skeleton.access.models import TablePermission

    client = login(scenario.member)
    upload(client, scenario.a, "code;title\n;Sem código\n")
    run_pending_jobs()
    item = transfer(scenario.a)
    report = reverse("transfer:report", kwargs={"organization_id": scenario.a.pk, "sysid": item.pk})
    assert client.get(report).status_code == 200
    with system_context(reason="test:report-revoke", organization_id=scenario.a.pk):
        TablePermission.objects.filter(table__model_label=TABLE, action="read").delete()
    assert client.get(report).status_code == 404


def test_upload_exceeded_returns_413_with_clear_message(scenario):
    client = login(scenario.member)
    url = reverse("transfer:import", kwargs={"organization_id": scenario.a.pk, "table_key": TABLE})
    with override_settings(SKELETON_UPLOAD_MAX_BYTES=10):
        response = client.post(url, {"file": SimpleUploadedFile("big.csv", b"code;title\n1;" + b"x" * (70 * 1024))})
    assert response.status_code == 413
    assert "limite" in response.content.decode().lower()
