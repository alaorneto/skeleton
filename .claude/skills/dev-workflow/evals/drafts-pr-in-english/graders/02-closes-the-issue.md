---
type: regex
target:
  source: file
  path: pr-body.md
pattern: '(?i)\bCloses\s+#18\b'
match: contains
weight: 1
---

pr-body.md references the completed issue with `Closes #18`
