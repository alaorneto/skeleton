"""The landing page package (#1471): what it accepts, what it refuses and how it rewrites the page."""

import pytest

from skeleton.appearance.landing_format import (
    LandingError,
    LandingField,
    assets_base,
    clean_value,
    compile_page,
    landing_from_files,
    read_landing_archive,
    read_landing_directory,
)
from skeleton.common.landing_template import render
from tests.landing_support import PAGE, files, make_zip, manifest, write_directory


def shown(source, context, raw=None):
    nodes = compile_page(source.html, [item.path for item in source.files], source.fields, assets_base(source.digest))
    return render(nodes, context, raw=raw)


def test_zip_and_directory_give_the_same_package(tmp_path):
    archive = read_landing_archive(make_zip(files()))
    directory = read_landing_directory(write_directory(tmp_path, files()))
    assert archive == directory
    assert archive.digest == directory.digest and len(archive.digest) == 64
    assert archive.scopes == ("platform", "organization")
    assert [item.path for item in archive.files] == [
        "css/site.css",
        "fonts/a.woff2",
        "img/hero.png",
        "img/logo.svg",
        "js/site.js",
    ]
    assert {item.path: item.mime for item in archive.files}["js/site.js"] == "text/javascript; charset=utf-8"


def test_every_content_change_changes_the_digest(subtests):
    base = landing_from_files(files()).digest
    for name, changes in (
        ("css", {"css/site.css": b"a{}"}),
        ("html", {"index.html": PAGE.replace("Site", "x").encode()}),
    ):
        with subtests.test(name):
            assert landing_from_files(files(changes)).digest != base
    assert landing_from_files(files({"README.md": b"other"})).digest == base


def test_references_go_to_the_versioned_address_and_values_are_escaped():
    source = landing_from_files(files())
    base = assets_base(source.digest)
    html = shown(
        source,
        {
            "headline": '"><script>alert(1)</script>',
            "site_url": "https://site.example",
            "login_url": "/accounts/login/",
            "phone_digits": "551140000000",
            "extra_code": "plus",
            "main": {"name": "Core", "signup_url": "/organizations/new/start/?bundle=core", "price": ""},
        },
        raw={"preview": "<p>pré</p>"},
    )
    assert f'href="{base}css/site.css"' in html and f'src="{base}js/site.js"' in html
    assert f'srcset="{base}img/hero.png 1x, {base}img/hero.png 2x"' in html
    assert f'content="https://site.example{base}img/hero.png"' in html
    assert "<script>alert" not in html and "&quot;&gt;&lt;script&gt;" in html
    assert 'href="/organizations/new/start/?bundle=core&amp;addons=plus"' in html
    assert '<body class="page"><p>pré</p>' in html
    assert "about" not in html and 'class="talk"' not in html and "por" not in html.split("buy")[1].split("</a>")[0]


def test_the_page_is_refused_with_code_and_line(subtests):
    def page(body="", head=""):
        return f'<!doctype html>\n<html lang="pt"><head><title>x</title>{head}</head>\n<body>\n{body}\n</body></html>'

    cases = (
        (page("<script>alert(1)</script>"), "inline_script", 4),
        (page('<script src="js/site.js">alert(1)</script>'), "inline_script", 4),
        (page('\n<button onclick="x()">x</button>'), "inline_handler", 5),
        (page('<iframe src="https://x.example"></iframe>'), "forbidden_tag", 4),
        (page('<form action="/x"></form>'), "forbidden_tag", 4),
        (page('<input type="password">'), "forbidden_tag", 4),
        (page('<button formaction="/x">x</button>'), "forbidden_attribute", 4),
        (page(head='<base href="/">'), "forbidden_tag", 2),
        (page(head='<meta http-equiv="refresh" content="0">'), "forbidden_attribute", 2),
        (page(head='<link rel="preconnect" href="https://x.example">'), "forbidden_attribute", 2),
        (page(head='<link rel="stylesheet" href="https://x.example/a.css">'), "external_reference", 2),
        (page('<img src="//x.example/a.png" alt="">'), "external_reference", 4),
        (page('<img src="img/missing.png" alt="">'), "reference", 4),
        (page('<img src="../img/hero.png" alt="">'), "reference", 4),
        (page('<a href="javascript:alert(1)">x</a>'), "link", 4),
        (page('<a href="pagina.html">x</a>'), "link", 4),
        (page('<a href="{{ headline }}">x</a>'), "marker_kind", 4),
        (page('<a href="java{{ headline }}">x</a>'), "marker_place", 4),
        (page("<a href={{ site }}>x</a>"), "marker_place", 4),
        (page("<p {{#about}}hidden{{/about}}>x</p>"), "marker_place", 4),
        (page('<p style="color:{{ headline }}">x</p>'), "marker_place", 4),
        (page('<p style="background:url(https://x.example/a.png)">x</p>'), "css_reference", 4),
        (page("<style>p{color:{{ headline }};}</style>"), "marker_place", 4),
        (page("<style>\n@import 'x.css';</style>"), "css_import", 5),
        (page("{{ secret }}"), "marker_unknown", 4),
        (page("{% load x %}{{ headline|safe }}"), "marker_syntax", 4),
        ("<html lang='pt'><head><title>x</title></head><body></body></html>", "structure", 0),
        ("<!doctype html><html><head><title>x</title></head><body></body></html>", "structure", 0),
        ("<!doctype html><html lang='pt'><head></head><body></body></html>", "structure", 0),
    )
    for source, code, line in cases:
        with subtests.test(code=code, source=source[-90:]), pytest.raises(LandingError) as raised:
            landing_from_files(files(page=source))
        assert (raised.value.code, raised.value.line, raised.value.path) == (code, line, "index.html"), source


def test_files_and_manifest_are_refused_with_a_code(subtests):
    def spec(**changes):
        return {"name": "x", "kind": "line", "label": "X", **changes}

    cases = (
        ({"landing.json": None}, None, "missing_manifest"),
        ({"landing.json": b"[]"}, None, "manifest_json"),
        ({"index.html": None}, None, "missing_page"),
        ({"css/site.css": b"a{background:url(https://x.example/a.png)}"}, None, "css_reference"),
        ({"css/site.css": b"a{background:url(../img/none.png)}"}, None, "css_reference"),
        ({"css/site.css": b"\xff"}, None, "not_text"),
        ({"img/hero.png": b"not an image"}, None, "file_type"),
        ({"img/logo.svg": b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>"}, None, "svg"),
        ({"fonts/a.woff2": b"x"}, None, "font_file"),
        ({"data/a.json": b"{}"}, None, "file_type"),
        ({"Bad Name.css": b""}, None, "unexpected_file"),
        ({}, manifest(id="Not Valid"), "id"),
        ({}, manifest(format=2), "format"),
        ({}, manifest(scopes=["everyone"]), "scopes"),
        ({}, manifest(scopes=None), "manifest_field"),
        ({}, manifest(entry="x.html"), "unknown_field"),
        ({}, manifest(fields=[spec(name="login_url")]), "field_name"),
        ({}, manifest(fields=[spec(), spec()]), "field_name"),
        ({}, manifest(fields=[spec(kind="html")]), "field_kind"),
        ({}, manifest(fields=[spec(kind="url", default="javascript:x")]), "field_default"),
        ({}, manifest(fields=[spec(max_length=9999)]), "field_kind"),
    )
    for changes, value, code in cases:
        with subtests.test(code=code, changes=list(changes)), pytest.raises(LandingError) as raised:
            landing_from_files(files(changes, manifest_value=value))
        assert raised.value.code == code


def test_a_value_fits_its_field_or_falls_back_to_the_default(subtests):
    cases = (
        ("line", " a ", "a", ""),
        ("line", "a\nb", "padrão", "control"),
        ("line", "x" * 301, "padrão", "length"),
        ("text", "a\r\nb", "a\nb", ""),
        ("url", "https://x.example/a", "https://x.example/a", ""),
        ("url", "/local", "/local", ""),
        ("url", "javascript:alert(1)", "padrão", "url"),
        ("url", "//x.example", "padrão", "url"),
        ("email", "a@b.example", "a@b.example", ""),
        ("email", "a@b?subject=x", "padrão", "email"),
        ("phone", "abc", "padrão", "phone"),
        ("package", "core", "core", ""),
        ("package", "a&b", "padrão", "package"),
        ("line", 3, "padrão", "type"),
        ("line", "", "", ""),
    )
    for kind, value, expected, problem in cases:
        with subtests.test(kind=kind, value=value):
            assert clean_value(LandingField("x", kind, "X", default="padrão"), value) == (expected, problem)
    assert clean_value(LandingField("x", "bool", "X", default=True), "on") == (True, "type")
