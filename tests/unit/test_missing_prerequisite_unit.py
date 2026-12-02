"""Unit tests for the missing-prerequisite pattern and form field integration (#1107)."""

import pytest
from django import forms
from django.template.loader import render_to_string

from skeleton.web.form_layout import natural_form_span
from skeleton.web.form_widgets import MissingPrerequisite, require_prerequisite


class _ChoiceForm(forms.Form):
    room = forms.ChoiceField(label="Consultório", choices=(), required=True)


def test_missing_prerequisite_component_variants():
    with_link = render_to_string(
        "skeleton/web/components/missing-prerequisite.html",
        {
            "missing": "Nenhum cadastro de consultório disponível ainda.",
            "action_url": "/o/1/rooms/new/",
            "action_label": "Cadastrar consultório",
        },
    )
    assert "Nenhum cadastro de consultório disponível ainda." in with_link
    assert 'href="/o/1/rooms/new/"' in with_link
    assert "Cadastrar consultório" in with_link
    assert "Peça a quem administra" not in with_link

    without_link_custom = render_to_string(
        "skeleton/web/components/missing-prerequisite.html",
        {
            "missing": "Nenhum cadastro de consultório disponível ainda.",
            "ask": "Peça à recepção para cadastrar um consultório.",
        },
    )
    assert "Nenhum cadastro de consultório disponível ainda." in without_link_custom
    assert "Peça à recepção para cadastrar um consultório." in without_link_custom
    assert "<a " not in without_link_custom

    without_link_default = render_to_string(
        "skeleton/web/components/missing-prerequisite.html",
        {"missing": "Nenhum <script>alert(1)</script> disponível."},
    )
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in without_link_default
    assert "<script>" not in without_link_default
    assert "Peça a quem administra a organização" in without_link_default
    assert "<a " not in without_link_default


def test_form_field_renders_missing_prerequisite_instead_of_empty_select():
    form = _ChoiceForm()
    require_prerequisite(
        form.fields["room"],
        MissingPrerequisite(
            missing="Nenhum cadastro de consultório disponível ainda.",
            action_url="/o/1/rooms/new/",
            action_label="Cadastrar consultório",
        ),
    )
    assert natural_form_span(form.fields["room"]) == (12, False)

    html = render_to_string("skeleton/web/components/form-field.html", {"field": form["room"], "span": 12})
    assert "<select" not in html
    assert "<label for=" not in html
    assert "Consultório" in html
    assert "Nenhum cadastro de consultório disponível ainda." in html
    assert 'href="/o/1/rooms/new/"' in html

    # Server validation errors still appear if the form is submitted anyway.
    bound_form = _ChoiceForm(data={})
    require_prerequisite(
        bound_form.fields["room"],
        MissingPrerequisite(missing="Nenhum cadastro de consultório disponível ainda."),
    )
    assert not bound_form.is_valid()
    error_html = render_to_string("skeleton/web/components/form-field.html", {"field": bound_form["room"], "span": 12})
    assert "<select" not in error_html
    assert "errorlist" in error_html


def test_require_prerequisite_rejects_wrong_type():
    field = forms.ChoiceField(choices=())
    with pytest.raises(TypeError):
        require_prerequisite(field, {"missing": "dict"})  # type: ignore[arg-type]
    require_prerequisite(field, None)
    assert field.missing_prerequisite is None
