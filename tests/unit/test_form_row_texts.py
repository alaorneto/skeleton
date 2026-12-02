"""Fields that share a row stay aligned (#1097): one line per label, help and error, short enough to fit."""

import copy
import importlib
import inspect
import re
from pathlib import Path

import pytest
from django import forms
from django.apps import apps
from django.template.loader import render_to_string

import skeleton
from skeleton.web.form_layout import overlong_texts, row_text_budget

ROOT = Path(skeleton.__file__).resolve().parent
SECTIONS = re.compile(r"^\s+sections = \(", re.MULTILINE)


class CrowdedForm(forms.Form):
    sections = ((None, (("day", 3), ("code", 3), ("name", 6))),)
    day = forms.DateField(label="Data do primeiro vencimento combinado")
    code = forms.CharField(label="Código", help_text="Uma ajuda longa demais para três colunas.")
    name = forms.CharField(label="Nome", required=False, help_text="<ul><li>Uma</li><li>Duas</li></ul>")


class RoomyForm(forms.Form):
    sections = ((None, (("day", 3), ("code", 3), ("name", 6), "notes")),)
    day = forms.DateField(label="Vencimento")
    code = forms.CharField(label="Código", help_text="Ordena o plano.")
    name = forms.CharField(label="Nome", required=False, help_text="Como aparece nas listas.")
    notes = forms.CharField(label="Observações", widget=forms.Textarea, help_text="Livre. " * 40)


def test_row_text_budget_grows_with_the_width():
    assert row_text_budget(3) == (21, 23)
    assert row_text_budget(6) == (42, 50)


def test_overlong_texts_flags_what_does_not_fit_on_one_line():
    problems = overlong_texts(CrowdedForm())
    assert len(problems) == 3
    assert problems[0].startswith("day: label 'Data do primeiro vencimento combinado'")
    assert problems[1].startswith("code: help 'Uma ajuda longa demais")
    assert problems[2] == "name: help has several lines"


def test_overlong_texts_counts_the_optional_mark_and_ignores_full_rows():
    # The textarea is alone on its row: its long help wraps there and is not a problem.
    assert overlong_texts(RoomyForm()) == []
    form = RoomyForm()
    form.fields["name"].label = "Nome completo de exibição nas listas"  # 36 + " (opcional)" > 42
    assert overlong_texts(form) == ["name: label 'Nome completo de exibição nas listas (opcional)' (47 > 42)"]


def test_the_label_text_and_the_optional_mark_are_separate():
    """site.css shortens only the name; "(opcional)" stays whole."""
    html = render_to_string("skeleton/web/components/form-fields.html", {"form": RoomyForm()})
    assert '<label for="id_code"><span class="field-label">Código</span></label>' in html
    assert '<span class="field-label">Nome</span> <span class="optional">(opcional)</span></label>' in html
    assert 'class="form-field field-span-3"' in html and 'class="form-field field-span-12"' in html


def _sectioned_forms():
    """Every form class of the core that declares ``sections``, found in the source."""
    for path in sorted(ROOT.rglob("*.py")):
        relative = path.relative_to(ROOT.parent)
        if "migrations" in relative.parts or not SECTIONS.search(path.read_text(encoding="utf-8")):
            continue
        module_name = ".".join(relative.with_suffix("").parts)
        if module_name.startswith("skeleton.contrib."):
            app = ".".join(module_name.split(".")[:3])
            if not apps.is_installed(app):
                continue
        module = importlib.import_module(module_name)
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ == module_name and issubclass(cls, forms.BaseForm) and "sections" in vars(cls):
                yield cls


def _instance(cls):
    """The form as a page builds it when it needs no arguments; else its declared fields."""
    try:
        return cls()
    except Exception:  # noqa: BLE001 - forms that need a request, an organization or choices
        form = forms.Form()
        form.fields = copy.deepcopy(cls.base_fields)
        form.sections = cls.sections
        return form


def test_core_forms_fit_their_rows(subtests):
    found = list(_sectioned_forms())
    assert len(found) > 20  # The discovery itself works.
    for cls in found:
        with subtests.test(form=f"{cls.__module__}.{cls.__name__}"):
            assert overlong_texts(_instance(cls)) == []


@pytest.mark.parametrize(
    "template",
    ["skeleton/web/components/form-field.html", "skeleton_crud/field.html", "allauth/elements/field.html"],
)
def test_field_renderers_wrap_the_label_text(template):
    source = (ROOT / "web" / "templates" / template).read_text(encoding="utf-8")
    assert '<span class="field-label">' in source
