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
