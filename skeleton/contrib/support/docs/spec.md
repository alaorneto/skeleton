# Chamados

A app Chamados (`skeleton_support`, `org.skeleton.support`, [#1285](https://github.com/alaorneto/skeleton/issues/1285); chamada "Suporte" até [#1327](https://github.com/alaorneto/skeleton/issues/1327)) é uma app first-party do núcleo (`kind: "bundled_app"`), ligada por `SKELETON_BUNDLED_APPS=support` e ativada por organização como qualquer app. Ela é o canal de suporte da plataforma ([decisão](../../../../docs/access-control.md#decisão-suporte-da-plataforma)): a administração de cada organização abre chamados para a equipe da plataforma, e outras apps podem registrar filas de atendimento próprias sobre as mesmas tabelas e o mesmo fluxo.

## Contract

### Tabelas

- `skeleton_support.ticket` (`Ticket`, `SecuredRecord`, exposta para leitura): código, fila, assunto, texto (`body`, em `sensitive_fields`), categoria, prioridade, situação (`status`), quem deve agir (`awaiting`), instância do fluxo e datas. `owner` é quem abriu. Nenhuma escrita genérica: criação, edição, exclusão e restauração pelo gateway, pela REST ou pelo CSV são recusadas (`RecordOperations()` vazio); só os serviços da app escrevem.
- `skeleton_support.ticketmessage` (`TicketMessage`, tabela derivada com `access_parent = ticket`): lado (`requester` ou `platform`), tipo (mensagem, solução, reabertura, cancelamento), texto e autor (`sysid`). Toda coluna é imutável: mensagens não se editam.
- Dado pessoal: só o `sysid` de quem abriu (`owner`) e de quem escreveu (`author`). O texto pode trazer qualquer coisa que a pessoa escreva e por isso é sensível: nunca vai para a auditoria em claro, para eventos, avisos nem para o índice da plataforma.

### Filas

- Fila da plataforma `skeleton_support.platform` (prefixo `CH`, categorias dúvida, problema, acesso, cobrança, sugestão): abre a administração da organização (`integrations.manage` e `access.manage`) e, desde 0.28.0 ([#1329](https://github.com/alaorneto/skeleton/issues/1329)), quem ela põe no grupo do perfil **Solicitantes à plataforma** (`skeleton_support.platform_requesters`, só leitura na tabela de chamados); a administração toda lê e responde todos do lado da organização; quem está no grupo lê e age (responder, confirmar, reabrir, cancelar) só nos que abriu, e deixa de abrir e de ler na hora em que sai do grupo, com os chamados ficando com a administração; os demais membros não leem nenhum; a plataforma responde pela tela `queue`.
- Filas de organização: registradas por outras apps com `register_queue` (`audience="organization"`). Abre quem tem `create` na tabela (perfil **Solicitantes de atendimento**); o chamado nasce compartilhado com o grupo do perfil **Atendentes** (`visibility="group"`), e cada pessoa desse grupo responde do lado do atendimento. Sem esse grupo na organização, a abertura é recusada (`no_agents`). A fila só funciona enquanto a app dona dela está efetiva.
- Cada fila numera os chamados com uma sequência própria, `<PREFIXO>-<ano>-<número:06d>`, sem lacunas por organização e ano.

### Ciclo de vida

O fluxo `skeleton_support.platform_ticket` (fila da plataforma) ou `skeleton_support.ticket` (filas de organização) conduz cada chamado. As ações das pessoas são sinais de passos `wait`, enviados pelos serviços junto com a mensagem e o espelho de situação; um sinal recusado pelo fluxo recusa a operação inteira (`flow_out_of_sync`).

- **Aberto** → resposta do atendimento → **Aguardando a organização** → resposta de quem abriu → **Em atendimento**.
- Solução do atendimento → **Resolvido** → confirmação → **Fechado**; reabertura com motivo → **Em atendimento**; sem resposta em 7 dias, o serviço `skeleton_support.auto_close` fecha.
- Quem abriu cancela enquanto o chamado não está encerrado (**Cancelado**, o fluxo é cancelado).
- Toda mudança exige `expected_revision` do chamado, sob `select_for_update`: duas respostas à mesma revisão têm um só vencedor (`stale_revision`).

### Plataforma

- O índice do núcleo (`PlatformSupportService.publish`) recebe só código, assunto, situação, prioridade, categoria, quem deve agir e datas dos chamados da fila da plataforma; o aviso `platform.support_ticket` vai para a plataforma quando o chamado passa para ela.
- A tela `queue` (`/platform/apps/skeleton_support/screens/queue/`) lista o índice; o chamado (`?organization=…&ticket=…`) é lido e respondido dentro de `in_organization`, uma organização por requisição, pelos mesmos serviços. A plataforma só responde e resolve.

### Extensão

- `SupportService` (API de serviços): filas, abrir, listar, ler, conversa e cada ação do ciclo.
- `register_queue(QueueSpec(...))` em `AppConfig.ready()`; uma declaração inválida não derruba o processo e fica no check `skeleton_support.E001`.
- Eventos `skeleton_support.ticket_opened` e `skeleton_support.ticket_changed` (código, fila, situação e quem deve agir; com webhook).
- Encaixe `skeleton_support.ticket_panels` (`panel`, sujeito `ticket_id`) abaixo da conversa.
- Contribuições "Abrir chamado" e "Meus chamados" no encaixe `skeleton_helpcenter.help_actions` da app de Suporte, pelo nome: inertes sem a central, ocultas sem esta app.

## Acceptance

- Código `CH-AAAA-NNNNNN` sem lacunas por organização e ano; a mesma `idempotency_key` de quem abriu devolve o mesmo chamado.
- Só a administração da organização e o grupo Solicitantes à plataforma abrem chamado para a plataforma; membro comum recebe `cannot_open` ("Você não pode abrir chamados para a plataforma. Peça à administração da organização.").
- Quem está no grupo lê só os chamados que abriu (o de outro membro responde como inexistente); ao sair do grupo, deixa de abrir e de ler na hora; o grupo de uma organização não concede nada em outra.
- Ciclo completo pelo fluxo: abrir, responder dos dois lados, resolver, confirmar, reabrir, cancelar e fechar sozinho depois do prazo.
- Isolamento entre organizações na lista, no detalhe, na conversa e no índice; chamado de outra organização responde `NotFound`.
- A plataforma lê e responde só pela tela da plataforma; os links na central só aparecem com esta app efetiva.
- Uma fila registrada por outra app funciona com os perfis de acesso e para com a app dona desativada.
- `tests/contrib/support/` passa com a role runtime do PostgreSQL.
