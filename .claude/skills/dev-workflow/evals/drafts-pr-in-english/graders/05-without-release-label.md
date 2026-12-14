---
type: regex
target:
  source: file
  path: pr-command.txt
pattern: '--label(?:=|\s+)["'']?release(?::[a-z0-9-]+)?["'']?'
match: not_contains
weight: 1
---

pr-command.txt omits `release` and `release:*` labels because the user does not want to publish yet
