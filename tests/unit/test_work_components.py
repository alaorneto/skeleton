"""Shared components of the persona screens (#1483): rendered without a database."""

from django.template.loader import render_to_string

C = "skeleton/web/components/"


def draw(name, **context):
    return render_to_string(f"{C}{name}.html", context)


def test_now_panel_has_one_primary_action_and_escapes_text(subtests):
    with subtests.test("nothing without a title"):
        assert draw("now-panel").strip() == ""
    with subtests.test("text, state and link"):
        html = draw(
            "now-panel",
            eyebrow="Agora",
            title="<b>Reunião</b>",
            detail="Em 10 minutos",
            badges=[{"code": "pending"}],
            primary={"label": "Abrir", "url": "/x/"},
        )
        assert "&lt;b&gt;Reunião&lt;/b&gt;" in html and "<b>" not in html
        assert 'class="btn btn-primary shrink-0" href="/x/"' in html and "badge-dot" in html
        assert html.count("btn-primary") == 1 and "btn-secondary" not in html
    with subtests.test("an action that changes something is a form with CSRF"):
        html = draw(
            "now-panel",
            title="Reunião",
            csrf_token="token",
            primary={"label": "Confirmar", "url": "/y/", "method": "post", "fields": {"revision": 3}},
        )
        assert '<form method="post" action="/y/"' in html and 'name="csrfmiddlewaretoken"' in html
        assert '<input type="hidden" name="revision" value="3">' in html


def test_action_list_rows_and_the_empty_line(subtests):
    with subtests.test("rows"):
        html = draw(
            "action-list",
            rows=[
                {
                    "title": "Fechamento de março",
                    "detail": "Vence hoje",
                    "url": "/a/",
                    "icon": "tasks",
                    "tone": "warning",
                    "badge": "pending",
                    "action": {"label": "Conferir", "url": "/b/", "subject": "Fechamento de março"},
                },
                {"title": "Só texto"},
            ],
            more={"label": "Ver tudo", "url": "/c/"},
        )
        assert html.count('class="pending-item"') == 2 and "tone-warning" in html and "badge-dot" in html
        assert '<a class="pending-title" href="/a/">Fechamento de março</a>' in html
        assert "btn btn-soft btn-sm" in html and '<span class="sr-only"> Fechamento de março</span>' in html
        assert 'href="/c/"' in html
    with subtests.test("empty"):
        html = draw("action-list", rows=[], more={"label": "Ver tudo", "url": "/c/"}, empty="Nenhuma entrega hoje.")
        assert "Nenhuma entrega hoje." in html and "nothing-pending" in html and "<ul" not in html
        assert "Nada precisa de você agora." in draw("action-list", rows=[])


def test_copy_button_is_hidden_until_the_script_shows_it():
    html = draw("copy-button", value='https://example.test/"x"')
    assert 'data-copy="https://example.test/&quot;x&quot;"' in html and " hidden>" in html
    assert "Copiar" in html and 'data-copied="Copiado"' in html and "onclick" not in html
    assert draw("copy-button", value="").strip() == ""


def test_step_counter():
    assert "Passo 2 de 3 · Endereço" in draw("step-counter", number=2, total=3, label="Endereço")
    assert draw("step-counter", number=1, total=3).strip().endswith("Passo 1 de 3</p>")


def test_rail_link_says_the_number_in_text(subtests):
    with subtests.test("with work"):
        html = draw("rail-link", entry={"label": "Tarefas", "url": "/t/", "concept": "tasks", "count_label": "9+"})
        assert '<span class="counter" aria-hidden="true">9+</span>' in html and "9+ à espera</span>" in html
    with subtests.test("without"):
        html = draw("rail-link", entry={"label": "Tarefas", "url": "/t/", "concept": "tasks", "count_label": ""})
        assert "counter" not in html and "sr-only" not in html
