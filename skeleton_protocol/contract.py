"""Which rules validate a manifest while a package is read (#1152).

The archive, release, suite and index formats are the same for every reader; what a manifest may
contain beyond its envelope is decided by the release that defines it. A :class:`Contract`
carries those rules:

- :data:`ENVELOPE`, the default, checks the stable envelope (:mod:`skeleton_protocol.envelope`)
  and keeps the other fields. The deployment agent reads packages with it and asks the release
  for the full validation (``plan-check``, #1144) before it acts on them.
- The core installs its own contract on import (``skeleton.system.packaging``): the closed
  manifest, the required documents and the app entrypoint, exactly as before the split.

Every reading function takes ``contract=None``: the installed contract.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .envelope import validate_envelope, validate_suite_envelope


def _no_app_files(manifest: dict, archive: Any, files: dict, documents: dict) -> None:
    """The envelope leaves the documents and the entrypoint of an app to the release (#1144)."""


@dataclass(frozen=True)
class Contract:
    name: str
    manifest: Callable[[Any], dict]
    suite: Callable[[Any], dict]
    app_files: Callable[[dict, Any, dict, dict], None] = _no_app_files


ENVELOPE = Contract("envelope", validate_envelope, validate_suite_envelope)

_installed: list[Contract] = []


def install(contract: Contract) -> None:
    """Make ``contract`` the default of this process; the core installs its own once."""
    if not isinstance(contract, Contract):
        raise TypeError("A Contract is required.")
    _installed[:] = [contract]


def current(contract: Contract | None = None) -> Contract:
    """``contract`` when given, else the installed one, else :data:`ENVELOPE`."""
    if contract is not None:
        return contract
    return _installed[0] if _installed else ENVELOPE
