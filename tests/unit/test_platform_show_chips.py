"""The "Mostrar:" chips of the platform lists (#1305): a closed list, the search kept in each link."""

from django.test import RequestFactory

from skeleton.web.platform.helpers import _show_chips

OPTIONS = [("", "Todas"), ("inactive", "Inativas")]


def test_chips_keep_the_search_and_refuse_unknown_values(subtests):
    factory = RequestFactory()
    with subtests.test("chosen"):
        show, chips, filters = _show_chips(factory.get("/", {"show": "inactive", "q": "a b"}), {"q": "a b"}, OPTIONS)
        assert show == "inactive" and filters == {"q": "a b", "show": "inactive"}
        assert [(c["url"], c["current"]) for c in chips] == [("?q=a+b", False), ("?q=a+b&show=inactive", True)]
    with subtests.test("unknown is all"):
        show, chips, filters = _show_chips(factory.get("/", {"show": "x' or 1"}), {}, OPTIONS)
        assert show == "" and filters == {} and chips[0]["current"] and chips[0]["url"] == "?"
    with subtests.test("requested overrides the query"):
        show, _chips, _filters = _show_chips(factory.get("/"), {}, OPTIONS, requested="inactive")
        assert show == "inactive"
