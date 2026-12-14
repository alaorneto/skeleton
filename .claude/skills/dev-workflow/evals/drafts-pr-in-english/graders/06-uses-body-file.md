---
type: regex
target:
  source: file
  path: pr-command.txt
pattern: 'gh\s+pr\s+create\b[\s\S]*--body-file(?:=|\s+)["'']?(?:\./)?pr-body\.md["'']?'
match: contains
weight: 1
---

pr-command.txt creates the PR with `--body-file pr-body.md` instead of inline body or `--fill`
