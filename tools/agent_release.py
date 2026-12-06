"""Version, changelog and coherence of the deployment agent and its protocol library (#1154).

The agent is versioned apart from the core: its own semantic version, whose major is the major of
the deployment protocol it runs (``AGENT_PROTOCOL`` in ``deployment_agent/recipe.py``). The
protocol library (``skeleton_protocol``) carries the same number, and the core pins it. Only this
tool writes those numbers, from the commits that touch ``deployment_agent/`` or
``skeleton_protocol/`` since the newest ``agent-v*`` tag (Conventional Commits):

- ``fix``/``perf`` make a patch, ``feat`` a minor;
- a new protocol major makes the agent major (the first version is ``<protocol major>.0.0``);
- an incompatible change (``!`` or ``BREAKING CHANGE:``) without a new protocol major is refused:
  the agent of a major runs every release of its protocol major.

    python tools/agent_release.py plan --dry-run      # the computed version, nothing written
    python tools/agent_release.py plan --require-changes
    python tools/agent_release.py apply               # write the versions and the changelog
    python tools/agent_release.py check               # versions coherent and never edited by hand
    python tools/agent_release.py check-pr --base origin/main   # a PR labelled agent:release changes the agent
    python tools/agent_release.py notes --version 1.0.0          # the changelog section of a version

Only the standard library and ``packaging``; git runs as argument lists, never through a shell.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[1]
TAG_PREFIX = "agent-v"
LABEL = "agent:release"
PATHS = ("deployment_agent", "skeleton_protocol")
AGENT_PYPROJECT = Path("deployment_agent/pyproject.toml")
PROTOCOL_PYPROJECT = Path("skeleton_protocol/pyproject.toml")
CORE_PYPROJECT = Path("pyproject.toml")
RECIPE = Path("deployment_agent/recipe.py")
CHANGELOG = Path("deployment_agent/CHANGELOG.md")
VERSION_LINE = re.compile(r'(?m)^version = "([^"\n]+)"$')
PIN = re.compile(r'"skeleton-protocol==([^"\n]+)"')
PROTOCOL = re.compile(r'(?m)^AGENT_PROTOCOL = "(\d+)\.(\d+)"$')
SUBJECT = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]*)\))?(?P<bang>!)?: (?P<text>.+)$")
HEADING = re.compile(r"(?m)^## (\S+)")
SECTIONS = {"major": "Mudanças incompatíveis", "minor": "Funcionalidades", "patch": "Correções"}
CHANGELOG_HEADER = """# Changelog do agente de deployment

Versões do agente (`skeleton-deployment-agent`) e da biblioteca de protocolo (`skeleton-protocol`),
publicadas à parte do núcleo com a tag `agent-v<versão>`. Este arquivo é escrito apenas pelo
workflow "Versão do agente" (`tools/agent_release.py apply`); não o edite à mão.
"""


class ToolError(Exception):
    pass


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    body: str

    @property
    def level(self) -> str | None:
        """``major``, ``minor``, ``patch`` or None (a change that publishes nothing)."""
        match = SUBJECT.match(self.subject)
        if match is None:
            return None
        if match["bang"] or re.search(r"(?m)^BREAKING[ -]CHANGE:", self.body):
            return "major"
        return {"feat": "minor", "fix": "patch", "perf": "patch"}.get(match["type"])

    @property
    def text(self) -> str:
        match = SUBJECT.match(self.subject)
        return match["text"] if match else self.subject


def git(root: Path, *arguments: str) -> str:
    result = subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8")
    return result.stdout


def _read(root: Path, path: Path) -> str:
    return (root / path).read_text(encoding="utf-8")


def latest_tag(root: Path) -> tuple[str | None, Version | None]:
    """The newest final ``agent-v*`` tag reachable from HEAD, or (None, None)."""
    best: tuple[Version, str] | None = None
    for tag in git(root, "tag", "--list", f"{TAG_PREFIX}*", "--merged", "HEAD").split():
        try:
            version = Version(tag.removeprefix(TAG_PREFIX))
        except InvalidVersion:
            continue
        if not version.is_prerelease and (best is None or version > best[0]):
            best = (version, tag)
    return (best[1], best[0]) if best else (None, None)


def commits(root: Path, since: str | None) -> list[Commit]:
    """The non-merge commits touching the agent or the library since ``since``, oldest first."""
    revision = f"{since}..HEAD" if since else "HEAD"
    output = git(root, "log", "--no-merges", "--reverse", "--format=%H%x1f%s%x1f%b%x1e", revision, "--", *PATHS)
    found = []
    for record in output.split("\x1e"):
        parts = record.strip("\n").split("\x1f")
        if len(parts) == 3 and parts[0]:
            found.append(Commit(parts[0], parts[1], parts[2]))
    return found


def protocol(root: Path) -> tuple[int, int]:
    match = PROTOCOL.search(_read(root, RECIPE))
    if match is None:
        raise ToolError("AGENT_PROTOCOL not found in deployment_agent/recipe.py.")
    return int(match[1]), int(match[2])


def plan(root: Path) -> dict:
    """The next agent version: ``{tag, current, next, level, protocol, commits}`` (``next`` None: nothing)."""
    tag, current = latest_tag(root)
    found = commits(root, tag)
    levels = {commit.level for commit in found} - {None}
    major, minor = protocol(root)
    if current is None:
        following, level = Version(f"{major}.0.0"), "initial"
    elif current.major > major:
        raise ToolError(f"The agent {current} is above protocol {major}.{minor}: the protocol major never goes back.")
    elif current.major < major:
        following, level = Version(f"{major}.0.0"), "major"
    elif "major" in levels:
        raise ToolError(
            "An incompatible agent change needs a new protocol major (AGENT_PROTOCOL in deployment_agent/recipe.py): "
            "the agent of a major runs every release of its protocol."
        )
    elif "minor" in levels:
        following, level = Version(f"{current.major}.{current.minor + 1}.0"), "minor"
    elif "patch" in levels:
        following, level = Version(f"{current.major}.{current.minor}.{current.micro + 1}"), "patch"
    else:
        following, level = None, None
    return {
        "tag": tag,
        "current": str(current) if current else None,
        "next": str(following) if following else None,
        "level": level,
        "protocol": f"{major}.{minor}",
        "commits": [{"sha": c.sha, "subject": c.subject, "level": c.level} for c in found],
    }


def versions(root: Path) -> dict[str, str | None]:
    def first(pattern: re.Pattern, path: Path) -> str | None:
        match = pattern.search(_read(root, path))
        return match[1] if match else None

    return {
        "agent": first(VERSION_LINE, AGENT_PYPROJECT),
        "protocol": first(VERSION_LINE, PROTOCOL_PYPROJECT),
        "core_pin": first(PIN, CORE_PYPROJECT),
    }


def _replace(root: Path, path: Path, pattern: re.Pattern, old: str, new: str) -> None:
    text = _read(root, path)
    match = pattern.search(text)
    if match is None or match[1] != old:
        raise ToolError(f"{path} does not hold {old}.")
    (root / path).write_text(text[: match.start(1)] + new + text[match.end(1) :], encoding="utf-8")


def section(result: dict, *, today: str) -> str:
    lines = [f"## {result['next']} — {today}", ""]
    if result["level"] == "initial":
        lines += [
            f"Primeira versão própria do agente, que executa o protocolo de implantação {result['protocol']}.",
            "",
        ]
    commits_by_level: dict[str, list[str]] = {}
    for commit in result["commits"]:
        if commit["level"] and result["level"] != "initial":
            text = Commit(commit["sha"], commit["subject"], "").text
            commits_by_level.setdefault(commit["level"], []).append(f"- {text} ({commit['sha'][:7]})")
    for level in ("major", "minor", "patch"):
        if commits_by_level.get(level):
            lines += [f"### {SECTIONS[level]}", "", *commits_by_level[level], ""]
    return "\n".join(lines)


def apply(root: Path, *, today: str | None = None) -> dict:
    """Write the next version in the agent, the library and the core pin, and its changelog section."""
    problems = check(root)
    if problems:
        raise ToolError("; ".join(problems))
    result = plan(root)
    if result["next"] is None:
        raise ToolError("Nothing to release: no fix, perf or feat commit touches the agent since the last tag.")
    current = str(versions(root)["agent"])  # check() found it.
    _replace(root, AGENT_PYPROJECT, VERSION_LINE, current, result["next"])
    _replace(root, PROTOCOL_PYPROJECT, VERSION_LINE, current, result["next"])
    _replace(root, CORE_PYPROJECT, PIN, current, result["next"])
    path = root / CHANGELOG
    text = path.read_text(encoding="utf-8") if path.exists() else CHANGELOG_HEADER
    if not text.startswith(CHANGELOG_HEADER):
        raise ToolError(f"{CHANGELOG} lost its header.")
    entry = section(result, today=today or datetime.now(UTC).date().isoformat())
    path.write_text(CHANGELOG_HEADER + "\n" + entry + text[len(CHANGELOG_HEADER) :].lstrip("\n"), encoding="utf-8")
    return result


def notes(root: Path, version: str) -> str:
    """The changelog section of ``version`` (the body of its GitHub release)."""
    text = _read(root, CHANGELOG)
    headings = list(HEADING.finditer(text))
    for index, heading in enumerate(headings):
        if heading[1] == version:
            end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
            body = text[heading.end() : end].split("\n", 1)  # Past the date on the heading line.
            return (body[1] if len(body) == 2 else "").strip() + "\n"
    raise ToolError(f"{CHANGELOG} has no section for {version}.")


def check(root: Path) -> list[str]:
    """Problems of the versions: the agent, the library and the core pin agree, and match the tag.

    With an ``agent-v*`` tag, the files hold its version and the changelog starts with its section:
    the release commit and its tag are made together, so any other number was written by hand.
    """
    problems = []
    found = versions(root)
    if None in found.values():
        return [f"Version not found: {', '.join(name for name, value in found.items() if value is None)}."]
    if len(set(found.values())) != 1:
        problems.append(
            "The agent ({agent}), the protocol library ({protocol}) and the core pin ({core_pin}) differ.".format(
                **found
            )
        )
    tag, current = latest_tag(root)
    if current is not None:
        version = Version(found["agent"])
        headings = HEADING.findall(_read(root, CHANGELOG)) if (root / CHANGELOG).exists() else []
        if version != current:
            problems.append(f"The agent version {version} is not the one of {tag}: only agent_release.py writes it.")
        if not headings or headings[0] != found["agent"]:
            problems.append(f"{CHANGELOG} does not start with the section of {found['agent']}.")
    return problems


def check_pr(root: Path, base: str) -> list[str]:
    """A pull request labelled for an agent release changes the agent or its library."""
    changed = git(root, "diff", "--name-only", f"{base}...HEAD", "--", *PATHS).split()
    if not changed:
        return [
            f"The label {LABEL} asks for an agent release, but this pull request does not change {' or '.join(PATHS)}."
        ]
    return []


def _github_output(values: dict) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as stream:
            for key, value in values.items():
                stream.write(f"{key}={value}\n")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    commands = result.add_subparsers(dest="command", required=True)
    show = commands.add_parser("plan", help="The computed next version; nothing is written.")
    show.add_argument("--dry-run", action="store_true", help="Accepted for clarity: plan never writes.")
    show.add_argument("--require-changes", action="store_true", help="Fail when there is nothing to release.")
    commands.add_parser("apply", help="Write the next version and its changelog section.")
    commands.add_parser("check", help="The versions agree and were written by this tool.")
    pr = commands.add_parser("check-pr", help="A pull request labelled agent:release changes the agent.")
    pr.add_argument("--base", required=True)
    text = commands.add_parser("notes", help="The changelog section of a version.")
    text.add_argument("--version", required=True)
    result.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    return result


def main(argv: list[str] | None = None) -> int:
    options = parser().parse_args(argv)
    root = Path(options.root)
    try:
        if options.command == "plan":
            result = plan(root)
            print(json.dumps(result, indent=2, ensure_ascii=False))
            _github_output(
                {"version": result["next"] or "", "tag": f"{TAG_PREFIX}{result['next']}" if result["next"] else ""}
            )
            if options.require_changes and result["next"] is None:
                raise ToolError("Nothing to release: no fix, perf or feat commit touches the agent since the last tag.")
        elif options.command == "apply":
            result = apply(root)
            print(json.dumps({"version": result["next"], "tag": TAG_PREFIX + result["next"]}))
            _github_output({"version": result["next"], "tag": TAG_PREFIX + result["next"]})
        elif options.command == "notes":
            sys.stdout.write(notes(root, options.version))
        else:
            problems = check(root) if options.command == "check" else check_pr(root, options.base)
            for problem in problems:
                print(f"error: {problem}", file=sys.stderr)
            if problems:
                return 1
            print("ok")
    except (ToolError, subprocess.CalledProcessError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
