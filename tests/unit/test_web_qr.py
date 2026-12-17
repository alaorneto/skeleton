"""The QR code of a link as inline SVG (#1410): pure, no database."""

import re

import pytest
import qrcode
from django.template import Context, Template
from qrcode.constants import ERROR_CORRECT_M

from skeleton.system.import_boundary import classify_import
from skeleton.web.qr import BORDER, LABEL_MAX_LENGTH, MAX_LENGTH, qr_svg

LINK = "https://clinica.example.test/p/0f3c2a91d6b84e7aa1c5e2b7f9d04c63/"
RUN = re.compile(r"M(\d+) (\d+)h(\d+)v1h-(\d+)z")


def modules(svg):
    """The dark modules the SVG draws, read back from its single path."""
    size = int(re.search(r'viewBox="0 0 (\d+) \1"', svg).group(1))
    path = re.search(r'<path fill="#000000" d="([^"]*)"/>', svg).group(1)
    assert RUN.sub("", path) == "", "the path holds only row runs"
    grid = [[False] * size for _ in range(size)]
    for x, y, width, back in RUN.findall(path):
        assert width == back
        for column in range(int(x), int(x) + int(width)):
            grid[int(y)][column] = True
    return grid


def reference(data):
    code = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=BORDER)
    code.add_data(data)
    code.make(fit=True)
    return code.get_matrix()


def test_the_svg_draws_exactly_the_modules_of_the_code(subtests):
    for data in (LINK, "1234567890", "ação: café", "x" * 500):
        with subtests.test(data[:20]):
            assert modules(qr_svg(data, label="Abrir")) == reference(data)


def test_the_quiet_zone_is_empty():
    grid = modules(qr_svg(LINK, label="Abrir"))
    size = len(grid)
    edge = [*grid[:BORDER], *grid[size - BORDER :]] + [row[:BORDER] + row[size - BORDER :] for row in grid]
    assert not any(any(row) for row in edge)


def test_the_svg_is_self_contained_and_never_shows_the_value():
    svg = str(qr_svg(LINK, label="Abrir no celular"))
    assert svg.startswith('<svg class="qr-code" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ')
    assert 'role="img" aria-label="Abrir no celular"' in svg
    assert '<rect width="' in svg and 'fill="#ffffff"' in svg
    for forbidden in ("id=", "style", "<script", "href", 'width="100', "clinica.example.test", "0f3c2a91"):
        assert forbidden not in svg, forbidden


def test_the_label_is_escaped_and_trimmed():
    svg = str(qr_svg(LINK, label='  <b>"Abrir"</b> & ler  '))
    assert 'aria-label="&lt;b&gt;&quot;Abrir&quot;&lt;/b&gt; &amp; ler"' in svg
    assert "<b>" not in svg


@pytest.mark.parametrize(
    ("data", "label", "message"),
    [
        ("", "Abrir", "needs a value"),
        (None, "Abrir", "needs a value"),
        (42, "Abrir", "needs a value"),
        (LINK, "", "needs a label"),
        (LINK, "   ", "needs a label"),
        (LINK, "x" * (LABEL_MAX_LENGTH + 1), "needs a label"),
        ("9" * (MAX_LENGTH + 1), "Abrir", "does not fit"),
        # Under the numeric limit, but text holds far less: the encoder refuses it.
        ("segredo-" + "a" * 3000, "Abrir", "does not fit"),
    ],
)
def test_what_does_not_make_a_qr_code_is_refused_without_repeating_the_value(data, label, message):
    with pytest.raises(ValueError, match=message) as caught:
        qr_svg(data, label=label)
    assert "segredo" not in str(caught.value) and "999" not in str(caught.value)


def test_the_template_tag_draws_the_same_svg():
    rendered = Template('{% load skeleton_qr %}{% qr_code url label="Abrir no celular" %}').render(
        Context({"url": LINK})
    )
    assert rendered == str(qr_svg(LINK, label="Abrir no celular"))


def test_the_template_tag_refuses_an_empty_value():
    with pytest.raises(ValueError, match="needs a value"):
        Template('{% load skeleton_qr %}{% qr_code url label="Abrir" %}').render(Context({"url": None}))


def test_an_app_imports_the_helper_without_a_warning():
    def classify(candidate):
        return classify_import(
            "skeleton.web.qr", candidate, own_packages=("applications.clinic",), providers=[], dependencies=[]
        )

    assert classify("skeleton.web.qr.qr_svg") is None
    assert classify("skeleton.web.qr._matrix")[0] == "core_import"
