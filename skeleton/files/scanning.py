"""Optional antivirus for attachments (#62): ``none`` or ClamAV over ``clamd`` INSTREAM.

With a scanner configured (``SKELETON_FILES_SCANNER=clamav``) an upload is born ``pending``
and the ``files.scan`` job moves it to ``available`` (clean) or ``quarantined`` (signature
found). Downloads require ``available``, so a pending or quarantined file never leaves. A
scanner that is down raises in the job: the job retries and the attachment stays pending.

The bytes stream to the scanner without any row lock (#903): the job reads the row, streams,
then locks it and writes the verdict only if its revision did not change meanwhile. A file
larger than the scanner accepts (``clamd`` ``StreamMaxLength``) gets a final verdict,
``rejected`` with ``scan_too_large``, instead of retrying forever: it never becomes available
without a scan.
"""

from __future__ import annotations

import socket
import struct
from dataclasses import dataclass
from datetime import timedelta
from typing import IO, Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.translation import gettext

SCAN_JOB = "files.scan"
RESCAN_JOB = "files.rescan_pending"
RESCAN_AFTER = timedelta(hours=1)
RESCAN_LIMIT = 500
CHUNK = 64 * 1024
TIMEOUT = 30.0


class ScannerUnavailable(Exception):
    """The scanner could not give a verdict; the job retries."""


@dataclass(frozen=True)
class Verdict:
    clean: bool
    signature: str = ""
    # The scanner refused the size (``StreamMaxLength``): a final answer, not a retry (#903).
    too_large: bool = False


TOO_LARGE_CODE = "scan_too_large"


def scanner_name() -> str:
    return str(getattr(settings, "SKELETON_FILES_SCANNER", "none") or "none")


def scanning_enabled() -> bool:
    return scanner_name() != "none"


class ClamAV:
    """``clamd`` INSTREAM over TCP (``tcp://host:3310``) or a Unix socket (``unix:///path``)."""

    def __init__(self, address: str, *, timeout: float = TIMEOUT):
        self.address = address
        self.timeout = timeout

    def _connect(self) -> socket.socket:
        parts = urlsplit(self.address)
        try:
            if parts.scheme == "tcp" and parts.hostname:
                return socket.create_connection((parts.hostname, parts.port or 3310), timeout=self.timeout)
            if parts.scheme == "unix" and parts.path and hasattr(socket, "AF_UNIX"):
                client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)  # type: ignore[attr-defined]
                client.settimeout(self.timeout)
                client.connect(parts.path)
                return client
        except OSError as exc:
            raise ScannerUnavailable(f"clamd unreachable: {type(exc).__name__}") from exc
        raise ImproperlyConfigured("SKELETON_FILES_CLAMAV_ADDRESS must be tcp://host:port or unix:///path.")

    def scan(self, stream: IO[bytes]) -> Verdict:
        try:
            with self._connect() as client:
                client.sendall(b"zINSTREAM\0")
                try:
                    while chunk := stream.read(CHUNK):
                        client.sendall(struct.pack("!I", len(chunk)) + chunk)
                    client.sendall(struct.pack("!I", 0))
                except OSError:
                    # clamd answers and closes once the stream passes StreamMaxLength: read why.
                    pass
                reply = _read_reply(client)
        except OSError as exc:
            raise ScannerUnavailable(f"clamd failed: {type(exc).__name__}") from exc
        return parse_reply(reply)


def _read_reply(client: socket.socket) -> bytes:
    reply = b""
    while not reply.endswith(b"\0") and len(reply) < 4096:
        data = client.recv(4096)
        if not data:
            break
        reply += data
    return reply


def parse_reply(reply: bytes) -> Verdict:
    """``stream: OK`` is clean; ``stream: <signature> FOUND`` is infected; anything else is no verdict."""
    text = reply.rstrip(b"\0").decode("utf-8", "replace").strip()
    if "size limit exceeded" in text.lower():
        return Verdict(clean=False, too_large=True)  # "INSTREAM size limit exceeded. ERROR"
    _, _, status = text.partition(": ")
    if status == "OK":
        return Verdict(clean=True)
    if status.endswith(" FOUND"):
        return Verdict(clean=False, signature=status.removesuffix(" FOUND").strip()[:100])
    raise ScannerUnavailable(gettext("clamd gave no verdict"))


def get_scanner() -> Any:
    name = scanner_name()
    if name == "clamav":
        address = getattr(settings, "SKELETON_FILES_CLAMAV_ADDRESS", "")
        if not address:
            raise ImproperlyConfigured("SKELETON_FILES_SCANNER=clamav needs SKELETON_FILES_CLAMAV_ADDRESS.")
        return ClamAV(address)
    raise ImproperlyConfigured(f"Unknown SKELETON_FILES_SCANNER: {name}.")


def enqueue_scan(attachment: Any) -> None:
    from skeleton.jobs.services import enqueue

    enqueue(
        SCAN_JOB,
        organization_id=attachment.organization_id,
        payload={"attachment_id": str(attachment.pk)},
        idempotency_key=f"files-scan:{attachment.pk}",
    )


def scan_attachment(*, attachment_id: str) -> str:
    """Job handler (system context of the organization): decide a pending attachment."""
    from .models import Attachment
    from .storage import open_object

    if not scanning_enabled():
        return "skipped"  # No scanner configured: the attachment stays pending (closed), nothing to retry (#277).
    # No lock while the bytes stream (#903): a slow scanner never blocks the row.
    seen = Attachment.objects.with_deleted().filter(pk=attachment_id).values("state", "revision", "storage_key").first()
    if seen is None or seen["state"] != Attachment.State.PENDING:
        return "skipped"
    with open_object(seen["storage_key"]) as stream:
        verdict = get_scanner().scan(stream)  # ScannerUnavailable: the job retries, still pending.
    attachment = Attachment.objects.with_deleted().select_for_update().filter(pk=attachment_id).first()
    if attachment is None or attachment.state != Attachment.State.PENDING or attachment.revision != seen["revision"]:
        return "skipped"  # Changed while scanning (deleted, purged or decided): a later scan decides.
    if verdict.clean:
        attachment.state, attachment.scan_result_code = Attachment.State.AVAILABLE, "clean"
    elif verdict.too_large:
        attachment.state, attachment.scan_result_code = Attachment.State.REJECTED, TOO_LARGE_CODE
    else:
        attachment.state = Attachment.State.QUARANTINED
        attachment.scan_result_code = f"infected:{verdict.signature}"[:64]
    attachment.scanned_at = timezone.now()
    attachment.save(update_fields={"state", "scan_result_code", "scanned_at"})
    return attachment.state


def rescan_pending(*, now: Any = None) -> int:
    """Job handler (periodic, system context of one organization): requeue scans of stuck attachments.

    An attachment whose ``files.scan`` job ran out of attempts while the antivirus was down
    stayed pending for good (#277). Every hour, attachments pending for more than an hour
    with no open scan job get a new one; ``scan_attachment`` ignores anything already decided.
    """
    from skeleton.jobs.models import Job
    from skeleton.jobs.services import enqueue
    from skeleton.tenancy.context import current_context

    from .models import Attachment

    if not scanning_enabled():
        return 0
    now = now or timezone.now()
    organization_id = current_context().organization_id
    open_scans = {
        str(value)
        for value in Job.all_objects.filter(
            job_type=SCAN_JOB, job_organization_id=organization_id, state__in=("queued", "running")
        ).values_list("payload__attachment_id", flat=True)
    }
    stuck = list(
        Attachment.objects.filter(state=Attachment.State.PENDING, created_at__lt=now - RESCAN_AFTER)
        .order_by("created_at", "sysid")
        .values_list("pk", flat=True)[:RESCAN_LIMIT]
    )
    created = 0
    for attachment_id in stuck:
        if str(attachment_id) in open_scans:
            continue  # The original job is still retrying.
        receipt = enqueue(
            SCAN_JOB,
            organization_id=organization_id,
            payload={"attachment_id": str(attachment_id)},
            idempotency_key=f"files-scan:{attachment_id}:{now:%Y%m%dT%H}",
        )
        created += receipt.created
    return created
