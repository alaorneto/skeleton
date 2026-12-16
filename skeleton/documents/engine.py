"""The PDF engine of printable documents (#1183): WeasyPrint, loaded only when a document renders.

WeasyPrint is the optional extra ``django-skeleton[pdf]`` and needs Pango and HarfBuzz from the
system (docs/deployment.md). No module of the core imports it at module level: without the extra,
or without the system libraries (the import then raises ``OSError``), the core starts as usual and
only the rendering of a document fails, with :class:`EngineUnavailable`.
"""

from __future__ import annotations

from types import ModuleType

__all__ = ["EngineUnavailable", "available", "load", "reads_webp"]

_loaded: ModuleType | None = None


class EngineUnavailable(RuntimeError):
    """WeasyPrint or the system libraries it needs are not installed."""


def load() -> ModuleType:
    """Return the ``weasyprint`` module, or raise :class:`EngineUnavailable`."""
    global _loaded
    if _loaded is None:
        try:
            import weasyprint
        except (ImportError, OSError) as exc:
            raise EngineUnavailable(
                "The PDF engine is not installed: install django-skeleton[pdf] and the system "
                "libraries Pango and HarfBuzz (docs/deployment.md)."
            ) from exc
        _loaded = weasyprint
    return _loaded


def available() -> bool:
    """Whether a document can be rendered here."""
    try:
        load()
    except EngineUnavailable:
        return False
    return True


def reads_webp() -> bool:
    """Whether the engine decodes WebP: WeasyPrint reads raster images with Pillow (#1391)."""
    try:
        from PIL import features
    except ImportError:
        return False
    return bool(features.check("webp"))
