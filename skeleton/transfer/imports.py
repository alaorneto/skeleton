"""CSV import with preview, validation and an error report, by job (#183).

The upload stores the file and enqueues ``transfer.import_preview``, which applies every row
through the gateway's own write path (``create_record``/``update_record``: ``write_fields``,
authorization, sequences) inside a savepoint that is always rolled back, so the preview writes
nothing and leaves no audit. After the person confirms a preview without errors,
``transfer.import_apply`` does the same in one transaction that commits only if every row
succeeds: all or nothing.

A row without ``sysid`` creates a record. A row with ``sysid`` updates it and must carry the
``revision`` the person saw; a different revision is an error of that row, never an overwrite.
Columns go by the name the person reads or by the technical one (``columns.resolve_header``);
anything other than ``sysid``, ``revision`` and the table's ``write_fields`` (never sequence,
system or access fields) refuses the whole file. Both jobs run as the requester, so a revoked
permission fails closed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from django.utils.translation import gettext

from .columns import CONTROL_COLUMNS, importable_columns  # noqa: F401  (their historical path)

PREVIEW_JOB = "transfer.import_preview"
APPLY_JOB = "transfer.import_apply"
DEFAULT_MAX_ROWS = 10_000
BATCH_SIZE = 500
# The report keeps enough of a wrong value to recognize it, never a whole text.
MAX_REPORTED_VALUE = 200
REPORT_HEADER = ("linha", "coluna", "mensagem", "valor", "registro")


def max_rows() -> int:
    return int(getattr(settings, "SKELETON_IMPORT_MAX_ROWS", DEFAULT_MAX_ROWS))


def max_bytes() -> int:
    return int(getattr(settings, "SKELETON_UPLOAD_MAX_BYTES", 10 * 1024 * 1024))


@dataclass
class Outcome:
    rows: int = 0
    # (line, column as written in the file, message, value that came, record of the line)
    errors: list[tuple[int, str, str, str, str]] = field(default_factory=list)
    fatal: str = ""
    created: int = 0
    updated: int = 0
    titles: dict[str, str] = field(default_factory=dict)  # Field name -> column as written.
    hidden: frozenset[str] = frozenset()  # Sensitive columns: the report never repeats their value.
    title_field: str = ""

    def add_error(self, line: int, column: str, message: str, values: dict[str, str] | None = None) -> None:
        values = values or {}
        known = column in self.titles
        value = values.get(column, "") if known and column not in self.hidden else ""
        self.errors.append(
            (
                line,
                self.titles.get(column, "" if column == "__all__" else column),
                message,
                value[:MAX_REPORTED_VALUE],
                values.get(self.title_field, "")[:MAX_REPORTED_VALUE],
            )
        )

    @property
    def error_lines(self) -> int:
        """How many lines need a correction (a line may have more than one error)."""
        return len({error[0] for error in self.errors})


def request_import(*, user: Any, table_key: str, upload: Any) -> Any:
    """Store the uploaded CSV and enqueue its preview in the caller's transaction."""
    import io

    from skeleton.files.storage import StorageError, put_stream
    from skeleton.records.services import record_queryset
    from skeleton.tenancy.context import current_context

    from .exports import exportable_spec, retention, transfer_key
    from .jobs import queue_stage
    from .models import TransferJob

    spec = exportable_spec(table_key)
    record_queryset(spec, user=user, action="create")
    size = getattr(upload, "size", None)
    if size is None or size > max_bytes():
        raise ValidationError({"file": gettext("O arquivo excede o limite permitido.")})
    content = upload.read()
    try:
        content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError({"file": gettext("Envie um CSV em UTF-8.")}) from None
    organization_id = current_context().organization_id
    key = transfer_key(organization_id)
    try:
        put_stream(key, io.BytesIO(content), max_bytes=max_bytes())
    except StorageError:
        raise ValidationError({"file": gettext("Não foi possível guardar o arquivo.")}) from None
    transfer = TransferJob(
        organization_id=organization_id,
        requester=user,
        kind=TransferJob.Kind.IMPORT,
        table_key=table_key,
        file_key=key,
        filename=(getattr(upload, "name", "") or "import.csv")[:255],
        expires_at=timezone.now() + retention(),
    )
    queue_stage(transfer, PREVIEW_JOB, user)
    return transfer


def confirm_import(*, user: Any, transfer: Any) -> Any:
    """Queue the application of a preview without errors (state check under row lock)."""
    from .jobs import queue_stage
    from .models import TransferJob

    locked = TransferJob.objects.select_for_update().filter(pk=transfer.pk, requester=user).first()
    if locked is None or locked.kind != TransferJob.Kind.IMPORT or locked.expires_at <= timezone.now():
        raise PermissionDenied("Unknown transfer.")
    if locked.state != TransferJob.State.PREVIEWED or locked.error_count:
        raise ValidationError(gettext("Só uma prévia sem erros pode ser aplicada."))
    locked.state = TransferJob.State.APPLYING
    queue_stage(locked, APPLY_JOB, user)
    return locked


def cell_value(model: Any, name: str, raw: str) -> Any:
    """CSV text to what the write path expects (booleans as bool, blanks as None when nullable)."""
    model_field = model._meta.get_field(name)
    if isinstance(model_field, models.CharField | models.TextField):
        return raw
    if raw.strip() == "":
        return None
    if isinstance(model_field, models.BooleanField):
        lowered = raw.strip().lower()
        if lowered in {"true", "1", "sim", "yes"}:
            return True
        if lowered in {"false", "0", "não", "nao", "no"}:
            return False
        raise ValidationError({name: gettext("Escreva sim ou não.")})
    return raw.strip()


def _messages(error: ValidationError) -> list[tuple[str, str]]:
    if hasattr(error, "error_dict"):
        return [(name, str(message)) for name, items in error.message_dict.items() for message in items]
    return [("", str(message)) for message in error.messages]


def _write_one(*, user: Any, spec: Any, values: dict[str, str], data: dict[str, Any]) -> bool:
    """Write one row through the gateway; True when it created a record."""
    from skeleton.records.services import create_record, record_queryset, update_record

    sysid = (values.get("sysid") or "").strip()
    if not sysid:
        create_record(spec, user=user, data=data)
        return True
    try:
        identifier = UUID(sysid)
    except ValueError:
        raise ValidationError({"sysid": gettext("Copie o identificador da exportação, sem alterar.")}) from None
    revision = (values.get("revision") or "").strip()
    if not revision.isdigit():
        raise ValidationError({"revision": gettext("Copie a versão do registro que veio na exportação.")})
    record = record_queryset(spec, user=user, action="update").filter(pk=identifier).first()
    if record is None:
        raise ValidationError({"sysid": gettext("Este registro não existe mais ou você não pode alterá-lo.")})
    if record.revision != int(revision):
        raise ValidationError(
            {"revision": gettext("O registro mudou depois da exportação. Exporte de novo e refaça a mudança.")}
        )
    update_record(record, spec, user=user, data=data)
    return False


def _record_row_error(outcome: Outcome, line: int, values: dict[str, str], error: Exception) -> None:
    from skeleton.common.exceptions import ConcurrentUpdate, RecordSealed

    if isinstance(error, ValidationError):
        for column, message in _messages(error):
            outcome.add_error(line, column, message, values)
    elif isinstance(error, RecordSealed):
        # A sealed record (#527) is a row error, never the end of the job.
        message = gettext("O registro está selado e não pode mais ser alterado.")
        outcome.add_error(line, "record_sealed", message, values)
    elif isinstance(error, PermissionDenied | ConcurrentUpdate):
        outcome.add_error(line, "", gettext("Você não pode gravar este registro, ou ele acabou de mudar."), values)
    elif isinstance(error, IntegrityError):
        outcome.add_error(
            line, "", gettext("Os dados desta linha conflitam com os de um registro que já existe."), values
        )
    else:
        raise error


def _apply_batch(
    *, user: Any, spec: Any, prepared: list[tuple[int, dict[str, str], dict[str, Any]]], outcome: Outcome
) -> None:
    """Apply a batch of up to ``BATCH_SIZE`` rows in one savepoint; replay row-by-row only on failure (#905)."""
    from skeleton.common.exceptions import ConcurrentUpdate, RecordSealed

    if not prepared:
        return
    row_errors = (ValidationError, RecordSealed, PermissionDenied, ConcurrentUpdate, IntegrityError)
    try:
        with transaction.atomic():
            created = sum(
                _write_one(user=user, spec=spec, values=values, data=data) for _line, values, data in prepared
            )
        outcome.created += created
        outcome.updated += len(prepared) - created
        return
    except row_errors:
        pass
    for line, values, data in prepared:
        try:
            with transaction.atomic():
                created = _write_one(user=user, spec=spec, values=values, data=data)
        except row_errors as error:
            _record_row_error(outcome, line, values, error)
        else:
            outcome.created += created
            outcome.updated += not created


def _apply_rows(*, user: Any, spec: Any, header: list[str], rows: Any, outcome: Outcome) -> None:
    from .csvio import CsvFormatError

    model = spec.model
    columns = importable_columns(spec)
    limit = max_rows()
    batch: list[tuple[int, dict[str, str], dict[str, Any]]] = []
    line = 1
    try:
        for line, row in enumerate(rows, start=2):
            outcome.rows += 1
            if outcome.rows > limit:
                outcome.fatal = "too_many_rows"
                return
            if len(row) != len(header):
                outcome.add_error(
                    line,
                    "",
                    gettext("A linha tem %(found)s colunas; o cabeçalho tem %(expected)s.")
                    % {"found": len(row), "expected": len(header)},
                )
                continue
            values = dict(zip(header, row, strict=True))
            try:
                data = {name: cell_value(model, name, values[name]) for name in columns if name in values}
            except ValidationError as error:
                _record_row_error(outcome, line, values, error)
                continue
            batch.append((line, values, data))
            if len(batch) >= BATCH_SIZE:
                _apply_batch(user=user, spec=spec, prepared=batch, outcome=outcome)
                batch.clear()
        if batch:
            _apply_batch(user=user, spec=spec, prepared=batch, outcome=outcome)
    except CsvFormatError as error:
        outcome.fatal = f"format_{error}"
        outcome.add_error(line + 1, "", gettext("Arquivo CSV inválido ou campo acima do limite permitido."))


def _process(*, user: Any, transfer: Any) -> tuple[Any, Outcome]:
    from skeleton.files.storage import open_object
    from skeleton.records.labels import record_title_field

    from .columns import resolve_header
    from .csvio import CsvFormatError, read_csv
    from .exports import exportable_spec

    outcome = Outcome()
    try:
        spec = exportable_spec(transfer.table_key)
    except PermissionDenied:
        outcome.fatal = "unavailable"
        return None, outcome
    with open_object(transfer.file_key) as stream:
        content = stream.read()
    try:
        header, rows = read_csv(content)
    except CsvFormatError as error:
        outcome.fatal = f"format_{error}"
        return spec, outcome
    written = header
    header, unknown = resolve_header(spec, written)
    if unknown:
        outcome.fatal = "unknown_columns"
        for name in unknown:
            outcome.add_error(1, name, gettext("Este cadastro não recebe esta coluna. Apague a coluna da planilha."))
        return spec, outcome
    if len(set(header)) != len(header):
        outcome.fatal = "format_header"  # The same column twice, once by each of its names.
        return spec, outcome
    outcome.titles = dict(zip(header, written, strict=True))
    outcome.hidden = frozenset(spec.sensitive_fields)
    title = record_title_field(spec)
    outcome.title_field = title if title and title not in outcome.hidden else ""
    try:
        _apply_rows(user=user, spec=spec, header=header, rows=rows, outcome=outcome)
    except PermissionDenied:
        outcome.fatal = "unavailable"
    return spec, outcome


def _store_report(transfer: Any, outcome: Outcome) -> None:
    import io

    from skeleton.files.storage import put_stream

    from .csvio import write_csv
    from .exports import MAX_EXPORT_BYTES, transfer_key

    if not outcome.errors:
        return
    key = transfer_key(transfer.organization_id)
    content = write_csv(REPORT_HEADER, outcome.errors)
    put_stream(key, io.BytesIO(content), max_bytes=MAX_EXPORT_BYTES)
    if transfer.report_key:
        from skeleton.files.storage import delete

        old = transfer.report_key
        transaction.on_commit(lambda: delete(old))
    transfer.report_key = key


def _finish(transfer: Any, outcome: Outcome, *, success_state: str) -> None:
    from .models import TransferJob

    _store_report(transfer, outcome)
    transfer.row_count = min(outcome.rows, max_rows())
    transfer.error_count = outcome.error_lines
    transfer.created_count, transfer.updated_count = outcome.created, outcome.updated
    if outcome.fatal:
        transfer.state, transfer.error_code = TransferJob.State.FAILED, outcome.fatal
    elif outcome.errors and success_state == TransferJob.State.APPLIED:
        transfer.state, transfer.error_code = TransferJob.State.FAILED, "row_errors"
    else:
        transfer.state = success_state
    transfer.save(
        update_fields={
            "report_key",
            "row_count",
            "error_count",
            "created_count",
            "updated_count",
            "state",
            "error_code",
        }
    )
    from skeleton.jobs.services import enqueue

    from .exports import NOTIFY_JOB

    enqueue(NOTIFY_JOB, organization_id=transfer.organization_id, payload={"transfer_id": transfer.pk})


class _Rollback(Exception):
    pass


def run_preview(*, actor: Any, transfer_id: Any) -> None:
    """Job handler: validate every row in a savepoint that is always rolled back."""
    from .models import TransferJob

    transfer = TransferJob.objects.select_for_update().filter(pk=transfer_id, requester=actor).first()
    if transfer is None or transfer.state != TransferJob.State.QUEUED:
        return
    outcome = Outcome()
    try:
        with transaction.atomic():
            _spec, outcome = _process(user=actor, transfer=transfer)
            raise _Rollback
    except _Rollback:
        pass
    _finish(transfer, outcome, success_state=TransferJob.State.PREVIEWED)


def run_apply(*, actor: Any, transfer_id: Any) -> None:
    """Job handler: apply every row in one savepoint, kept only when no row failed."""
    from .models import TransferJob

    transfer = TransferJob.objects.select_for_update().filter(pk=transfer_id, requester=actor).first()
    if transfer is None or transfer.state != TransferJob.State.APPLYING:
        return
    outcome = Outcome()
    try:
        with transaction.atomic():
            _spec, outcome = _process(user=actor, transfer=transfer)
            if outcome.fatal or outcome.errors:
                raise _Rollback
    except _Rollback:
        pass
    _finish(transfer, outcome, success_state=TransferJob.State.APPLIED)
