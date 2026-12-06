"""Historical path of :mod:`skeleton_protocol.release` (#1152): the same module object.

The protocol library holds this code so the deployment agent reads it without the core. This
path stays for the code and the apps that import it; patches and private names reach the
library's module, because the name is bound to it.
"""

import sys
from typing import TYPE_CHECKING

import skeleton_protocol.release as _module

if TYPE_CHECKING:
    from skeleton_protocol.release import *  # noqa: F403

sys.modules[__name__] = _module
