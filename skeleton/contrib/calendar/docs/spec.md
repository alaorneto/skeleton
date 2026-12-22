# Calendário

O calendário (`skeleton_calendar`) é a primeira app first-party do núcleo ([extensão](../../../../docs/extending.md#apps-first-party-do-núcleo-skeletoncontrib)). Trata-se de uma **biblioteca** (`kind: "bundled_library"`): ela é instalada junto com a app que depende dela ou via `SKELETON_BUNDLED_APPS=calendar`, não possui disponibilidade nem ativação próprias e fica efetiva em uma organização enquanto houver uma app ativa ali que a utilize.

Como toda biblioteca, a biblioteca de calendário **não entrega telas ao usuário** ([#1111](https://github.com/alaorneto/skeleton/issues/1111)): não aparece no menu e não tem páginas de membro. Ela provê as tabelas, o `CalendarService` e os feeds `.ics`; a app construída sobre ela desenha calendários, eventos, compartilhamento, download e assinatura nas próprias telas. Sua única tela é a de configuração (`settings/`, em Configuração › Aplicativos, para quem tem `apps.manage`), que mostra as apps que a usam e concede o acesso básico dos membros.

## Contract
`Calendar` (`SecuredRecord`) pertence a uma organização e contém `name` (até 150 caracteres), `kind` (`personal` ou `shared`, imutável), `is_default`, `color` (`#RRGGBB`), `timezone` (IANA), `description` (até 2.000 caracteres) e, nos calendários gerenciados, a origem (`source_app` e `source_path`).

- Cada membro possui **um** calendário pessoal padrão por organização, criado na primeira visita (`ensure_personal_calendar`); acessos simultâneos criam apenas um, garantido por restrição única parcial.
- O calendário pessoal é sempre `private`: tentar alterar a visibilidade responde 400, e o dono não pode ser alterado. Delegações para outras pessoas usam concessões de registro (`RecordGrant`), nunca visibilidade.
- O calendário pessoal padrão não pode ser excluído.
- Calendários criados pelo gateway da tabela (`/api/v1/o/<org>/tables/skeleton_calendar.calendar/records/`) nascem compartilhados; todas as escritas passam pelos serviços da app (`RecordOperations`).
- Um calendário compartilhado pode ser **gerenciado** por outra app: `source_app` guarda o label dela e `source_path`, o caminho da página correspondente na origem (`apps/<source_app>/...`, relativo à organização). Somente calendários compartilhados podem ser gerenciados (restrição no banco), e a app de origem é imutável após a gravação. O `CalendarService` não renomeia, não altera o compartilhamento e não exclui um calendário gerenciado (`Conflict("managed_calendar")`), e o gateway da tabela recusa alteração e exclusão (400): toda mudança ocorre exclusivamente pelo serviço da app de origem, que mantém o espelho de acesso.
- Sem `TablePermission` de leitura em `skeleton_calendar.calendar`, a biblioteca de calendário não existe para o membro (404). A ação `member-access` da tela de configuração concede ao papel `member` as permissões básicas (`read`, `create`, `update`, `delete`) pelos serviços de acesso.

### Eventos (#69)
`Event` (`OrganizationRecord`, fora do gateway genérico) pertence a um calendário e guarda `uid` (único entre eventos vivos da organização), `title`, `description`, `location`, `all_day`, `starts_at`/`ends_at` (em UTC) ou `start_date`/`end_date` (para dia inteiro, com fim exclusivo), `tzid`, `is_private`, `status` (`confirmed`, `tentative`, `cancelled`), `organizer` e `sequence` (incrementada a cada alteração).

- Ler um evento exige leitura do calendário; criar, alterar, cancelar ou excluir exige `update` no calendário. No calendário pessoal de outra pessoa, somente uma delegação de `update` (concessão de registro) autoriza escrita: o bypass de administrador permite leitura, nunca escrita.
- Excluir um evento (com `expected_revision`) notifica o cancelamento aos participantes e exclui logicamente, linha a linha e com auditoria, os lembretes, participantes e substituições da série, preservando seus IDs. Lembretes de eventos excluídos não disparam.
- Um evento privado aparece apenas como "Ocupado" (sem título, descrição nem local) para quem não é o organizador nem o dono do calendário. No calendário pessoal de outra pessoa, o administrador sem delegação também enxerga todos os eventos apenas como "Ocupado".
- Título, descrição e local são redigidos na auditoria para que o histórico não exponha o que a tela oculta.
- Fim igual ou anterior ao início responde 400, tanto no modelo quanto por restrição no banco. Toda alteração utiliza CAS pela revisão.

### Eventos gerenciados (#537)
Outra app pode projetar compromissos próprios no calendário como eventos gerenciados, identificados por `source_app` (label da app), `source_key` (chave opaca, normalmente o `sysid` do registro de origem) e `source_path` (caminho relativo dentro da organização em `apps/<source_app>/...`).

As três colunas são imutáveis; `source_app` e `source_key` devem ser ambos vazios ou ambos preenchidos, e existe no máximo um evento vivo por `(organização, source_app, source_key)` (garantido por restrição no banco). Eventos gerenciados não possuem recorrência, descrição nem lembretes, nascem privados por padrão e só mudam por `put_managed_event` e `remove_managed_event` no serviço; os métodos gerais respondem `Conflict("managed_event")`.

### Recorrência (#70)
O evento mestre armazena a regra (`rrule`), `rdates` e `exdates`; cada substituição aponta para o mestre (`series`) e identifica a ocorrência substituída por `recurrence_id` (o início original, equivalente ao `RECURRENCE-ID` do iCalendar, mantendo o mesmo `uid`).

- **Subconjunto aceito:** `FREQ` em `DAILY`, `WEEKLY`, `MONTHLY` ou `YEARLY`, com `INTERVAL`, `BYDAY`, `BYMONTHDAY`, `BYMONTH`, `BYSETPOS` e `WKST`, sempre limitado por `COUNT` (até 1.000) ou `UNTIL`. Qualquer outra cláusula (`FREQ=SECONDLY`, `BYHOUR` etc.) responde 400.
- **Horário local:** a regra expande no relógio local do `tzid` (`python-dateutil` + `zoneinfo`), mantendo um evento semanal às 09:00 sempre às 09:00 locais na mudança de horário de verão enquanto o instante UTC se ajusta.
- **Expansão:** `expand()` cobre janelas de até 400 dias e devolve até 1.000 ocorrências, sinalizando `truncated` se atingir o limite.
- **Limites de custo:** `UNTIL` e datas de eventos devem ficar entre 1900 e 2200 (datas inexistentes ou fora da faixa respondem 400); nenhuma série expande além de 100 anos após o início; regras cujos filtros nunca coincidem (`BYMONTH=2;BYMONTHDAY=30`) são recusadas na gravação com erro em `rrule`. `rdates` e `exdates` são validados e gravados em ISO 8601 UTC (`+00:00`); se houver algum item inválido já persistido, ele é ignorado na leitura e registrado no log sem o valor.
- **Edição e cancelamento de ocorrências:**
  - "Só esta" cria ou atualiza a substituição correspondente.
  - "Esta e as seguintes" divide a série: a primeira metade termina antes da ocorrência, um novo mestre com novo `uid` começa a partir dela, e as substituições posteriores migram para o novo mestre mantendo seus IDs; `exdates` são repartidos pelo instante real, mesmo quando gravados com outro deslocamento de fuso.
  - "Todas" altera diretamente o mestre.
  - Cancelar uma ocorrência acrescenta um `EXDATE` ao mestre.
  - Editar qualquer ocorrência também grava o mestre: `recurrence_end` passa a cobrir substituições movidas para além da última ocorrência original, e a revisão esperada da série é consumida (uma segunda edição com a mesma revisão recebe `Conflict("stale_revision")`). Na divisão, cada mestre é gravado depois de reposicionar as substituições para que ambos fiquem com `recurrence_end` exato. Alterações sem nenhum campo modificado são recusadas sem alterar revisão ou `sequence` e sem notificar.
- `recurrence_end` registra o término da série para otimizar consultas por janela.
- `is_cancelled` em uma substituição marca a ocorrência como cancelada (some da expansão e exporta com `STATUS:CANCELLED`); atualmente o serviço cancela apenas via `EXDATE` e não grava esse campo.

### Participantes (#72)
Operações sobre participantes, lembretes, exclusão e ocorrências passam pelo `CalendarService`, com CAS, resposta `NotFound` idêntica para inexistente e ilegível e as regras descritas a seguir; as apps construídas sobre a biblioteca de calendário consomem esse mesmo serviço.

`EventAttendee` vincula um evento a um vínculo da mesma organização, com `response` (`needs_action`, `accepted`, `declined`, `tentative`) e `optional`.

- Somente pessoas ativas da organização podem ser convidadas; membros de outra organização e contas de serviço respondem 400.
- O convite concede leitura do evento (inclusive em calendário pessoal) e das substituições da série, mas nunca concede escrita.
- Cada pessoa responde apenas ao próprio convite; o de terceiros ou a ausência de convite retorna 404.
- Remover o participante revoga a leitura na requisição seguinte; um vínculo inativo perde leitura e deixa de ser notificado.
- Convidar, alterar e cancelar notificam os participantes (`calendar.invited`, `calendar.updated`, `calendar.cancelled`) pela API de notificações, na mesma transação da mudança. O payload leva o título (ou "Ocupado", se privado), o UUID do evento e o início (`starts_at` para evento com hora ou `start_date` para dia inteiro, ficando o outro vazio), ambos disponíveis como marcadores no texto padrão. Num evento gerenciado (ou de um calendário gerenciado), abrir a notificação ou clicar em `{link}` leva à página de origem (`/o/<org>/<source_path>`) enquanto a pessoa mantiver leitura e a app de origem estiver efetiva; nos demais eventos a notificação não tem link, pois a biblioteca de calendário não tem páginas. Cada lote de convites notifica apenas as pessoas daquele lote: a chave de deduplicação de `calendar.invited` incorpora um resumo dos UUIDs convidados, impedindo notificações duplicadas em reenvios.

### Lembretes (#73)
`EventReminder` agenda um aviso com `minutes_before` (0 a 40.320 minutos, ou 28 dias) antes de cada ocorrência, com `channel_hint` apenas indicativo — o canal efetivo segue as preferências de notificação da pessoa.

- O job periódico `calendar.reminders` roda a cada 5 minutos por organização (em contexto de sistema dela), expande as ocorrências próximas e envia `calendar.reminder` ao organizador e aos participantes ativos cujos avisos venceram, com tolerância de até 30 minutos para atrasos do agendador.
- A chave de deduplicação `reminder:<evento>:<ocorrência>:<minutos>` garante um único disparo por ocorrência, mesmo em reexecuções do job.
- Eventos cancelados, ocorrências excluídas (`EXDATE`) e substituições canceladas não geram lembretes; participantes removidos não recebem.
- O job retorna a contagem de lembretes devidos processados (em reexecução, inclui os deduplicados).
- Para eventos de dia inteiro, a contagem parte da meia-noite no fuso do evento (`tzid`), não da meia-noite UTC.
- O organizador só recebe enquanto mantiver vínculo ativo, e ocorrências sem destinatário ativo são puladas. Com a biblioteca de calendário desativada na organização, o job não envia nada (e o worker o cancela). Se um lembrete falhar por entrada inválida, apenas os identificadores vão para o log sem desfazer os demais do ciclo. Séries já encerradas ficam fora da consulta, e substituições e participantes são carregados em lote.

### Leitura pelas apps (#71, #1111)
A biblioteca de calendário não tem grade, lista nem formulário de evento: a app que a usa lê janelas pelo `CalendarService` e desenha a própria visão. O serviço impede a leitura de eventos ilegíveis e devolve eventos privados como "Ocupado"; o download e os feeds aplicam o mesmo mascaramento (`policies.readable_events`).

- Uma janela com mais de 5.000 ocorrências responde `InvalidInput` ("Há eventos demais neste período").
- A leitura de uma janela executa número fixo de consultas: eventos não recorrentes que começam após a janela nem são carregados, e as informações de mascaramento (delegações e convites) são lidas uma única vez por chamada.
- Os horários que a app mostra seguem a regra pública de `IdentityService.display_timezone` ([#1079](https://github.com/alaorneto/skeleton/issues/1079)); cada evento mantém o próprio `tzid`.

### Eventos gerenciados no feed (#540)
- O download e os feeds exportam eventos gerenciados como qualquer outro evento, preservando o mascaramento e sem jamais expor `source_path` ou o label da app.
- O feed limita a saída a 2.000 componentes (`MAX_COMPONENTS`): caso uma pessoa tenha mais compromissos (gerenciados ou não), os 2.000 primeiros são entregues e o corte é registrado em log (`calendar.feed_truncated`), sem dados dos eventos.

### Calendários e compartilhamento (#670, #1111)
A app construída sobre a biblioteca de calendário cria, compartilha, renomeia e exclui calendários pelo serviço:

- `create_shared_calendar` cria um calendário compartilhado (privado, com concessões de registro via `AccessService`), com chave de idempotência; exige `access.manage` e `create` na tabela.
- `calendar_sharing` e `set_calendar_sharing` (com `expected_revision` do calendário) leem e gravam quem escreve e quem só lê, em grupos e pessoas. Exigem leitura do calendário e `access.manage`. Escritores recebem `read` e `update`, leitores recebem `read` e concessões removidas da lista são revogadas (preservando concessões de `delete` e de papéis criadas pela gestão de acesso); a alteração vale na requisição seguinte. Cada grupo ou pessoa fica em um único nível: quem aparece nas duas listas é recusado com erro no campo de leitura. Calendário pessoal é recusado.
- `rename_calendar` exige escrita e a revisão lida; `delete_calendar` exige `delete` e um calendário vazio (o pessoal padrão nunca é excluído).
- Em calendários gerenciados, os três respondem `Conflict("managed_calendar")`: toda mudança pertence à app de origem.

### ICS e feed (#76)
- **Download de calendário (`export_calendar`):** devolve à app o texto iCalendar (`icalendar`) de um calendário legível, para a app servir como `text/calendar` na própria tela, com um `VEVENT` por mestre (contendo `RRULE`, `RDATE` e `EXDATE`) e um por substituição (com `RECURRENCE-ID` e mesmo `UID`). `busy_only=True` exporta apenas blocos ocupados. Eventos com hora saem no fuso próprio (`DTSTART;TZID=...` acompanhado do `VTIMEZONE`), garantindo que clientes expandam a série no mesmo horário local antes e depois de trocas de horário; `UNTIL` sai em UTC (`Z`) para eventos com hora e como data para dia inteiro, `EXDATE` e `RECURRENCE-ID` preservam os instantes gravados, e eventos em `UTC` mantêm o sufixo `Z`.
- **Feed pessoal (`/me/apps/skeleton_calendar/feed/<token>.ics`):** utiliza token de API `kind=feed` com escopo `calendar.feed`, emitido por `issue_personal_feed` (a app mostra o endereço uma única vez) e revogável em `/profile/tokens/`. Token desconhecido, expirado, revogado ou acima do limite de taxa responde 404. Cada requisição relê todas as organizações com a autorização vigente (`for_each_organization`). Tokens de feed nunca autenticam `/api/v1/`.
- **Link de calendário individual:** quem lê o calendário obtém, por `issue_calendar_link`, um link para aquele calendário, que a app mostra uma única vez: `/me/apps/skeleton_calendar/calendar-feed/<token>.ics`. O token é de feed, com escopo `calendar.link`, vinculado à pessoa, ao calendário e à organização (`FeedTokenService.issue_for_record`); cada emissão cria um token independente, revogável em `/profile/tokens/` com o nome do calendário. A cada acesso, o feed abre apenas a organização do calendário, revalida a leitura e exporta somente os eventos dele com o mesmo mascaramento e janela do feed pessoal (`?busy=1` exporta apenas blocos ocupados). Perder a leitura bloqueia o link na requisição seguinte (404) sem revogá-lo, e recuperar a leitura o reativa. Token desconhecido, expirado, revogado, acima do limite de taxa, de outro calendário ou do feed pessoal respondem o mesmo 404; o token do link não abre o feed pessoal nem `/api/v1/`. A resposta sempre inclui `Cache-Control: no-store`.
- **Só endpoints de dados:** `runtime.user_urls` monta apenas os dois feeds; não há página pessoal agregada nem página de emissão de token.
- **Mascaramento:** tudo o que for bloco ocupado para a pessoa (evento privado ou calendário pessoal alheio sem delegação) sai apenas com horário, `SUMMARY:Ocupado` e `CLASS:PRIVATE`.
- **Janela e limite:** o feed inclui apenas eventos encerrados há no máximo 30 dias e eventos não recorrentes que iniciam em até 400 dias; tanto o feed quanto o download limitam a saída a 2.000 componentes (registrando cortes em log, sem dados dos eventos). A exportação executa número fixo de consultas.

## Acceptance
- Um único calendário pessoal padrão por membro, inclusive sob criação concorrente.
- Alterar a visibilidade de um calendário pessoal responde 400.
- Membro sem `TablePermission` recebe 404.
- A organização B não lê calendários da organização A.
- Quem possui apenas leitura no calendário lê os eventos, mas não consegue criá-los.
- Evento privado aparece apenas como "Ocupado" para demais leitores; administrador vê apenas blocos ocupados no calendário pessoal de outra pessoa.
- Fim igual ou anterior ao início responde 400; eventos de dia inteiro são persistidos como datas.
- Evento semanal às 09:00 mantém as 09:00 locais na mudança de horário (`Europe/Berlin` e histórico de `America/Sao_Paulo`).
- `EXDATE` remove uma ocorrência; substituição altera ou move uma ocorrência específica.
- `FREQ=SECONDLY` responde 400; expansão acima do limite é truncada e sinalizada.
- "Esta e as seguintes" divide a série preservando os IDs das substituições.
- Membro de outra organização ou conta de serviço como participante responde 400; participante não edita o evento; resposta ao convite de outra pessoa retorna 404; remover o participante revoga a leitura.
- Cada lembrete dispara uma única vez por ocorrência, mesmo com reexecução do job; participante removido não recebe; ocorrência cancelada não gera lembrete.
- Evento não legível nunca é devolvido pelo serviço, pelo download nem pelos feeds.
- No feed pessoal, revogar `TablePermission` em A remove os itens de A na próxima requisição; não aparecem itens de organizações com vínculo inativo.
- A biblioteca de calendário não aparece no menu e não tem páginas de membro; sua única tela é a de configuração, só para quem tem `apps.manage`.
- Token revogado ou expirado responde 404; o feed respeita a autorização atual; eventos privados saem apenas como ocupados; o arquivo gerado passa em parser RFC 5545 com `RRULE`, `EXDATE` e `RECURRENCE-ID`.
- O link de um calendário exporta apenas aquele calendário; revogar um link não afeta outro; perder a leitura bloqueia o link e recuperá-la o reativa; o token do link não acessa o feed pessoal, outro calendário nem `/api/v1/`.
- Quem tem `access.manage` cria e compartilha calendários pelo serviço; quem não tem recebe `Forbidden`; calendários gerenciados não podem ser renomeados, recompartilhados nem excluídos (`Conflict("managed_calendar")`).
