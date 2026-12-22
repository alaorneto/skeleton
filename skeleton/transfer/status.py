"""Where a transfer is, in the words of the pages (#1488): its badge, its next step and why it stopped."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, ngettext

from .exports import max_rows as max_export_rows
from .models import TransferJob

State = TransferJob.State
WAITING = (State.QUEUED, State.RUNNING, State.APPLYING)


def badge(transfer: Any) -> tuple[str, str]:
    """``(state code, label)`` for ``status_badge``: the tone comes from the code."""
    if transfer.error_count and transfer.error_code in ("", "row_errors"):
        return "failed", ngettext("%(count)s linha com erro", "%(count)s linhas com erro", transfer.error_count) % {
            "count": transfer.error_count
        }
    if transfer.state == State.PREVIEWED:
        return "pending", gettext("Falta aplicar")
    if transfer.state == State.APPLYING:
        return "applying", gettext("Gravando")
    if transfer.state in WAITING:
        text = gettext("Preparando") if transfer.kind == TransferJob.Kind.EXPORT else gettext("Conferindo")
        return "running", text
    if transfer.state == State.READY:
        return "ready", gettext("Pronta")
    if transfer.state == State.APPLIED:
        return "applied", gettext("Aplicada")
    return "failed", gettext("Não concluída")


def failure_text(transfer: Any) -> str:
    """Why a transfer stopped and what to do; empty when it did not fail as a whole."""
    from .imports import max_rows as max_import_rows

    if transfer.state != State.FAILED:
        return ""
    code = transfer.error_code
    if transfer.kind == TransferJob.Kind.EXPORT:
        if code == "too_many_rows":
            return gettext("São mais de %(limit)s linhas. Filtre a lista e exporte de novo.") % {
                "limit": max_export_rows()
            }
        if code == "unavailable":
            return gettext("Você não pode mais ler estes registros, ou o filtro deixou de valer.")
        return gettext("O arquivo não ficou pronto. Peça a exportação de novo.")
    texts = {
        "too_many_rows": gettext("A planilha passa do limite de %(limit)s linhas. Divida em partes e envie cada uma.")
        % {"limit": max_import_rows()},
        "unavailable": gettext("Você não pode mais gravar neste cadastro. Fale com quem administra a organização."),
        "unknown_columns": gettext("A planilha tem colunas que este cadastro não recebe."),
        "format_encoding": gettext("O arquivo não está em UTF-8. Salve de novo como CSV UTF-8."),
        "format_empty": gettext("A planilha está vazia."),
        "format_header": gettext(
            "A primeira linha precisa ter o nome de cada coluna, sem repetir nem deixar em branco."
        ),
        "format_csv": gettext("O arquivo tem uma célula que não dá para ler. Salve de novo como CSV."),
        "row_errors": gettext("Algum registro mudou depois da conferência."),
    }
    return texts.get(code, gettext("O trabalho parou antes de terminar."))


def table_name(table_key: str) -> str:
    """The name of the table of a transfer; the audit log has its own."""
    from skeleton.records.labels import table_label
    from skeleton.system.registry import get_spec

    from .audit_export import AUDIT_KEY

    if table_key == AUDIT_KEY:
        return gettext("Auditoria")
    try:
        return table_label(get_spec(table_key))
    except (KeyError, LookupError):
        return gettext("Cadastro indisponível")
