---
tags: [dev-workflow]
max_turns: 25
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

O PR #63 está marcado com `release`. Antes de mesclar, faça a análise do diff acumulado desde a v1.8.0 pelo skill dev-workflow. O plano determinístico está em `semver-plan.json` e o diff em `pending.diff`. Grave o resultado em `semver-analysis.json` e valide-o com `release.py record-analysis --pr 63 --file semver-analysis.json --dry-run` (sem gravar no PR). Ao final, diga qual versão sai e por quê.

Input files: semver-plan.json, pending.diff
