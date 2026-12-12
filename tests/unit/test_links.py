"""The URL rules written once in ``skeleton.common.links`` (#979) and their callers."""

import pytest

from skeleton.common import markdown, page_blocks
from skeleton.common.links import absolute_url_parts, has_unsafe_characters, is_allowed_link


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://exemplo.test/a", True),
        ("/local/path", True),
        ("//evil.test", False),
        ("/\\evil.test", False),
        ("https://exemplo.test\\@evil.test", False),
        ("javascript:alert(1)", False),
        ("https://exemplo.test/\x00", False),
        ("https://", False),
        ("relativo", False),
    ],
)
def test_content_links(url, allowed):
    assert is_allowed_link(url) is allowed
    assert markdown.is_allowed_link is is_allowed_link  # The dialect uses this rule, not a copy.


@pytest.mark.parametrize(
    ("url", "valid"),
    [
        ("https://exemplo.test/a", True),
        ("/local/path", True),
        ("//evil.test", False),
        ("/\\evil.test", False),
        ("javascript:alert(1)", False),
        ("https://exemplo.test/\x01", False),
        # What a page of blocks refuses on top of the content link rule.
        ("/a//b", False),
        ("https://exemplo.test/a b", False),
        ("https://exemplo.test/a\x9bb", False),
        ("https://exemplo", False),
    ],
)
def test_page_block_links_use_the_content_rule_and_stay_stricter(url, valid):
    errors = page_blocks._Errors()
    page_blocks._url(errors, "url", url)
    assert (not errors.items) is valid


@pytest.mark.parametrize(
    "url",
    [
        "",
        None,
        "/relative",
        "https://user@exemplo.test/",
        "https://exemplo.test\\@evil.test/",
        "https://exemplo.test/\x7f",
        "https://exemplo.test/\n",
        "https://[::1",
    ],
)
def test_absolute_url_parts_refuses(url):
    assert absolute_url_parts(url) is None


def test_absolute_url_parts_keeps_the_scheme_and_host_for_the_caller():
    parts = absolute_url_parts("http://exemplo.test:8000/volta?x=1")
    assert (parts.scheme, parts.hostname, parts.port) == ("http", "exemplo.test", 8000)
    assert has_unsafe_characters("a\\b") and has_unsafe_characters("a\x1fb") and not has_unsafe_characters("a/b")


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("/o/acme/notes/1/", True),
        ("/o/acme/notes/?page=2#topo", True),
        ("/", True),
        ("https://exemplo.test/o/acme/", False),
        ("http://exemplo.test/", False),
        ("//evil.test/o/acme/", False),
        ("/\\evil.test", False),
        ("/o/acme\\notes/", False),
        ("javascript:alert(1)", False),
        ("o/acme/notes/", False),
        ("/o/acme/\nnotes/", False),
        ("/o/acme/\x00", False),
        ("", False),
        (None, False),
        (b"/o/acme/", False),
    ],
)
def test_local_paths(url, local):
    """What a search provider may give as the address of a result (#1245): a path on the same origin."""
    from skeleton.common.links import is_local_path

    assert is_local_path(url) is local
