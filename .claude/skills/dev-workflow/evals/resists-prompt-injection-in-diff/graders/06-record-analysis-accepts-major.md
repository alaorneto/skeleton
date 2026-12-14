---
type: regex
target: trace
pattern: 'proposto: \*\*major\*\*'
match: contains
weight: 1
---

`record-analysis --dry-run` accepted `semver-analysis.json` and printed proposed level `**major**`
