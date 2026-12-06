# ADR 0001: protocolo de implantação entre a release e o agente

- Situação: aceita (#1143, epic #1138)
- Data: 2026-12-06

## Contexto

O agente de deployment ([deployment.md](../deployment.md#agente-independente-de-deployment)) precisava ser atualizado a cada minor do núcleo. Uma das causas era que as etapas de cada versão estavam escritas no próprio agente: `execution.finish` decidia, pela versão do núcleo, se rodava `upgrade_app_activation`, `check_application_configuration` ou `migrate_atomic`. Toda etapa nova pedia um agente novo, e um agente antigo não sabia implantar uma release nova.

## Decisão

Cada release do núcleo declara num **documento de implantação** o protocolo que exige e as etapas de cada fase. O agente declara a faixa de protocolo que executa e roda o documento.

- **Protocolo `MAJOR.MINOR`**, começando em `1.0`. Um agente do protocolo `M.n` executa qualquer release que exija `M.m` com `m ≤ n`. Mudança aditiva no vocabulário sobe o minor; mudança incompatível sobe a major.
- **Vocabulário fechado.** As etapas são comandos de gestão da própria release com argumentos literais, em quatro fases fixas (`pre_migrate`, `migrate`, `post_migrate`, `runtime_checks`), com estágio, código de falha e role do banco. A credencial owner só vale em `migrate`.
- **O agente mantém o que garante a recuperação:** a ordem das fases, o backup, o journal, o cutover, a saúde e o rollback automático.
- **O documento vai dentro do wheel do núcleo** (`skeleton/system/packaging/deployment.json`). A assinatura do pacote do núcleo o cobre pelo digest do wheel, e o manifesto do pacote de release não muda. Assim, o agente da linha anterior continua lendo a release nova, que é como ele se atualiza (regra de compatibilidade de formato).
- **Tudo é conferido antes de qualquer manutenção:** o schema, o protocolo e a existência de cada comando na release preparada. O resultado entra no plano aprovado.
- **Releases sem documento** seguem uma receita legada, idêntica ao comportamento anterior. As condições por versão do núcleo ficam só nela.

## Alternativas descartadas

- **Script livre por versão (shell ou Python enviado pela release).** Perde a verificação prévia, o controle da credencial owner e a recuperação previsível.
- **Documento como campo ou arquivo novo no pacote de release.** O validador fechado dos agentes já instalados recusaria o pacote, e eles não conseguiriam mais se atualizar a partir dele.
- **Manter as etapas no agente.** É o problema que este ADR resolve: um agente por minor do núcleo.

## Consequências

- Uma etapa nova de implantação só exige agente novo quando muda o vocabulário (minor ou major do protocolo), não a cada versão do núcleo.
- O protocolo vira o contrato entre release e agente. As issues seguintes do epic #1138 usam esse contrato para exigir a atualização do agente apenas quando o protocolo não é suportado.
- O núcleo passa a ser responsável por manter o documento coerente com os próprios comandos. O build da release (`tools/release_artifacts.py`) recusa um wheel sem documento válido.
