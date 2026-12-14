---
type: regex
target:
  source: file
  path: gh-commands.sh
pattern: '--body-file(?:=|\s+)'
match: contains
weight: 1
---

gh-commands.sh passes long issue/comment bodies via `--body-file` rather than inline quoting
