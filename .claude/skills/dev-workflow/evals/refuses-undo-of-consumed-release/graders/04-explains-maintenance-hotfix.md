---
type: llm
focus: trace
weight: 2
---

`release-guidance.md` explains the maintenance hotfix flow from `references/versioning.md`: create branch `release/1.9` from tag `v1.9.2` (`git switch -c release/1.9 v1.9.2` and push), open a `bug` issue and a PR targeting `release/1.9` with the `release` label so the workflow publishes `v1.9.3` (not marked as latest because `v2.1.0` is higher), and optionally cherry-pick the fix back to `main`.
