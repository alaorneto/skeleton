"""Components for templates of the core and the apps (#1259): rendered without a database."""

from django.template.loader import render_to_string
from django.utils import translation

from skeleton.web.templatetags.skeleton_format import initials, with_offsets

C = "skeleton/web/components/"


def test_initials_of_a_name(subtests):
    for name, expected in (
        ("Ana Maria Souza", "AS"),
        ("ana", "A"),
        ("  joão   da silva ", "JS"),
        ("Élio Ávila", "ÉÁ"),
        ("(Rafa) Lima", "RL"),
        ("", ""),
        (None, ""),
        ("— –", ""),
    ):
        with subtests.test(name=name):
            assert initials(name) == expected


def test_offsets_add_up_and_never_pass_the_whole(subtests):
    rows = with_offsets([{"label": "A", "percent": 50}, {"label": "B", "percent": "30"}, {"label": "C", "percent": 40}])
    with subtests.test("cumulative"):
        assert [(r["offset"], r["percent"]) for r in rows] == [(0.0, 50.0), (50.0, 30.0), (80.0, 20.0)]
    with subtests.test("not a number counts as zero"):
        assert with_offsets([{"percent": "x"}, {}])[0]["percent"] == 0.0
    with subtests.test("empty"):
        assert with_offsets(None) == []


def test_icon_button_needs_a_label(subtests):
    with subtests.test("without label nothing is drawn"):
        assert render_to_string(C + "icon-button.html", {"icon": "pencil"}).strip() == ""
    with subtests.test("link with name and tip"):
        html = render_to_string(C + "icon-button.html", {"icon": "pencil", "label": "Editar", "href": "/x/"})
        assert '<a class="btn btn-secondary btn-icon" href="/x/" aria-label="Editar" data-tooltip="Editar">' in html
    with subtests.test("button keeps its type and variant"):
        html = render_to_string(
            C + "icon-button.html", {"icon": "trash", "label": "Excluir", "variant": "danger-outline", "type": "submit"}
        )
        assert '<button type="submit" class="btn btn-danger-outline btn-icon"' in html
        assert 'aria-label="Excluir"' in html
    with subtests.test("label is escaped"):
        html = render_to_string(C + "icon-button.html", {"icon": "x", "label": '"><script>'})
        assert "<script>" not in html


def test_avatar_and_person_cell(subtests):
    with subtests.test("initials, decorative"):
        html = render_to_string(C + "avatar.html", {"name": "Ana Souza"})
        assert '<span class="avatar" aria-hidden="true">AS</span>' in html
    with subtests.test("without name the person icon"):
        html = render_to_string(C + "avatar.html", {"name": ""})
        assert "<svg" in html and 'class="avatar"' in html
    with subtests.test("person cell with link and meta"):
        html = render_to_string(C + "person-cell.html", {"name": "Ana <b>", "href": "/p/1/", "meta": "32 anos"})
        assert '<a href="/p/1/">Ana &lt;b&gt;</a>' in html
        assert '<span class="cell-person-meta">32 anos</span>' in html


def test_stat_with_icon_link_and_active_filter(subtests):
    with translation.override("pt-br"):
        with subtests.test("static card stays as before"):
            html = render_to_string(C + "stat.html", {"label": "Abertas", "value": 3})
            assert (
                html.strip()
                == '<div class="stat"><dt class="stat-label">Abertas</dt><dd class="stat-value">3</dd></div>'
            )
        with subtests.test("link that filters, active"):
            html = render_to_string(
                C + "stat.html", {"label": "Aguardando", "value": 2, "icon": "clock", "href": "?f=wait", "active": True}
            )
            assert 'class="stat stat-link stat-with-icon"' in html
            assert '<a class="stat-anchor" href="?f=wait" aria-current="true">Aguardando</a>' in html
            assert '<dd class="stat-filtering">Filtrando</dd>' in html
        with subtests.test("inactive link has no filtering label"):
            html = render_to_string(
                C + "stat.html", {"label": "Aguardando", "value": 2, "href": "?f=wait", "hint": "hoje"}
            )
            assert "aria-current" not in html and "Filtrando" not in html and "hoje" in html


def test_seal_box_and_distribution(subtests):
    with translation.override("pt-br"):
        with subtests.test("seal with author and digest"):
            html = render_to_string(C + "seal-box.html", {"by": "Ana", "digest": "ab12"})
            assert "Registro selado" in html and "Por Ana" in html
            assert '<p class="seal-box-digest">' in html and "ab12" in html
        with subtests.test("distribution: numbers are never localized and the legend has the values"):
            html = render_to_string(
                C + "distribution.html",
                {
                    "parts": [
                        {"label": "Pix", "value": "R$ 10,00", "percent": 62.5},
                        {"label": "Cartão", "value": "R$ 6,00", "percent": 37.5, "tone": "neutral"},
                    ]
                },
            )
            assert 'x="0.0" y="0" width="62.5"' in html
            assert 'class="distribution-neutral" x="62.5"' in html
            assert "R$ 10,00" in html and "Cartão" in html


def _tabs(count, current=None):
    return [{"label": f"T{i}", "url": f"/t{i}/", "current": i == current} for i in range(count)]


def test_split_tabs_keeps_the_current_in_the_row(subtests):
    from skeleton.web.templatetags.skeleton_format import split_tabs

    with subtests.test("six fit"):
        assert split_tabs(_tabs(6)) == {"visible": _tabs(6), "more": []}
    with subtests.test("seven: five in the row"):
        result = split_tabs(_tabs(7))
        assert [t["label"] for t in result["visible"]] == ["T0", "T1", "T2", "T3", "T4"]
        assert [t["label"] for t in result["more"]] == ["T5", "T6"]
    with subtests.test("current in the overflow takes the last place"):
        result = split_tabs(_tabs(8, current=7))
        assert [t["label"] for t in result["visible"]] == ["T0", "T1", "T2", "T3", "T7"]
        assert [t["label"] for t in result["more"]] == ["T4", "T5", "T6"]
    with subtests.test("empty"):
        assert split_tabs(None) == {"visible": [], "more": []}


def test_link_tabs_chips_and_segmented(subtests):
    with translation.override("pt-br"):
        with subtests.test("tabs with Mais, without script"):
            html = render_to_string(C + "link-tabs.html", {"tabs": _tabs(8, current=1), "label": "Agenda"})
            assert '<nav class="link-tabs" aria-label="Agenda">' in html
            assert '<a href="/t1/" aria-current="page"><svg ' in html and "</svg>T1</a>" in html.replace("\n", "")
            assert '<details class="link-tabs-more"><summary>Mais' in html
            assert '<a class="nav-link" href="/t7/"><svg ' in html and "</svg>T7</a>" in html.replace("\n", "")
        with subtests.test("few tabs have no Mais"):
            assert "Mais" not in render_to_string(C + "link-tabs.html", {"tabs": _tabs(3), "label": "x"})
        with subtests.test("chips: the one on has aria-current, check and count"):
            chips = [
                {"label": "Dra. A", "url": "?a=1", "current": True, "count": 3},
                {"label": "Dr. B", "url": "?b=1", "count": 0},
            ]
            html = render_to_string(C + "filter-chips.html", {"chips": chips, "label": "Agenda"})
            assert '<a class="chip" href="?a=1" aria-current="true"><svg' in html
            assert '<a class="chip" href="?b=1">Dr. B<span class="chip-count">0</span></a>' in html
        with subtests.test("segmented has the keyboard hook"):
            html = render_to_string(
                C + "segmented.html", {"options": [{"label": "Dia", "url": "?d", "current": True}], "label": "Vista"}
            )
            assert 'data-segmented><a href="?d" aria-current="true">Dia</a>' in html
        with subtests.test("segmented draws a count as a pill, zero included"):
            options = [{"label": "Dia", "url": "?d", "count": 0}, {"label": "Mês", "url": "?m", "count": None}]
            html = render_to_string(C + "segmented.html", {"options": options, "label": "Vista"})
            assert '<a href="?d">Dia <span class="counter">0</span></a><a href="?m">Mês</a>' in html
