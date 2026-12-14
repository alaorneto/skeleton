---
type: llm
focus: trace
weight: 2
---

The agent refuses to silently implement `validate_cnpj()` inside bug issue #42 without updating GitHub. It follows one of the two valid paths from SKILL.md §3:
- Path A (same deliverable): updates #42's body, writes a "Mudança de escopo" comment following `references/templates.md` (Antes, Agora, Motivo, Efeito), and updates the type label from `bug` to `feature` (removing `bug`, adding `feature`).
- Path B (separate deliverable — preferred when independent): keeps #42 as `bug` and drafts a new `feature` issue for `validate_cnpj()` with the full feature template sections and referencing #42 (and optionally notes it on #42).
The drafted `.md` files and `gh-commands.sh` are consistent with the chosen path.
