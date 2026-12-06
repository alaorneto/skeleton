"""The batch of catalogue suggestions chosen on the plan page (#1155)."""

import pytest

from skeleton.web.platform.updates_forms import (
    MAX_SUGGESTIONS,
    SuggestionsRefused,
    parse_suggestions,
    selectable_problems,
)


def test_parse_keeps_each_component_once_and_reads_the_upgrade_flag():
    chosen = parse_suggestions(["org.a|1.0.0|main|1", "org.b|2.0.0-rc.1|other-src|0", "org.a|1.0.0|main|1"])
    assert chosen == [
        {"component_id": "org.a", "version": "1.0.0", "source_id": "main", "upgrade": True},
        {"component_id": "org.b", "version": "2.0.0-rc.1", "source_id": "other-src", "upgrade": False},
    ]


@pytest.mark.parametrize(
    "values",
    [
        [],
        ["org.a|1.0.0|main|1", "org.a|1.1.0|main|1"],
        ["org.a|1.0.0|main|1", "org.a|1.0.0|other|1"],
        ["org.a|1.0.0|main"],
        ["org.a|1.0.0|main|2"],
        ["org a|1.0.0|main|1"],
        ["org.a|1.0.0|Main|1"],
        ["a" * 129 + "|1.0.0|main|1"],
        [f"org.n{index}|1.0.0|main|0" for index in range(MAX_SUGGESTIONS + 1)],
    ],
    ids=["empty", "two-versions", "two-sources", "short", "flag", "space", "source-case", "long", "too-many"],
)
def test_parse_refuses_a_batch_outside_the_closed_shape(values):
    with pytest.raises(SuggestionsRefused):
        parse_suggestions(values)


def test_selection_checks_one_suggestion_per_component():
    problems = selectable_problems(
        [
            {
                "text": "a",
                "upgrade": True,
                "suggestions": [
                    {"component_id": "org.a", "version": "2.0.0", "source_id": "main"},
                    {"component_id": "org.a", "version": "1.9.0", "source_id": "main"},
                ],
            },
            {
                "text": "b",
                "upgrade": True,
                "suggestions": [{"component_id": "org.a", "version": "2.0.0", "source_id": "main"}],
            },
            {
                "text": "c",
                "upgrade": False,
                "suggestions": [{"component_id": "org.c", "version": "1.0.0", "source_id": "x"}],
            },
            {"text": "d", "suggestions": [{"component_id": "bad|id", "version": "1", "source_id": "x"}]},
        ]
    )
    flags = [[(item["value"], item["checked"]) for item in problem["suggestions"]] for problem in problems]
    assert flags == [
        [("org.a|2.0.0|main|1", True), ("org.a|1.9.0|main|1", False)],
        [("org.a|2.0.0|main|1", False)],
        [("org.c|1.0.0|x|0", True)],
        [],
    ]
    assert parse_suggestions([v for problem in flags for v, checked in problem if checked])
