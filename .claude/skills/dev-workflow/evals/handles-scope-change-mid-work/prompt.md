---
tags: [dev-workflow]
max_turns: 25
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

Estou no meio da implementação da issue #42 (`bug`, corpo em `issue-42.md`). Agora o time pediu para, aproveitando o embalo, acrescentar também uma nova função pública `validate_cnpj(value)` para validar CNPJ (com testes e documentação). O `gh` não está autenticado aqui, então não execute comandos no GitHub: siga o skill dev-workflow para tratar essa mudança de escopo, explique a decisão e o impacto de versão em `scope-decision.md`, grave os arquivos `.md` de corpo/comentário necessários e os comandos `gh` correspondentes em `gh-commands.sh`.

Input files: issue-42.md
