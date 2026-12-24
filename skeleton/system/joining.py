"""The core's path to :mod:`skeleton_protocol.joining` (#1530): the same module object."""

import sys
from typing import TYPE_CHECKING

import skeleton_protocol.joining as _module

if TYPE_CHECKING:
    from skeleton_protocol.joining import *  # noqa: F403

sys.modules[__name__] = _module
