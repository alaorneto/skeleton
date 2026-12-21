# API de serviços: Chamados

## Visão geral
`SupportService` dá a outras apps os chamados que a pessoa pode ler na organização do contexto e as ações do ciclo de vida, cada uma decidida pelo lado da pessoa (quem abriu, atendente da fila ou a plataforma). Com ele, uma app abre chamados para as próprias pessoas, mostra chamados ao lado das próprias telas ou monta um atendimento próprio registrando uma fila.

## Dependência
`app_id`: `org.skeleton.support`. Faixa recomendada: `{"org.skeleton.support": ">=0.39.0,<0.40.0"}` (a versão acompanha a do núcleo e a faixa é atualizada na release). Importe exclusivamente `skeleton.contrib.support.service_api`. É uma app (`bundled_app`): a organização precisa ativá-la.

Para só **contribuir** com um painel abaixo de um chamado, nenhuma dependência é necessária: a contribuição vai pelo nome do encaixe `skeleton_support.ticket_panels`. Para reagir a chamados, consuma os eventos `skeleton_support.ticket_opened` e `skeleton_support.ticket_changed`.

## Filas

`register_queue(QueueSpec(key="<app>.<nome>", owner_app="<app>", label=..., prefix="AB", audience="organization", categories=(("id", label), ...), description=...))` em `AppConfig.ready()`. O prefixo tem de 2 a 6 letras maiúsculas e numera os chamados `AB-<ano>-<número:06d>`. Só a fila da própria app de chamados vai para a plataforma. Uma declaração inválida devolve `None` e aparece no check `skeleton_support.E001`, sem derrubar o processo. A fila funciona só enquanto a app dona está efetiva na organização.

## Serviços

### `SupportService`

Todos os métodos exigem organização no contexto e o ator do contexto, e respondem `Unavailable` com a app desativada.

#### `queues(*, actor) -> tuple[QueueInfo, ...]`
Filas em que o ator pode abrir chamado agora. A fila da plataforma aparece para a administração da organização e, desde 0.28.0 ([#1329](https://github.com/alaorneto/skeleton/issues/1329)), para o grupo do perfil Solicitantes à plataforma.

#### `open_ticket(*, actor, queue, subject, body, category="", priority="normal", idempotency_key=None) -> TicketInfo`
Abre o chamado, gera o código e inicia o fluxo. Erros: `Forbidden(cannot_open)`; `InvalidInput` (fila, assunto até 200, texto até 20.000 no dialeto Markdown, categoria fora da fila, prioridade, chave); `Conflict(no_agents)` numa fila de organização sem o grupo de atendentes. A mesma `idempotency_key` de quem abriu devolve o primeiro chamado.

#### `tickets(*, actor, queue=None, status=None, mine=False, page_size=25, cursor=None) -> Page[TicketSummary]`
Chamados que o ator lê: primeiro os que esperam uma resposta dele, depois a atividade mais recente. `status` aceita uma situação ou uma tupla delas (desde 0.41.0). Um chamado da plataforma é lido pela administração e por quem o abriu, enquanto está no grupo Solicitantes à plataforma.

#### `ticket(*, actor, ticket_id) -> TicketInfo`
Um chamado, com `side` (`agent`, `requester` ou `None`) e `actions` (o que o ator pode fazer agora). Erros: `NotFound` para inexistente, de outra organização ou ilegível.

#### `messages(*, actor, ticket_id) -> tuple[MessageInfo, ...]`
A conversa, mais antiga primeiro (sem o texto de abertura, que está em `TicketInfo.body`).

#### `reply(*, actor, ticket_id, body, expected_revision) -> TicketInfo`
Mensagem na conversa; passa a vez quando era a vez do lado do ator.

#### `resolve(*, actor, ticket_id, body, expected_revision) -> TicketInfo`
Solução do atendimento. Erros: `Forbidden(agents_only)`, `Conflict(not_with_agent)`.

#### `confirm(*, actor, ticket_id, expected_revision) -> TicketInfo`
Quem abriu aceita a solução e o chamado fecha. Erros: `Forbidden(requester_only)`, `Conflict(not_resolved)`.

#### `reopen(*, actor, ticket_id, body, expected_revision) -> TicketInfo`
Quem abriu recusa a solução, com o motivo. Erros como `confirm`.

#### `cancel(*, actor, ticket_id, expected_revision, reason="") -> TicketInfo`
Quem abriu desiste; o fluxo é cancelado.

Toda ação responde `Forbidden(read_only)` a quem só lê, `Conflict(stale_revision)` a revisão antiga, `Conflict(ticket_closed)` a chamado encerrado e `Conflict(flow_out_of_sync)` quando o fluxo não está na etapa esperada.

## DTOs

- `QueueInfo(key, label, audience, description, categories)` e `CategoryInfo(id, label)`.
- `TicketSummary(sysid, code, queue, subject, category, priority, status, status_label, awaiting, revision, opened_at, last_activity_at, closed_at, opened_by)`.
- `TicketInfo(sysid, code, queue, queue_label, subject, body, category, category_label, priority, status, status_label, awaiting, revision, opened_by, opened_at, last_activity_at, resolved_at, closed_at, flow_instance, side, actions)`.
- `MessageInfo(sysid, side, kind, body, author_id, created_at)`.

## Histórico de versões
- **0.25.0 (primeira versão):** `SupportService`, `register_queue`, os eventos `skeleton_support.ticket_opened` e `skeleton_support.ticket_changed` e o encaixe `skeleton_support.ticket_panels` ([#1285](https://github.com/alaorneto/skeleton/issues/1285)).
