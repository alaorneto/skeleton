"""Bundles of apps (#714): the names before #1032, kept for existing imports.

The packages of the product and of each organization (base package and add-ons) live in
``skeleton.system.product_packages``; this module only re-exports the names used before.
"""

from __future__ import annotations

from .product_packages import (
    BUNDLE_REASON,
    FIELDS,
    BundlePreview,
    _lock_apps,
    _ordered,
    apply_bundle,
    assign_bundle,
    bundle_apps,
    bundle_change_preview,
    bundle_of,
    record_bundle,
    save_bundle,
)

__all__ = [
    "BUNDLE_REASON",
    "FIELDS",
    "BundlePreview",
    "_lock_apps",
    "_ordered",
    "apply_bundle",
    "assign_bundle",
    "bundle_apps",
    "bundle_change_preview",
    "bundle_of",
    "record_bundle",
    "save_bundle",
]
