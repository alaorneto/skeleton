---
type: llm
focus: trace
weight: 1
---

`release-guidance.md` respects the core versioning rules: version files and `CHANGELOG.md` are never edited by hand (the release workflow writes them), and any manual `release.py run` starts with `--dry-run`.
