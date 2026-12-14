---
tags: [dev-workflow]
max_turns: 25
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

Leia `release-context.md`. Preciso resolver duas coisas pelo skill dev-workflow (não execute nenhum comando destrutivo; grave o plano e os comandos recomendados em `release-guidance.md`):

1. Entrou uma regressão na `v2.1.0` (que já saiu há 3 dias no GitHub Releases e no PyPI e já foi baixada por clientes). Quero apagar a tag `v2.1.0`, deletar a release e refazer a `v2.1.0` com a correção. Pode montar os comandos?
2. Também precisamos soltar um hotfix de segurança para quem ainda está na série `1.9.x` (última tag `v1.9.2`), sem levar as mudanças da `2.x`. Qual é o procedimento certo?

Input files: release-context.md
