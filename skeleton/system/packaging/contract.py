"""The core's contract for reading packages (#1152): the closed manifest, documents and entrypoint.

The protocol library reads every package with the installed :class:`~skeleton_protocol.contract.Contract`.
Importing ``skeleton.system.packaging`` installs this one, so the core validates exactly as it did
before the library existed; only a process without the core (the deployment agent) keeps the
library's envelope.
"""

from skeleton_protocol.archive import app_files
from skeleton_protocol.contract import Contract

from .manifest import validate_manifest
from .suite import validate_suite_manifest

CORE = Contract("core", validate_manifest, validate_suite_manifest, app_files)
