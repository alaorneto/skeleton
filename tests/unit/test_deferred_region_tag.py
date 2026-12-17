"""The ``{% deferred_region %}`` tag and the answer of a region's route (#1162)."""

import pytest
from django.http import HttpResponse
from django.template import Context, Template, TemplateSyntaxError
from django.test import RequestFactory
from django.urls import reverse

from skeleton.web.fragments import FRAGMENT_HEADER, is_fragment_request, mark_private


def render(source, **context):
    return Template("{% load i18n skeleton_deferred %}" + source).render(Context(context))


def test_region_points_at_the_reversed_route_and_starts_busy():
    html = render('{% deferred_region "web:profile" %}')
    assert f'data-deferred-url="{reverse("web:profile")}"' in html
    # The loading state is the skeleton of the library (#1279), not a spinner.
    assert 'aria-busy="true"' in html and 'role="status"' in html and "skeleton-block" in html
    assert 'data-deferred-timeout="15000"' in html and "data-deferred-refresh" not in html
    # The error block waits in a template, with its retry button; the link works without JavaScript.
    assert "<template data-deferred-failure>" in html and "data-deferred-retry" in html
    assert f'<noscript><a class="btn btn-secondary btn-sm" href="{reverse("web:profile")}">' in html


def test_region_options_label_title_timeout_and_refresh():
    html = render('{% deferred_region "web:profile" label=label title="Ver" timeout=30 refresh=60 %}', label="<b>x</b>")
    assert "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html
    assert 'data-deferred-timeout="30000"' in html and 'data-deferred-refresh="60000"' in html
    assert "<svg " in html and "</svg>Ver</a>" in html.replace("\n", "")


@pytest.mark.parametrize(
    "source",
    [
        '{% deferred_region "/accounts/profile/" %}',
        '{% deferred_region "https://example.com/x" %}',
        '{% deferred_region "javascript:alert(1)" %}',
        '{% deferred_region "web:no-such-route" %}',
        '{% deferred_region "web:profile" timeout=0 %}',
        '{% deferred_region "web:profile" timeout=999 %}',
        '{% deferred_region "web:profile" refresh=1 %}',
        '{% deferred_region "web:profile" timeout="soon" %}',
    ],
)
def test_region_refuses_urls_unknown_routes_and_bad_numbers(source):
    with pytest.raises(TemplateSyntaxError):
        render(source)


def test_fragment_request_is_only_the_header_value_one():
    factory = RequestFactory()
    assert is_fragment_request(factory.get("/", headers={FRAGMENT_HEADER: "1"}))
    assert not is_fragment_request(factory.get("/"))
    assert not is_fragment_request(factory.get("/", headers={FRAGMENT_HEADER: "true"}))


def test_fragment_answers_are_private_and_vary_with_the_header():
    response = mark_private(HttpResponse("x"))
    assert "private" in response["Cache-Control"] and "no-store" in response["Cache-Control"]
    assert FRAGMENT_HEADER in response["Vary"] and "Cookie" in response["Vary"]
