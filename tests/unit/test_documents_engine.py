"""The PDF engine of printable documents is optional and loaded only when used (#1183)."""

from __future__ import annotations

import ast
import builtins
from pathlib import Path

import pytest

from skeleton.documents import engine

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def fresh_engine(monkeypatch):
    monkeypatch.setattr(engine, "_loaded", None)


@pytest.mark.parametrize("error", [ImportError("no module"), OSError("cannot load library 'pango'")])
def test_missing_engine_is_reported_without_raising(fresh_engine, monkeypatch, error):
    real_import = builtins.__import__

    def refusing_import(name, *args, **kwargs):
        if name == "weasyprint":
            raise error
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", refusing_import)
    assert engine.available() is False
    with pytest.raises(engine.EngineUnavailable, match="django-skeleton\\[pdf\\]"):
        engine.load()


def test_no_core_module_imports_the_engine_at_module_level():
    offenders = []
    for path in (ROOT / "skeleton").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(name.split(".")[0] == "weasyprint" for name in names):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


@pytest.mark.needs_pdf_engine
def test_the_engine_renders_a_pdf():
    weasyprint = engine.load()
    pdf = weasyprint.HTML(string="<p>olá</p>").write_pdf()
    assert pdf.startswith(b"%PDF-")
