"""Result messages close on their "X" and leave by themselves after 30 seconds (#1120)."""

import re
from pathlib import Path

from django.template.loader import render_to_string

SITE_JS = Path(__file__).resolve().parents[2] / "skeleton/web/static/skeleton/web/site.js"


class Message:
    def __init__(self, text, level, tags):
        self.text, self.level, self.tags = text, level, tags

    def __str__(self):
        return self.text


def test_each_message_has_a_close_button_shown_only_with_javascript(subtests):
    html = render_to_string(
        "skeleton/web/components/messages.html",
        {"messages": [Message("Salvo.", 25, "success"), Message("Falhou <b>x</b>.", 40, "error")]},
    )
    items = re.findall(r'<div role="status" class="message [a-z]+" data-flash>.*?</button></div>', html, re.S)
    with subtests.test("one per message, with its button"):
        assert len(items) == 2
        for item in items:
            assert 'data-flash-close data-nojs-hide aria-label="Fechar mensagem"' in item
            assert 'class="message-close"' in item and 'type="button"' in item
    with subtests.test("the text stays escaped"):
        assert "Falhou &lt;b&gt;x&lt;/b&gt;." in html
    with subtests.test("the list is out of the initial focus"):
        assert "data-flash-messages data-no-initial-focus" in html


def test_without_messages_nothing_is_drawn():
    assert "data-flash" not in render_to_string("skeleton/web/components/messages.html", {"messages": []})


def test_the_script_closes_after_30_seconds_and_waits_on_pointer_or_focus():
    script = SITE_JS.read_text(encoding="utf-8")
    block = script[script.index("// Result messages (#1120)") :]
    assert "const flashDelay = 30000;" in block
    for event in ('"mouseenter", wait', '"focusin", wait', '"mouseleave", run', '"focusout"'):
        assert event in block
    assert 'querySelector("[data-flash-close]")' in block
