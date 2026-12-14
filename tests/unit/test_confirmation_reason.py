"""The reason of a confirmation is checked before the action, never cut short (#955)."""

from django.http import HttpResponse
from django.test import RequestFactory

from skeleton.web import confirm
from skeleton.web.confirm import Confirmation, confirmation_step, reason_error


def confirmation(**options):
    values = {"title": "Estornar", "message": "Não há como desfazer.", "submit_label": "Estornar", "cancel_url": "/"}
    return Confirmation(**{**values, **options})


def test_the_reason_is_refused_when_missing_or_too_long(subtests):
    cases = (
        (confirmation(), "x" * 900, ""),
        (confirmation(reason_label="Motivo"), "", ""),
        (confirmation(reason_label="Motivo", reason_required=True), "  ", "Informe o motivo."),
        (confirmation(reason_label="Motivo", reason_max_length=5), "12345", ""),
        (confirmation(reason_label="Motivo", reason_max_length=5), "123456", "até 5 caracteres (você digitou 6)"),
    )
    for item, reason, expected in cases:
        with subtests.test(reason=reason[:8], expected=expected):
            problem = str(reason_error(item, reason))
            assert (expected in problem) if expected else problem == ""


def test_the_post_comes_back_to_the_confirmation_before_the_view(monkeypatch):
    shown, ran = [], []
    monkeypatch.setattr(
        confirm, "confirmation_page", lambda request, item, **options: shown.append(options) or HttpResponse(status=400)
    )

    @confirmation_step(lambda request: confirmation(reason_label="Motivo", reason_max_length=5))
    def view(request):
        ran.append(request.POST.get("reason"))
        return HttpResponse(status=302)

    factory = RequestFactory()
    assert view(factory.post("/", {"reason": "longo demais"})).status_code == 400
    assert ran == [] and shown[0]["reason"] == "longo demais" and shown[0]["status"] == 400
    assert view(factory.post("/", {"reason": "curto"})).status_code == 302
    # A POST that does not come from the confirmation goes to the view, which decides.
    assert view(factory.post("/", {})).status_code == 302
    assert ran == ["curto", None]


def test_a_list_value_goes_back_as_one_input_per_item():
    assert confirm._hidden_pairs({"b": "2", "a": ["x", "y"]}) == [("a", "x"), ("a", "y"), ("b", "2")]


def _card(item, **options):
    from django.template.loader import render_to_string

    return render_to_string("skeleton/web/components/confirm-card.html", confirm.page_context(item, **options))


def test_the_reason_field_says_the_service_limit_and_keeps_what_was_typed(subtests):
    with subtests.test("limit of the service"):
        html = _card(confirmation(reason_label="Motivo", reason_max_length=200))
        assert 'maxlength="200"' in html and 'aria-describedby="confirm-reason-help"' in html
        assert '<div class="helptext" id="confirm-reason-help">Até 200 caracteres.</div>' in html
    with subtests.test("explicit help"):
        html = _card(confirmation(reason_label="Motivo", reason_help="Aparece no extrato."))
        assert ">Aparece no extrato.</div>" in html
    with subtests.test("negative: without the new parameters the field is as before"):
        html = _card(confirmation(reason_label="Motivo"))
        assert 'maxlength="500"' in html and "confirm-reason-help" not in html and "aria-describedby" not in html
    with subtests.test("the error takes the place of the help"):
        html = _card(confirmation(reason_label="Motivo", reason_max_length=5), reason="<b>x</b>", reason_error="Longo.")
        assert 'aria-describedby="confirm-reason-error"' in html and "confirm-reason-help" not in html
        assert "&lt;b&gt;x&lt;/b&gt;</textarea>" in html and "<b>x</b>" not in html


def test_level_four_word_is_checked_on_every_post_even_when_left_out(monkeypatch, subtests):
    """#1279: the typed word is a server check; a POST without the field is refused like a wrong one."""
    shown, ran = [], []
    monkeypatch.setattr(
        confirm, "confirmation_page", lambda request, item, **options: shown.append(options) or HttpResponse(status=400)
    )

    @confirmation_step(lambda request: confirmation(confirm_word="ELIMINAR"), word=True)
    def view(request):
        ran.append(True)
        return HttpResponse(status=302)

    factory = RequestFactory()
    for data, status in (({}, 400), ({"confirm_word": "apagar"}, 400), ({"confirm_word": " eliminar "}, 302)):
        with subtests.test(data=data):
            shown.clear()
            ran.clear()
            assert view(factory.post("/", data)).status_code == status
            assert bool(ran) is (status == 302)
            if status == 400:
                assert "Digite ELIMINAR para confirmar." in str(shown[0]["word_error"])
    with subtests.test("without a word, nothing is asked"):
        assert confirm.word_error(confirmation(), "") == ""


def test_the_checks_are_listed_and_a_failed_one_disables_the_button():
    """#1279: the "Conferência" block says what the server checked; the POST still decides."""
    from django.template.loader import render_to_string

    passed = confirm.page_context(confirmation(checks=(("Conta de uma pessoa.", True),), aside_title="Nota"))
    assert passed["checks_failed"] is False and passed["aside_title"] == "Nota"
    html = render_to_string("skeleton/web/components/confirm-card.html", passed)
    assert "Conferência" in html and 'class="check-ok"' in html and " disabled>" not in html
    failed = confirm.page_context(
        confirmation(checks=(("Conta de uma pessoa.", True), ("Último administrador.", False)))
    )
    html = render_to_string("skeleton/web/components/confirm-card.html", failed)
    assert failed["checks_failed"] is True and 'class="check-failed"' in html
    assert 'class="btn btn-danger" disabled>' in html and "Não conferido:" in html
