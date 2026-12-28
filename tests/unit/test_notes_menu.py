"""The notes example declares a menu icon even without a suite."""

import json
from pathlib import Path


def test_notes_menu_icon():
    path = Path(__file__).resolve().parents[2] / "examples/notes/manifest.json"
    menu = json.loads(path.read_text(encoding="utf-8"))["runtime"]["navigation"]
    assert menu[0].get("icon") == "files"
