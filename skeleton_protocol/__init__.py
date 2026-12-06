"""The protocol shared by the core and the deployment agent (#1152), without Django.

Signed packages (``.skapp``, ``.sksuite``, release packages), signed indexes, Ed25519 trust,
the stable envelope of manifests, the deployment document, versions and ranges, dependency
resolution, the control socket client and the instance configuration store. Nothing here
imports Django nor ``skeleton``: the agent installs this library without the core.

Compatibility: within a major of the library a change is additive and tolerant (a new optional
field, never a new meaning for an old one), so an agent reads the formats of later releases of
the same major. The core keeps its historical import paths as aliases of these modules.
"""
