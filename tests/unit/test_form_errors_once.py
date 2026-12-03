"""An error of a form shows once on the page (#1119).

The summary at the top (components/form-errors.html) lists the errors that are not of a field and
those of hidden fields; the fields below no longer repeat them. Without a summary on the page, the
fields still show them. Field errors stay under their field (the summary links to it).
"""

from django import forms
from django.template import Context, Template

GENERAL = "As datas não combinam."
HIDDEN = "Esta página foi alterada por outra pessoa."
FIELD = "Informe o nome."


class Sample(forms.Form):
    name = forms.CharField(label="Nome", error_messages={"required": FIELD})
    revision = forms.IntegerField(widget=forms.HiddenInput)

    def clean(self):
        self.add_error(None, GENERAL)
        self.add_error("revision", HIDDEN)
        return self.cleaned_data


def page(*, summary):
    form = Sample({"name": "", "revision": "1"})
    assert not form.is_valid()
    source = "{% include 'skeleton/web/components/form-fields.html' %}"
    if summary:
        source = "{% include 'skeleton/web/components/form-errors.html' %}" + source
    return Template(source).render(Context({"form": form}))


def test_with_the_summary_each_error_shows_once(subtests):
    html = page(summary=True)
    for text in (GENERAL, HIDDEN):
        with subtests.test(text=text):
            assert html.count(text) == 1
    with subtests.test("a field error: in the summary as a link and under its field"):
        assert html.count(FIELD) == 2 and 'href="#id_name"' in html


def test_without_a_summary_the_fields_still_show_them(subtests):
    html = page(summary=False)
    for text in (GENERAL, HIDDEN, FIELD):
        with subtests.test(text=text):
            assert html.count(text) == 1
