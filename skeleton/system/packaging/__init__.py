"""Packaging of the core: the formats live in :mod:`skeleton_protocol` (#1152).

Importing this package installs the core's contract (:mod:`.contract`), so every package the
core reads is validated with the closed manifest of this release.
"""

from skeleton_protocol.contract import install as _install

from .contract import CORE as _CORE

_install(_CORE)
