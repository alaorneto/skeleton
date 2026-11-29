"""Historical path of the health probes: they live in ``skeleton.common.health`` (#927)."""

from skeleton.common.health import (  # noqa: F401 - re-exported for settings and existing imports
    HealthProbeMiddleware,
    _cache_works,
    probe_response,
)
