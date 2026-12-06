"""Selects drawn in Python (#1167): byte for byte what Django's templates draw, and the zones read once."""

import pytest
from django import forms
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy

from skeleton.common import timezones
from skeleton.web.form_widgets import SearchSelect, SearchSelectMultiple

CHOICES = [
    ("", "Padrão"),
    ("a<b", 'Quote " & <tag>'),
    (3, gettext_lazy("Lazy label")),
    ("safe", mark_safe("<b>kept</b>")),
    (mark_safe("v<1>"), "Safe value"),
    (
        "Group & <one>",
        [("g1", "First"), ("g2", "Second & more")],
    ),
    (None, "None value"),
]
ATTRS = [
    {},
    {"id": "id_zone", "class": "w-full", "required": True, "disabled": False, "data-x": 'a"b'},
]


def django_widget(widget):
    """The same widget drawn by Django's own templates."""
    base = forms.SelectMultiple if isinstance(widget, SearchSelectMultiple) else forms.Select
    return base(attrs=dict(widget.attrs), choices=widget.choices)


@pytest.mark.parametrize("cls", [SearchSelect, SearchSelectMultiple])
@pytest.mark.parametrize("attrs", ATTRS)
@pytest.mark.parametrize("value", [None, "", "a<b", 3, "g2", ["g1", "safe"], ["a<b", 3]])
def test_the_html_is_the_one_django_draws(cls, attrs, value):
    widget = cls(attrs=attrs, choices=CHOICES)
    assert widget.render("zone", value, attrs={"aria-describedby": "h"}) == django_widget(widget).render(
        "zone", value, attrs={"aria-describedby": "h"}
    )


def test_a_bound_form_field_draws_the_same(subtests):
    class Form(forms.Form):
        zone = forms.ChoiceField(choices=CHOICES[:4], widget=SearchSelect)
        zones = forms.MultipleChoiceField(choices=CHOICES[:4], widget=SearchSelectMultiple, required=False)

    form = Form(data={"zone": "a<b", "zones": ["safe", "3"]})
    for name, base in (("zone", forms.Select), ("zones", forms.SelectMultiple)):
        with subtests.test(name):
            bound = form[name]
            widget = bound.field.widget
            ours = bound.as_widget()
            bound.field.widget = base(attrs=dict(widget.attrs), choices=widget.choices)
            assert ours == bound.as_widget()


def test_a_subclass_with_its_own_templates_keeps_django_rendering(monkeypatch):
    class Custom(SearchSelect):
        option_template_name = "django/forms/widgets/select_option.html"
        template_name = "custom/never-rendered-in-python.html"

    calls = []
    monkeypatch.setattr(forms.Select, "render", lambda self, *a, **k: calls.append(a) or "django")
    assert Custom(choices=[("a", "A")]).render("zone", "a") == "django" and calls


def test_the_time_zones_are_read_once_per_process(monkeypatch):
    import zoneinfo

    timezones.time_zones.cache_clear()
    timezones._zone_set.cache_clear()
    calls = []
    real = zoneinfo.available_timezones
    monkeypatch.setattr(zoneinfo, "available_timezones", lambda: calls.append(1) or real())
    try:
        first = timezones.time_zones()
        assert timezones.time_zones() is first and list(first) == sorted(first) and calls == [1]
        assert timezones.is_time_zone("America/Sao_Paulo") and calls == [1]
        assert not timezones.is_time_zone("Mars/Olympus") and not timezones.is_time_zone(None)
        choices = timezones.time_zone_choices()
        choices.insert(0, ("", "x"))  # A caller may prepend: the cached tuple is untouched.
        assert timezones.time_zone_choices()[0] == (first[0], first[0])
    finally:
        timezones.time_zones.cache_clear()
        timezones._zone_set.cache_clear()
