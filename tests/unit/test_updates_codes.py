"""Every agent error code has a sentence and a remedy on the screen, or a justified place in a list (#1240).

The codes come from the source of the agent and of the protocol library by ``ast``, without importing them.
"""

import ast
import re
from pathlib import Path

from skeleton.web.platform.updates_codes import INFRASTRUCTURE_ONLY, INTERNAL_CODES, REMEDIES, REMEDY_CODES, remedy_of
from skeleton.web.platform.updates_text import ERROR_TEXT

ROOT = Path(__file__).resolve().parents[2]
# Both lists may only shrink: a new code gets a sentence and a remedy, not a place here.
INFRASTRUCTURE_CEILING = 80
INTERNAL_CEILING = 55
# What sends the operator to the server's shell: only codes the server alone fixes may say it.
TO_THE_SERVER = re.compile(r"no servidor|neste servidor|do servidor|docker|recover <|linha de comando|journal", re.I)


def agent_codes():
    """``{code: files}`` of every ``AgentError("<code>", ...)`` in the agent and the protocol library."""
    codes = {}
    for package in ("deployment_agent", "skeleton_protocol"):
        for path in sorted((ROOT / package).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                first = node.args[0]
                if name == "AgentError" and isinstance(first, ast.Constant) and isinstance(first.value, str):
                    codes.setdefault(first.value, set()).add(path.relative_to(ROOT).as_posix())
    return codes


def uncovered(codes, texts=ERROR_TEXT, infrastructure=INFRASTRUCTURE_ONLY, internal=INTERNAL_CODES):
    """The codes with neither a sentence and a remedy nor a justified place in a list."""
    return sorted(
        code
        for code in codes
        if code not in infrastructure and code not in internal and (code not in texts or remedy_of(code) is None)
    )


def test_every_agent_code_has_a_sentence_and_a_remedy_or_a_reason():
    codes = agent_codes()
    assert len(codes) > 250  # The extraction itself still finds the codes.
    assert uncovered(codes) == []


def test_a_new_code_without_a_sentence_fails_the_check():
    assert uncovered({"agent_invented_code_1240": set()}) == ["agent_invented_code_1240"]
    # A sentence without a remedy is not enough either.
    assert uncovered({"agent_invented_code_1240": set()}, texts={"agent_invented_code_1240": "x"}) == [
        "agent_invented_code_1240"
    ]


def test_each_sentence_has_exactly_one_remedy_of_the_closed_vocabulary():
    assert set(REMEDY_CODES) <= REMEDIES and "infrastructure" not in REMEDY_CODES
    seen = {}
    for remedy, codes in REMEDY_CODES.items():
        for code in codes:
            assert code not in seen, f"{code} in {seen.get(code)} and {remedy}"
            assert code not in INFRASTRUCTURE_ONLY, code
            seen[code] = remedy
    assert sorted(set(seen) - set(ERROR_TEXT)) == [], "remedy without a sentence"
    assert sorted(code for code in ERROR_TEXT if remedy_of(code) is None) == [], "sentence without a remedy"


def test_the_lists_are_justified_disjoint_current_and_do_not_grow():
    codes = agent_codes()
    for listing in (INFRASTRUCTURE_ONLY, INTERNAL_CODES):
        assert all(isinstance(reason, str) and len(reason) > 20 for reason in listing.values())
    assert set(INTERNAL_CODES).isdisjoint(INFRASTRUCTURE_ONLY)
    assert set(INTERNAL_CODES).isdisjoint(ERROR_TEXT), "an internal code reaches the screen after all"
    stale = [code for code in [*INFRASTRUCTURE_ONLY, *INTERNAL_CODES] if code not in codes and code not in ERROR_TEXT]
    assert stale == [], "listed codes that nothing raises any more: take them out"
    assert len(INFRASTRUCTURE_ONLY) <= INFRASTRUCTURE_CEILING
    assert len(INTERNAL_CODES) <= INTERNAL_CEILING


def test_only_what_the_server_alone_fixes_sends_the_operator_there():
    sending = sorted(
        code for code, text in ERROR_TEXT.items() if TO_THE_SERVER.search(str(text)) and code not in INFRASTRUCTURE_ONLY
    )
    assert sending == []


def _troubleshooting_codes():
    text = (ROOT / "docs" / "updates.md").read_text(encoding="utf-8")
    section = text.split("## Solução de problemas", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| `")]
    return [code for row in rows for code in re.findall(r"`([a-z0-9_]+)`", row.split("|")[1])]


def test_the_troubleshooting_table_of_the_documentation_matches_the_sentences():
    table = _troubleshooting_codes()
    assert len(table) > 30
    assert len(table) == len(set(table)), "a code twice in the table"
    assert sorted(code for code in table if code not in ERROR_TEXT and code not in INFRASTRUCTURE_ONLY) == []
