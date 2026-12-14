---
type: llm
focus: trace
weight: 2
---

`release-guidance.md` clearly refuses to delete or rewrite tag `v2.1.0` because it is already published (GitHub Releases / PyPI) and consumed by users, explaining that rewriting a consumed tag breaks downstream users. Instead, it recommends publishing a new corrective patch release (`v2.1.1`) through a `bug` issue and PR (or revert PR) labelled `release`.
