# Changelog do agente de deployment

Versões do agente (`skeleton-deployment-agent`) e da biblioteca de protocolo (`skeleton-protocol`),
publicadas à parte do núcleo com a tag `agent-v<versão>`. Este arquivo é escrito apenas pelo
workflow "Versão do agente" (`tools/agent_release.py apply`); não o edite à mão.

## 1.2.0 — 2026-12-26

### Funcionalidades

- generate the first key of an empty keyring on the page (4365589)
- check what the apps need from the instance before anything starts (5cc2a8c)

### Correções

- keep the container healthy while it serves the maintenance page (7f7a734)
- refuse a plan whose rollback does not fit in the lock table (ab0b83d)
- keep a service that waits for its release out of the healthy state (2a8b76d)
## 1.1.0 — 2026-12-24

### Funcionalidades

- keep one configuration for every node of an instance (0c5f779)
- include a node by code and approval, and rotate the key on every node (eca3140)

### Correções

- repassar SKELETON_BUNDLED_RETAINED a todos os perfis do agente (e2628e9)
- prove who asks and who answers on the bus (e74e3d3)
- close the gaps the security review found (5434230)
- wait for the new configuration when one node grows (b30eac9)
- name the CA file a new node cannot read (4d3632f)
## 1.0.0 — 2026-12-22

Primeira versão própria do agente, que executa o protocolo de implantação 1.0.
