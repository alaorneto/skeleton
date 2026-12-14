# Chamados de suporte sobre o motor de fluxos e o canal da plataforma

## Context

O pedido ([#1285](https://github.com/alaorneto/skeleton/issues/1285)) é um app de chamados da plataforma: as administrações das organizações abrem chamados para a equipe da plataforma, com código, tratamento, acompanhamento e ciclo de vida pelo motor de fluxos do núcleo, e outras apps podem montar o próprio atendimento sobre ele. O chamado é dado da organização; a plataforma não lê dados de tenant fora do canal decidido em [#1283](https://github.com/alaorneto/skeleton/issues/1283).

## Decision

- **O chamado fica na organização.** `Ticket` é `SecuredRecord` da organização que abriu, com RLS, auditoria e exclusão lógica como qualquer registro. A plataforma o lê e responde só por `in_organization` (uma organização por requisição), e a fila dela vem do índice do núcleo, que não guarda texto nem mensagens.
- **Um escritor para o chamado, a conversa e o fluxo.** Todas as ações humanas, dos dois lados, são sinais de passos `wait` enviados pelos serviços desta app, na mesma transação em que gravam a mensagem e o espelho (`status`, `awaiting`). Tarefas na caixa do núcleo foram descartadas: a plataforma não é membro da organização, e duas portas de escrita (a tarefa e a página do chamado) deixariam o espelho e o fluxo divergirem.
- **Responder exige ler, como um comentário.** Os atendentes de uma fila respondem chamados que outras pessoas abriram; a escrita da mensagem não depende de `update` no chamado, mas do lado que o serviço reconhece: quem abriu (na fila da plataforma, a administração), um membro do grupo de atendentes que recebeu o compartilhamento, ou a plataforma dentro de `in_organization`.
- **Acesso das filas de organização pelos perfis da app.** `runtime.access_profiles` declara Solicitantes (`read`, `create`) e Atendentes (`read`, `update`); o chamado nasce com `visibility="group"` e o grupo gerido dos Atendentes. A organização decide quem atende pondo pessoas no grupo, sem regra própria de acesso.
- **Escrita genérica recusada.** A tabela é exposta para leitura (lista, REST, CSV), mas `RecordOperations()` vazio recusa criação, edição, exclusão e restauração fora dos serviços, que mantêm o código, o fluxo e o índice juntos.
- **Numeração por fila.** Cada fila tem a própria sequência (`SequenceService`); `FlowSpec.number_sequence` fica vazio para não gastar dois números.
- É `bundled_app`: tem telas na organização e na plataforma. A extensão fica na API de serviços, em `register_queue`, nos eventos e no encaixe `skeleton_support.ticket_panels`.

## Consequences

- O histórico do fluxo e a auditoria registram a plataforma como ator nas respostas dela, dentro da organização.
- Uma organização que desliga a app deixa de ter chamados abertos na fila da plataforma; os chamados continuam nas tabelas dela.
- Filas de organização dependem do grupo de atendentes, criado na primeira ativação da app na organização.
- O fechamento automático roda como job de sistema da organização, sem ator.

## Quem abre chamados para a plataforma (#1329)

**Context.** Só a administração da organização abria chamados para a plataforma. Organizações em que outras pessoas também precisam pedir suporte não tinham como liberar isso ([#1329](https://github.com/alaorneto/skeleton/issues/1329)).

**Decision.**

- Um perfil de acesso próprio, **Solicitantes à plataforma** (`skeleton_support.platform_requesters`), em vez de um grupo qualquer da organização: o grupo nasce com a app (reconciliação dos perfis, também depois de cada `migrate`), e o administrador só escolhe quem entra.
- O perfil concede só `read` na tabela de chamados. Sem `create`, quem está nele não abre chamados nas filas de organização das outras apps; a abertura na fila da plataforma é decidida pelo serviço (administração ou grupo do perfil).
- Quem está no grupo lê e age só nos chamados que abriu (o chamado da plataforma é privado de quem o abriu), e a administração lê todos.
- A pertença é lida a cada chamada (`AccessService.profile_group` e `my_groups`), sem cache: sair do grupo tira na hora a abertura e a leitura dos chamados da plataforma, mesmo dos que a pessoa abriu e mesmo que outro perfil lhe dê `read` na tabela.

**Consequences.**

- Os chamados de quem sai do grupo continuam abertos e com a administração da organização.
- Os avisos `skeleton_support.ticket_updated` do lado da organização vão para quem abriu o chamado, como antes.
