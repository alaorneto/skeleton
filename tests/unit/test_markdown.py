"""The closed Markdown dialect (#824): pure, no database.

``tests/fixtures/markdown/corpus.json`` is shared with the browser editor
(``frontend/tests``): both parsers must turn each entry into the same HTML.
"""

import json
import re
from pathlib import Path

import pytest
from django.template import Context, Template

from skeleton.common.markdown import (
    FEATURES,
    LINK_REL,
    MAX_SOURCE_LENGTH,
    MarkdownError,
    MarkdownTooLong,
    image_sources,
    is_allowed_link,
    organization_images,
    render_html,
    to_plain_text,
    validate_features,
)

CORPUS = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "markdown" / "corpus.json").read_text("utf-8"))
ATTACKS = (
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    '<a href="javascript:alert(1)">x</a>',
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt:alert(1))",
    "[x](java&#x73;cript:alert(1))",
    "[x](&#106;avascript:alert(1))",
    "[x](data:text/html;base64,PHNjcmlwdD4=)",
    "[x](vbscript:msgbox(1))",
    "[x](//evil.test/a)",
    "[x](/\\evil.test)",
    "[x](https:/evil.test)",
    '[x](https://ok.test "a\\" onmouseover=\\"alert(1)")',
    "![x](https://evil.test/pixel.png)",
    "<https://evil.test>",
    "[x]: javascript:alert(1)\n\n[x]",
    "`<script>`",
    "**<b onclick=alert(1)>x</b>**",
)


@pytest.mark.parametrize("case", CORPUS, ids=[case["name"] for case in CORPUS])
def test_corpus(case):
    organization = case.get("image_organization")
    image_src = organization_images(organization) if organization else None
    assert render_html(case["markdown"], features=case.get("features"), image_src=image_src) == case["html"]


@pytest.mark.parametrize("source", ATTACKS)
def test_nothing_typed_becomes_active_markup(source):
    html = render_html(source)
    assert not re.search(r"<(?!/?(p|br|strong|em|u|s|code|a|ul|ol|li|h[1-3]|blockquote)\b)", html), html
    assert "<img" not in html
    assert "onerror=" not in html.replace("onerror=alert(1)&gt;", "")
    for href in re.findall(r'href="([^"]*)"', html):
        assert href.startswith("https://") or (href.startswith("/") and not href.startswith("//")), href
    for anchor in re.findall(r"<a [^>]*>", html):
        assert re.fullmatch(r'<a( (href|title|rel)="[^"]*")+>', anchor), anchor


def test_links_carry_rel_and_keep_their_label_when_refused():
    assert render_html("[a](https://exemplo.test)") == (
        f'<p><a href="https://exemplo.test" rel="{LINK_REL}">a</a></p>\n'
    )
    assert render_html("[rótulo](javascript:x)").startswith("<p>[rótulo]")


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://exemplo.test", True),
        ("HTTPS://exemplo.test/a", True),
        ("/o/x/", True),
        ("https://", False),
        ("http://exemplo.test", False),
        ("//evil.test", False),
        ("/\\evil.test", False),
        ("mailto:a@b.test", False),
        ("javascript:alert(1)", False),
        ("https://exemplo.test/\na", False),
        ("relativo", False),
        ("", False),
    ],
)
def test_link_targets(url, allowed):
    assert is_allowed_link(url) is allowed


def test_features_are_canonical_and_closed():
    assert validate_features(None) == FEATURES
    assert validate_features(["link", "emphasis"]) == ("emphasis", "link")
    assert validate_features([]) == ()
    with pytest.raises(MarkdownError, match="Unknown"):
        validate_features(["emphasis", "table"])
    with pytest.raises(MarkdownError, match="Repeated"):
        validate_features(["emphasis", "emphasis"])
    with pytest.raises(MarkdownError, match="sequence"):
        validate_features("emphasis")


def test_each_feature_is_off_unless_requested():
    samples = {
        "emphasis": ("**a**", "<strong>"),
        "underline": ("++a++", "<u>"),
        "strike": ("~~a~~", "<s>"),
        "code": ("`a`", "<code>"),
        "heading": ("# a", "<h1>"),
        "lists": ("- a", "<ul>"),
        "quote": ("> a", "<blockquote>"),
        "link": ("[a](https://exemplo.test)", "<a "),
    }
    assert set(samples) == set(FEATURES)
    for feature, (source, tag) in samples.items():
        assert tag in render_html(source, features=[feature]), feature
        others = [name for name in FEATURES if name != feature]
        assert tag not in render_html(source, features=others), feature


def test_headings_stop_at_level_three():
    assert render_html("###### a") == "<h3>a</h3>\n"


def test_length_limit():
    assert render_html("a" * MAX_SOURCE_LENGTH).startswith("<p>")
    with pytest.raises(MarkdownTooLong):
        render_html("a" * (MAX_SOURCE_LENGTH + 1))
    with pytest.raises(MarkdownError):
        render_html(None)


def test_deep_nesting_stays_bounded():
    html = render_html("> " * 200 + "a")
    assert html.count("<blockquote>") <= 20


def test_plain_text():
    source = "# Título\n- **a** ++b++\n- `c`\n\nlinha\noutra [l](https://exemplo.test)"
    assert to_plain_text(source) == "Título\na b\nc\nlinha outra l"
    assert to_plain_text("**a**", features=[]) == "**a**"
    assert to_plain_text("") == ""


def _template(source, **context):
    return Template("{% load skeleton_markdown %}" + source).render(Context(context))


def test_markdown_filter():
    assert _template("{{ v|markdown }}", v="**a** <b>") == (
        '<div class="markdown"><p><strong>a</strong> &lt;b&gt;</p>\n</div>'
    )
    assert _template('{{ v|markdown:"lists" }}', v="**a**") == '<div class="markdown"><p>**a**</p>\n</div>'
    assert _template("{{ v|markdown }}", v="") == ""
    assert _template("{{ v|markdown }}", v=None) == ""


def test_markdown_filter_shows_a_too_long_value_as_escaped_text():
    value = "<b>x</b>\n" + "a" * MAX_SOURCE_LENGTH
    html = _template("{{ v|markdown }}", v=value)
    assert html.startswith('<div class="markdown">&lt;b&gt;x&lt;/b&gt;<br>')


def test_markdown_filter_refuses_an_unknown_feature():
    with pytest.raises(MarkdownError):
        _template('{{ v|markdown:"tables" }}', v="a")


def test_markdown_plain_filter_is_autoescaped():
    assert _template("{{ v|markdown_plain }}", v="**<b>** x") == "&lt;b&gt; x"


def test_headings_give_unique_ascii_anchors_and_render_ids():
    """#1278: the table of contents of a help article, from its headings, without changing the dialect."""
    from skeleton.common.markdown import Heading, headings, render_html

    text = "# Primeiros passos\n\n## Configuração\n\n## Configuração\n\n#### Fundo <b>\n\n## Configuração-2\n"
    found = headings(text)
    assert found == (
        Heading(1, "Primeiros passos", "secao-primeiros-passos"),
        Heading(2, "Configuração", "secao-configuracao"),
        Heading(2, "Configuração", "secao-configuracao-2"),
        Heading(3, "Fundo <b>", "secao-fundo-b"),  # Clamped to h3; the text stays text.
        Heading(2, "Configuração-2", "secao-configuracao-2-2"),
    )
    html = render_html(text, anchors=True)
    assert '<h2 id="secao-configuracao-2">' in html and "&lt;b&gt;" in html and "<b>" not in html
    assert "id=" not in render_html(text)  # Without anchors the output is the one it always was.
    assert headings(text, features=("emphasis",)) == ()  # No heading feature: no heading.
    assert headings("# !!!")[0].anchor == "secao-topico"


ORG = "11111111-1111-4111-8111-111111111111"
IMAGE = "22222222-2222-4222-8222-222222222222"
IMAGE_PATH = f"/o/{ORG}/images/{IMAGE}/"
REFUSED_IMAGES = (
    "https://evil.test/pixel.png",
    "//evil.test/pixel.png",
    "data:image/png;base64,AAAA",
    "javascript:alert(1)",
    "/o/33333333-3333-4333-8333-333333333333/images/22222222-2222-4222-8222-222222222222/",
    f"/o/{ORG}/images/{IMAGE}/../../x/",
    f"/o/{ORG}/files/{IMAGE}/",
    f"{IMAGE_PATH}?x=1",
)


def test_image_is_never_a_default_feature():
    assert "image" not in FEATURES
    assert "image" not in validate_features(None)
    assert validate_features(["image", "emphasis"]) == ("emphasis", "image")
    # A field without the feature shows the citation as text, even with every default feature.
    assert "<img" not in render_html(f"![x]({IMAGE_PATH})", image_src=organization_images(ORG))


@pytest.mark.parametrize("src", REFUSED_IMAGES)
def test_only_images_of_the_organization_are_drawn(src):
    html = render_html(f"![x]({src})", features=["image", "link"], image_src=organization_images(ORG))
    assert "<img" not in html
    assert "href" not in html


def test_image_draws_only_with_a_source_decision():
    features = ["image"]
    assert "<img" not in render_html(f"![x]({IMAGE_PATH})", features=features)
    assert render_html(f"![x]({IMAGE_PATH})", features=features, image_src=lambda src: None) == "<p>x</p>\n"
    # The decision may only give the same origin or a PDF asset, never another site.
    assert "<img" not in render_html(
        f"![x]({IMAGE_PATH})", features=features, image_src=lambda src: "https://evil.test/a.png"
    )
    pdf = render_html(f"![x]({IMAGE_PATH})", features=features, image_src=lambda src: "skeleton-asset:image-1")
    assert 'src="skeleton-asset:image-1"' in pdf


def test_image_alternative_text_is_escaped():
    html = render_html(f'![<script>"&</script>]({IMAGE_PATH})', features=["image"], image_src=organization_images(ORG))
    assert 'alt="&lt;script&gt;&quot;&amp;&lt;/script&gt;"' in html
    assert "<script" not in html


def test_image_sources_and_plain_text():
    text = f"a ![um *dois*]({IMAGE_PATH}) b ![x](https://e.test/a.png) ![y]({IMAGE_PATH})"
    assert image_sources(text, features=["image"]) == (IMAGE_PATH, "https://e.test/a.png")
    assert image_sources(text) == ()
    assert to_plain_text(text, features=["image", "emphasis"]) == "a um dois b x y"
