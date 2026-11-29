"""Historical path of the record timeline (#185): it lives in ``skeleton.records.timeline`` (#927)."""

from skeleton.records.timeline import (  # noqa: F401 - re-exported for existing imports
    LIMIT,
    TimelineItem,
    TimelineSource,
    register_timeline_source,
    timeline_for,
)
