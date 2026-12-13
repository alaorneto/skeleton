"""The fixed cost of the first visit (#1225): the core font asked with the CSS, and static files in Brotli."""

import gzip
import re
import shutil
from pathlib import Path

import brotli
import pytest
from django.conf import settings
from django.template import Context, Template
from django.template.loader import render_to_string
from django.templatetags.static import static
from whitenoise import WhiteNoise
from whitenoise.compress import Compressor

from skeleton.appearance.snapshot import Appearance, pin_appearance
from skeleton.appearance.themes import BUILTIN_THEMES, ThemeFont, ThemeValues, replaces_core_font
from skeleton.web.instance_brand import instance_brand

STATIC = Path(settings.BASE_DIR) / "skeleton" / "web" / "static"
FONT = "skeleton/web/vendor/ibm-plex-sans-5.3.0/ibm-plex-sans-latin-wght-normal.woff2"
COMPONENT = Template('{% include "skeleton/web/components/font-preload.html" %}')
PRELOAD = re.compile(r'<link rel="preload" href="([^"]+)" as="font" type="font/woff2" crossorigin>')
FACE = ThemeFont("Aurora Sans", "400 700", "normal", "/brand/fonts/aurora-sans.woff2?v=0123456789ab")


def test_the_preloaded_file_is_the_one_site_css_asks_for_the_current_text():
    """Same file as the first ``@font-face`` of ``site.css`` (latin, normal): a different one downloads twice."""
    css = (STATIC / "skeleton" / "web" / "site.css").read_text(encoding="utf-8")
    first_face = re.search(r"@font-face\{[^}]*font-style:normal[^}]*src:url\(([^)]+)\)", css)
    assert first_face and "skeleton/web/" + first_face.group(1) == FONT
    assert (STATIC / FONT).is_file()
    [href] = PRELOAD.findall(COMPONENT.render(Context({"instance_brand": instance_brand(Appearance())})))
    assert href == static(FONT)  # The manifest URL in production, as the URL in the CSS.


def test_the_core_font_is_not_preloaded_when_the_theme_replaces_it(subtests):
    cases = {
        "core theme": (ThemeValues("Core"), False),
        "font token system": (ThemeValues("T", font="system"), True),
        "font token serif": (ThemeValues("T", font="serif"), True),
        "package family": (ThemeValues("T", font_family="Aurora Sans", fonts=(FACE,)), True),
        "family without its face": (ThemeValues("T", font_family="Aurora Sans"), False),
        "invalid face": (
            ThemeValues("T", font_family="Aurora Sans", fonts=(ThemeFont("Aurora Sans", "450", "normal", "/x.woff2"),)),
            False,
        ),
        "free CSS with --font-sans": (ThemeValues("T", custom_css=":root{--font-sans:Georgia,serif}"), True),
        "free CSS with font-family": (ThemeValues("T", custom_css="body{Font-Family:Georgia}"), True),
        "free CSS with colours only": (ThemeValues("T", custom_css=".card{color:#123456}"), False),
    }
    cases.update({f"builtin {slug}": (values, False) for slug, values in BUILTIN_THEMES.items()})
    for name, (values, replaced) in cases.items():
        with subtests.test(name):
            assert replaces_core_font(values) is replaced
            html = COMPONENT.render(Context({"instance_brand": instance_brand(Appearance(own_font=replaced))}))
            assert bool(PRELOAD.search(html)) is not replaced


def test_shells_without_a_brand_in_the_context_preload_the_core_font():
    assert PRELOAD.search(COMPONENT.render(Context()))


def test_the_error_pages_follow_the_active_theme(subtests):
    for own_font in (False, True):
        with subtests.test(own_font=own_font):
            pin_appearance(Appearance(own_font=own_font))  # The autouse fixture puts the core one back.
            html = render_to_string("404.html")
            assert bool(PRELOAD.search(html)) is not own_font


def _call(app, path, accept=None):
    environ = {
        "REQUEST_METHOD": "GET",
        "PATH_INFO": path,
        "SERVER_NAME": "test",
        "SERVER_PORT": "80",
        "wsgi.url_scheme": "http",
    }
    if accept is not None:
        environ["HTTP_ACCEPT_ENCODING"] = accept
    seen = {}

    def start_response(status, headers, exc_info=None):
        seen.update(status=status, headers=dict(headers))

    body = b"".join(app(environ, start_response))
    return seen["status"], seen["headers"], body


def test_static_files_are_compressed_and_served_in_brotli_to_who_asks(tmp_path, subtests):
    """What ``CompressedManifestStaticFilesStorage`` does in ``collectstatic``, file by file, then served."""
    assert Compressor(quiet=True).use_brotli  # Without the package WhiteNoise silently writes only .gz.
    root = tmp_path / "static"
    root.mkdir()
    original = (STATIC / "skeleton" / "web" / "site.css").read_bytes()
    shutil.copyfile(STATIC / "skeleton" / "web" / "site.css", root / "site.css")
    list(Compressor(quiet=True).compress(str(root / "site.css")))
    br, gz = (root / "site.css.br").read_bytes(), (root / "site.css.gz").read_bytes()
    assert brotli.decompress(br) == original and gzip.decompress(gz) == original
    assert len(br) < len(gz)

    app = WhiteNoise(lambda environ, start: [], root=str(root), prefix="/static/")
    cases = {
        "br and gzip": ("gzip, deflate, br", "br", br),
        "gzip only": ("gzip, deflate", "gzip", gz),
        "no header": (None, None, original),
        "identity": ("identity", None, original),
    }
    for name, (accept, encoding, body) in cases.items():
        with subtests.test(name):
            status, headers, content = _call(app, "/static/site.css", accept)
            assert status.startswith("200")
            assert headers.get("Content-Encoding") == encoding
            assert content == body
            assert "Accept-Encoding" in headers.get("Vary", "")


@pytest.mark.parametrize("name", ["pyproject.toml", "requirements.in"])
def test_the_brotli_extra_is_declared_with_whitenoise(name):
    assert "whitenoise[brotli]==" in (Path(settings.BASE_DIR) / name).read_text(encoding="utf-8")
