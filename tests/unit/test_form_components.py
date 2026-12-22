"""Form components of the interface (epic 944): grid widths, widgets, money and field markup."""

import re

import pytest
from django import forms
from django.template.loader import get_template, render_to_string
from django.utils import translation

from skeleton.common import money
from skeleton.web.form_layout import form_layout, natural_form_span, pack_spans
from skeleton.web.form_widgets import (
    ChoiceCards,
    MoneyField,
    SearchSelect,
    SecretInput,
    show_when,
)


@pytest.mark.parametrize(
    "items,expected",
    [
        # Date 3 + city (flexible) 6 + state 2 -> the rest of the row goes to the city.
        ([(None, 3, False), (None, 6, True), (None, 2, False)], [3, 7, 2]),
        # A field alone on its row takes the whole row.
        ([(None, 3, False)], [12]),
        # Overflow opens a new row; each row adds up to 12.
        ([(None, 8, True), (None, 6, True)], [12, 12]),
        # Explicit widths are kept; the rest goes to a field without one.
        ([(4, 6, True), (None, 3, False)], [4, 8]),
        # A row of explicit widths is left as declared.
        ([(4, 6, True), (4, 3, False)], [4, 4]),
        # No flexible field: the rest goes to the last field without an explicit width.
        ([(None, 3, False), (None, 2, False)], [3, 9]),
    ],
)
def test_pack_spans_fills_each_row(items, expected):
    assert pack_spans(items) == expected


def test_natural_widths_follow_the_type():
    assert natural_form_span(forms.DateField()) == (3, False)
    assert natural_form_span(forms.TimeField()) == (2, False)
    assert natural_form_span(forms.EmailField()) == (6, True)
    assert natural_form_span(forms.CharField(max_length=2)) == (2, False)
    assert natural_form_span(forms.CharField(max_length=200)) == (12, True)
    assert natural_form_span(forms.CharField(widget=forms.Textarea)) == (12, False)
    assert natural_form_span(MoneyField(currency="BRL")) == (3, False)
    assert natural_form_span(forms.ChoiceField(widget=ChoiceCards)) == (12, False)


class AddressForm(forms.Form):
    sections = (
        ("Endereço", ("postal_code", "city", ("state", 2))),
        (None, ("notes",)),
    )
    postal_code = forms.CharField(max_length=9)
    city = forms.CharField(max_length=60)
    state = forms.CharField(max_length=2)
    notes = forms.CharField(widget=forms.Textarea, required=False)
    extra = forms.DateField(required=False)


def test_form_layout_groups_and_packs_the_declared_sections():
    groups = form_layout(AddressForm())
    assert [group["title"] for group in groups] == ["Endereço", None]
    assert [(item["bound"].name, item["span"]) for item in groups[0]["fields"]] == [
        ("postal_code", 3),
        ("city", 7),
        ("state", 2),
    ]
    # A field no group lists goes to the last one.
    assert [item["bound"].name for item in groups[1]["fields"]] == ["notes", "extra"]


def test_form_layout_without_sections_is_one_field_per_row():
    class Plain(forms.Form):
        a = forms.DateField()
        b = forms.CharField()

    (group,) = form_layout(Plain())
    assert group["title"] is None and [item["span"] for item in group["fields"]] == [12, 12]


def test_form_layout_refuses_an_invalid_width():
    class Wrong(forms.Form):
        sections = ((None, (("a", 13),)),)
        a = forms.CharField()

    with pytest.raises(ValueError):
        form_layout(Wrong())


def test_sections_render_as_fieldsets_on_the_grid():
    with translation.override("pt-br"):
        html = render_to_string("skeleton/web/components/form-fields.html", {"form": AddressForm()})
    assert '<fieldset class="form-section"><legend>Endereço</legend>' in html
    assert 'class="form-field field-span-7"' in html
    assert html.count('<div class="form-stack form-grid">') == 2


class MarksForm(forms.Form):
    name = forms.CharField(help_text="Como aparece para os outros.")
    nickname = forms.CharField(required=False)
    scopes = forms.MultipleChoiceField(choices=[("a", "A"), ("b", "B")], widget=forms.CheckboxSelectMultiple)
    mode = forms.ChoiceField(
        choices=[("x", "Xis"), ("y", "Ípsilon")],
        widget=ChoiceCards(descriptions={"x": "A primeira."}, icons={"x": "key"}),
        required=False,
    )


def render_marks(data=None):
    with translation.override("pt-br"):
        return render_to_string("skeleton/web/components/form-fields.html", {"form": MarksForm(data=data)})


def test_only_optional_fields_are_marked():
    html = render_marks()
    name = html.split('<label for="id_name">', 1)[1].split("</label>", 1)[0]
    nickname = html.split('<label for="id_nickname">', 1)[1].split("</label>", 1)[0]
    assert "(opcional)" not in name and "*" not in name
    assert '<span class="optional">(opcional)</span>' in nickname
    assert "Campos com * são obrigatórios." not in html


def test_option_groups_are_fieldsets_with_a_legend():
    """Regression (946): the group label came after the options, with an empty for."""
    html = render_marks()
    assert '<label for="">' not in html
    scopes = html.split("<legend>", 1)[1]
    assert scopes.startswith("Scopes</legend>")
    assert scopes.index('name="scopes"') > 0


def test_error_takes_the_place_of_the_help():
    html = render_marks({"name": "", "scopes": ["a"]})
    field = html.split('<label for="id_name">', 1)[1].split("</div>\n</div>", 1)[0]
    assert 'id="id_name_error"' in field and "id_name_helptext" not in field.split("<input", 1)[0]
    assert 'class="helptext" id="id_name_helptext"' not in field


def test_choice_cards_render_radios_with_icon_and_description():
    html = render_marks()
    cards = html.split('<div class="choice-cards"', 1)[1]
    assert cards.count('class="choice-card"') == 2
    assert 'type="radio" name="mode" value="x"' in cards
    assert '<span class="choice-card-text">A primeira.</span>' in cards
    assert 'class="choice-card-icon"' in cards.split('value="y"', 1)[0]


def test_secret_input_autocomplete_by_purpose_and_never_rendered_back():
    service = SecretInput().render("key", "s3cret", attrs={"id": "id_key"})
    assert 'autocomplete="off"' in service and "data-reveal" in service and "s3cret" not in service
    assert 'autocomplete="new-password"' in SecretInput(purpose="new").render("p", "")
    assert 'autocomplete="current-password"' in SecretInput(purpose="current").render("p", "")
    with pytest.raises(ValueError):
        SecretInput(purpose="other")


def test_search_select_and_show_when_are_plain_attributes():
    html = SearchSelect(choices=[("a", "A")]).render("zone", "a")
    assert "data-combobox" in html and re.search(r"<select [^>]*name=\"zone\"", html)
    # The texts of the searchable field come once from the script tag, not from each select (#996).
    assert "data-combobox-label" not in html and "data-combobox-empty" not in html
    field = show_when(forms.CharField(), "backend", "s3", "gcs")
    assert field.widget.attrs["data-show-when"] == "backend=s3|gcs"
    with pytest.raises(ValueError):
        show_when(forms.CharField(), "backend")


@pytest.mark.parametrize(
    "text,minor",
    [("1.234,56", 123456), ("1234,56", 123456), ("1234.56", 123456), ("1.234", 123400), ("R$ 12,5", 1250)],
)
def test_money_field_accepts_the_brazilian_formats(text, minor):
    assert MoneyField(currency="BRL").clean(text) == minor


@pytest.mark.parametrize("text", ["12,345", "1,2,3", "abc", "1.23.4"])
def test_money_field_refuses_with_the_expected_format(text):
    with pytest.raises(forms.ValidationError):
        MoneyField(currency="BRL").clean(text)


def test_money_field_shows_the_initial_value_localized_and_checks_the_minimum():
    field = MoneyField(currency="BRL", min_value=1)
    assert field.prepare_value(123456) == "1.234,56"
    assert 'placeholder="0,00"' in field.widget.render("amount", "") and 'inputmode="decimal"' in field.widget.render(
        "amount", ""
    )
    with pytest.raises(forms.ValidationError):
        field.clean("0,00")
    assert MoneyField(currency="BRL", required=False).clean("") is None


def test_localized_money_round_trips():
    for amount in (0, 5, 123456, -9876543, 100000000):
        assert money.parse_localized(money.format_localized(amount, "BRL"), "BRL") == amount
    assert money.format_localized(1000, "JPY") == "1.000"


def test_a_section_can_be_shown_only_for_a_choice():
    class Mail(forms.Form):
        sections = (
            (None, ("mode",)),
            ("Servidor", ("host",), {"show_when": "mode=smtp"}),
        )
        mode = forms.ChoiceField(choices=[("smtp", "SMTP"), ("later", "Depois")])
        host = forms.CharField(required=False)

    groups = form_layout(Mail())
    assert [group["show_when"] for group in groups] == [None, "mode=smtp"]
    html = render_to_string("skeleton/web/components/form-fields.html", {"form": Mail()})
    assert '<fieldset class="form-section form-field" data-show-when="mode=smtp"><legend>Servidor</legend>' in html

    class Wrong(forms.Form):
        sections = (("X", ("host",), {"show_when": "smtp"}),)
        host = forms.CharField()

    with pytest.raises(ValueError):
        form_layout(Wrong())


def test_the_control_points_only_at_what_is_below_it():
    """#965: with an error the control is described by the message alone; without, by the help."""
    clean = re.search(r'<input[^>]*name="name"[^>]*>', render_marks()).group(0)
    assert 'aria-describedby="id_name_helptext"' in clean and "aria-invalid" not in clean
    errors = render_marks({"name": "", "scopes": ["a"]})
    control = re.search(r'<input[^>]*name="name"[^>]*>', errors).group(0)
    assert 'aria-invalid="true"' in control and 'aria-describedby="id_name_error"' in control
    assert '<ul class="errorlist" id="id_name_error">' in errors
    # Negative: the errors that are not of a field do not change.
    assert 'class="errorlist nonfield"' not in errors


def test_a_describedby_the_widget_declares_is_kept():
    class Declared(forms.Form):
        code = forms.CharField(help_text="Formato 000.", widget=forms.TextInput(attrs={"aria-describedby": "outro"}))

    with translation.override("pt-br"):
        html = render_to_string("skeleton/web/components/form-fields.html", {"form": Declared(data={"code": ""})})
    assert re.search(r'<input[^>]*aria-describedby="outro"', html)


class VitalsForm(forms.Form):
    temperature = forms.IntegerField(min_value=30, max_value=45)


def summary(**context):
    with translation.override("pt-br"):
        return render_to_string("skeleton/web/components/error-summary.html", context)


def test_an_error_summary_item_can_link_to_its_field(subtests):
    """#967: a pair or a mapping becomes a link; plain text stays text, both escaped."""
    with subtests.test("pair"):
        html = summary(errors=[("id_s1-temperature", "Sinais vitais · Temperatura: Use um valor entre 30 e 45 °C.")])
        assert '<li><a href="#id_s1-temperature">Sinais vitais · Temperatura: Use um valor' in html
    with subtests.test("mapping"):
        html = summary(errors=[{"anchor": "id_x", "text": "<b>X</b>"}])
        assert '<a href="#id_x">&lt;b&gt;X&lt;/b&gt;</a>' in html
    with subtests.test("negative: plain text has no link"):
        html = summary(errors=["Arquivo grande demais.", "ab"])
        assert "<li>Arquivo grande demais.</li><li>ab</li>" in html and "<a " not in html


def test_several_forms_make_one_summary_with_a_link_per_field_error():
    first = VitalsForm(data={"s1-temperature": "50"}, prefix="s1")
    second = VitalsForm(data={"s2-temperature": "37"}, prefix="s2")
    third = MarksForm(data={"name": "", "scopes": []}, prefix="m")
    with translation.override("pt-br"):
        html = render_to_string(
            "skeleton/web/components/form-errors.html",
            {"error_forms": [("Sinais vitais", first), ("Outros", second), third]},
        )
    assert html.count('class="error-summary"') == 1
    assert '<a href="#id_s1-temperature">Sinais vitais · Temperature: ' in html
    assert "Outros" not in html  # A form without errors adds nothing.
    assert '<a href="#id_m-name">Name: ' in html
    assert '<a href="#id_m-scopes_0">Scopes: ' in html  # A group links to its first option.


def test_a_single_form_summary_is_as_before():
    with translation.override("pt-br"):
        html = render_to_string("skeleton/web/components/form-errors.html", {"form": VitalsForm(data={})})
        clean = render_to_string("skeleton/web/components/form-errors.html", {"form": VitalsForm()})
    assert '<a href="#id_temperature">Temperature: ' in html and "·" not in html
    assert clean.strip() == ""


class ProfileReadForm(forms.Form):
    sections = (
        ("Endereço", ("postal_code", "city", ("state", 2))),
        ("Contato", ("kind", "phone")),
        ("Empresa", ("company",), {"show_when": "kind=company"}),
    )
    postal_code = forms.CharField(max_length=9)
    city = forms.CharField(max_length=60)
    state = forms.CharField(max_length=2, required=False)
    kind = forms.ChoiceField(choices=[("person", "Pessoa"), ("company", "Empresa")])
    phone = forms.CharField(required=False)
    company = forms.CharField(required=False)
    password = forms.CharField(widget=forms.PasswordInput(render_value=True), required=False)


def read(form, values=None):
    with translation.override("pt-br"):
        return render_to_string("skeleton/web/components/value-grid.html", {"form": form, "values": values})


def test_reading_uses_the_sections_and_widths_of_the_edit():
    form = ProfileReadForm(initial={"postal_code": "01001-000", "city": "São Paulo", "kind": "person"})
    with translation.override("pt-br"):
        edit = render_to_string("skeleton/web/components/form-fields.html", {"form": form})
    html = read(form, {"city": "São Paulo (SP)"})
    spans = re.findall(r'class="(?:form-field|field) field-span-(\d+)"', edit)
    assert re.findall(r'class="field field-span-(\d+)"', html) == spans[: len(re.findall("<dt>", html))]
    assert '<section class="form-section"><h2 class="form-section-title">Endereço</h2>' in html
    assert '<dl class="form-grid value-grid">' in html
    assert '<div class="field field-span-3"><dt>Postal code</dt><dd>01001-000</dd></div>' in html
    assert "<dd>São Paulo (SP)</dd>" in html  # The page's formatted value wins.
    assert "<dt>Kind</dt><dd>Pessoa</dd>" in html  # A choice reads by its label.


def test_an_empty_value_reads_as_a_dash_and_a_secret_never_reads():
    # The password no section lists goes to the last one, shown for a company.
    html = read(ProfileReadForm(initial={"kind": "company", "password": "s3cret"}))
    assert "<dt>State</dt><dd>—</dd>" in html and "<dt>Phone</dt><dd>—</dd>" in html
    assert "s3cret" not in html and "<dt>Password</dt><dd>—</dd>" in html


def test_a_conditional_section_reads_only_when_it_applies():
    assert "Empresa</h2>" not in read(ProfileReadForm(initial={"kind": "person"}))
    html = read(ProfileReadForm(initial={"kind": "company", "company": "ACME"}), {"company": "<b>ACME</b>"})
    assert "Empresa</h2>" in html and "<dd>&lt;b&gt;ACME&lt;/b&gt;</dd>" in html


def test_reading_without_a_form_renders_nothing():
    assert read(None).strip() == ""


@pytest.mark.parametrize("template", ["skeleton/web/base.html", "skeleton/setup/base.html"])
def test_site_script_carries_the_texts_of_the_lists_of_choices(template):
    # Every select becomes a searchable field in site.js (#996); its texts are translated here.
    source = get_template(template).template.source
    tag = re.search(r"<script src=\"\{% static 'skeleton/web/site.js' %\}\"[^>]*>", source).group(0)
    for name in ("empty", "count", "count-one", "remove", "placeholder"):
        assert re.search(rf'data-combobox-{name}="\{{% translate "[^"]+" %\}}"', tag), name


def test_a_collapsed_section_opens_only_for_its_own_error():
    """#1487: the advanced options stay closed, and never hide a field the person has to fix."""

    class Sample(forms.Form):
        sections = ((None, ("name",)), ("Opções avançadas", ("key",), {"collapsed": True}))
        name = forms.CharField()
        key = forms.CharField(required=False, max_length=3)

    def drawn(data=None):
        return render_to_string("skeleton/web/components/form-fields.html", {"form": Sample(data)})

    closed = re.search(r"<details[^>]*>", drawn())
    assert closed and " open" not in closed.group() and "<summary>Opções avançadas</summary>" in drawn()
    assert " open" not in re.search(r"<details[^>]*>", drawn({"name": "", "key": "ab"})).group()
    assert " open" in re.search(r"<details[^>]*>", drawn({"name": "x", "key": "abcdef"})).group()

    class Untitled(Sample):
        sections = ((None, ("name", "key"), {"collapsed": True}),)

    with pytest.raises(ValueError):
        form_layout(Untitled())
