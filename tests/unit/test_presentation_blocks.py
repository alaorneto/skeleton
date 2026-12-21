"""The blocks of a presentation page (#1473) and the landing page of a document (#1472), without a database."""

import pytest
from django.core.exceptions import ValidationError
from django.template.loader import render_to_string

from skeleton.common.page_blocks import BLOCK_LABELS, BLOCK_TYPES, FIELDS, PageState, validate_page
from skeleton.web import page_editor

ITEM = {"title": "Um", "text": "Descrição"}
BLOCKS = [
    {"type": "hero", "title": "Olá", "button_label": "Assinar", "button_url": "/organizations/new/"},
    {"type": "features", "heading": "", "items": [ITEM, {"title": "<b>Dois</b>", "text": "Texto"}]},
    {"type": "steps", "items": [ITEM]},
    {"type": "stats", "items": [{"title": "24 h", "text": "de atendimento"}]},
    {"type": "quote", "body": "Mudou o nosso dia.", "author": "Ana", "role": "Diretora"},
    {"type": "faq", "items": [{"title": "Tem fidelidade?", "text": "Não."}]},
    {"type": "cta", "title": "Vamos?", "body": "", "button_label": "Falar", "button_url": "https://example.org/"},
    {"type": "plans", "heading": "", "addons": True},
]


def page(*blocks, **extra):
    return {"version": 1, "blocks": list(blocks), **extra}


def refused(document, kind="platform_home", **kwargs):
    with pytest.raises(ValidationError) as error:
        validate_page(document, kind=kind, **kwargs)
    return set(error.value.error_dict)


def test_every_new_block_is_valid_and_drawn_as_text():
    document = validate_page(page(*BLOCKS), kind="platform_home")
    offer = {"name": "Básico", "price": "R$ 9,00", "signup_url": "/x/?bundle=b", "apps": [{"app_name": "Agenda"}]}
    html = render_to_string(
        "skeleton/web/pages/blocks.html", {"blocks": document["blocks"], "offers": {"packages": [offer], "addons": []}}
    )
    assert "&lt;b&gt;Dois&lt;/b&gt;" in html and "<b>Dois" not in html
    assert "<details" in html and "<blockquote" in html and "<ol" in html
    assert 'href="/organizations/new/"' in html and 'rel="noopener noreferrer"' in html
    assert "R$ 9,00" in html and "Agenda" in html and 'href="/x/?bundle=b"' in html
    empty = render_to_string("skeleton/web/pages/blocks.html", {"blocks": document["blocks"][-1:], "offers": {}})
    assert "<section" not in empty  # Nothing to contract, nothing to show.


def test_refusals_name_the_field(subtests):
    cases = {
        "no item": ({"type": "features", "items": []}, "blocks.0.items"),
        "too many": ({"type": "stats", "items": [ITEM] * 7}, "blocks.0.items"),
        "item without text": ({"type": "faq", "items": [{"title": "a"}]}, "blocks.0.items.0.text"),
        "item with another key": ({"type": "faq", "items": [{**ITEM, "url": "/"}]}, "blocks.0.items.0.url"),
        "button without address": ({"type": "hero", "title": "a", "button_label": "b"}, "blocks.0.button_url"),
        "address without button": ({"type": "hero", "title": "a", "button_url": "/"}, "blocks.0.button_label"),
        "script address": (
            {"type": "cta", "title": "a", "button_label": "b", "button_url": "javascript:x"},
            "blocks.0.button_url",
        ),
    }
    for case, (block, key) in cases.items():
        with subtests.test(case=case):
            assert key in refused(page(block))
    with subtests.test(case="plans are only of the platform"):
        assert "blocks.0.type" in refused(page({"type": "plans"}), kind="organization_public")


def test_the_landing_page_of_a_document(subtests):
    landing = {"key": "app:demo:aurora", "values": {"headline": "Oi", "flag": True}}
    assert validate_page(page(landing=landing), kind="platform_home")["landing"] == landing
    assert "landing" not in validate_page(page(BLOCKS[0], landing=None), kind="platform_home")
    assert PageState({"version": 1, "blocks": [], "landing": landing}).landing == landing
    assert PageState({"version": 1, "blocks": []}).landing is None
    bad = {
        "key": {"key": "../etc", "values": {}},
        "extra": {**landing, "html": "<p>"},
        "value": {"key": landing["key"], "values": {"headline": ["x"]}},
        "name": {"key": landing["key"], "values": {"Head": "x"}},
        "control": {"key": landing["key"], "values": {"headline": "\x00"}},
        "many": {"key": landing["key"], "values": {f"f{i}": "" for i in range(41)}},
    }
    for case, value in bad.items():
        with subtests.test(case=case):
            assert refused(page(landing=value)) == {"landing"}
    with subtests.test(case="internal home"):
        assert "landing" in refused(page({"type": "apps"}, landing=landing), kind="organization_home")


def test_the_editor_turns_lines_into_items_and_back():
    form_class = page_editor.block_form_class("features")
    form = form_class({"heading": "", "items": "Um | Descrição\n\nDois | a | b", "revision": "1"})
    assert form.is_valid()
    block = page_editor._block_from("features", form.cleaned_data)
    assert block["items"] == [ITEM, {"title": "Dois", "text": "a | b"}]
    assert page_editor._initial(block)["items"] == "Um | Descrição\nDois | a | b"
    assert page_editor.summary(block, {}) == "Um, Dois"


def test_every_type_has_a_label_a_template_and_fields():
    from django.template.loader import get_template

    for block_type in {name for types in BLOCK_TYPES.values() for name in types}:
        assert BLOCK_LABELS[block_type] and block_type in FIELDS
        get_template(f"skeleton/web/pages/block-{block_type}.html")
