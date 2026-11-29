"""CSV format of exports and imports (#182, #183): UTF-8 with BOM, ``;``, ISO 8601, decimal point.

Opened by Excel in pt-BR without the import wizard, and read back by the import unchanged.
A text cell starting with ``=``, ``+``, ``-``, ``@``, tab or carriage return gets a leading
apostrophe, so a spreadsheet never evaluates it as a formula (CSV injection); numbers, dates
and booleans are written as values and never prefixed. The reader accepts ``;`` or ``,``,
detected from the header, and strips the apostrophe the writer added.
"""

from __future__ import annotations

import csv
import io
import tempfile
from collections.abc import Iterable, Iterator
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

BOM = "﻿"
DELIMITER = ";"
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
# Explicit field size limit (128 KiB): fields above this raise csv.Error -> CsvFormatError (#905).
MAX_CSV_FIELD_SIZE = 128 * 1024
SPOOL_MAX_BYTES = 1024 * 1024


def _needs_formula_escape(text: str) -> bool:
    """True when ``text`` starts with a formula trigger or apostrophes followed by one (bijective, #905)."""
    return bool(text) and text.lstrip("'").startswith(FORMULA_START)


def cell(value: Any) -> str:
    """One value as CSV text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Decimal | int | float):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    text = str(value)
    return "'" + text if _needs_formula_escape(text) else text


def _unescape_cell(value: str) -> str:
    """Undo the single apostrophe added by ``cell`` without corrupting user-entered ``'=...``."""
    if value.startswith("'") and value.lstrip("'").startswith(FORMULA_START):
        return value[1:]
    return value


def write_csv(header: Iterable[str], rows: Iterable[Iterable[Any]]) -> bytes:
    buffer = io.StringIO()
    buffer.write(BOM)
    writer = csv.writer(buffer, delimiter=DELIMITER, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(list(header))
    for row in rows:
        writer.writerow([cell(value) for value in row])
    return buffer.getvalue().encode("utf-8")


def write_csv_stream(
    header: Iterable[str], rows: Iterable[Iterable[Any]]
) -> tuple[tempfile.SpooledTemporaryFile[bytes], int]:
    """Stream CSV rows into a spooled temporary file (never buffering all rows in RAM, #905)."""
    spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_MAX_BYTES, mode="w+b")
    wrapper = io.TextIOWrapper(spool, encoding="utf-8", newline="")
    count = 0
    try:
        wrapper.write(BOM)
        writer = csv.writer(wrapper, delimiter=DELIMITER, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
        writer.writerow(list(header))
        for row in rows:
            writer.writerow([cell(value) for value in row])
            count += 1
        wrapper.flush()
    except BaseException:
        wrapper.detach()
        spool.close()
        raise
    wrapper.detach()
    spool.seek(0)
    return spool, count


class CsvFormatError(ValueError):
    pass


def read_csv(content: bytes) -> tuple[list[str], Iterator[list[str]]]:
    """Header and rows of an uploaded CSV; ``;`` or ``,`` chosen by the header line."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvFormatError("encoding") from None
    csv.field_size_limit(MAX_CSV_FIELD_SIZE)
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") >= first.count(",") else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration:
        raise CsvFormatError("empty") from None
    except csv.Error:
        raise CsvFormatError("csv") from None
    header = [name.strip() for name in header]
    if not header or any(not name for name in header) or len(set(header)) != len(header):
        raise CsvFormatError("header")

    def rows() -> Iterator[list[str]]:
        try:
            for row in reader:
                if not any(value.strip() for value in row):
                    continue
                yield [_unescape_cell(value) for value in row]
        except csv.Error:
            raise CsvFormatError("csv") from None

    return header, rows()
