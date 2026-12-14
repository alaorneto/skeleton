# Central de Ajuda como app first-party sobre uma costura do núcleo

## Context

O pedido ([#1284](https://github.com/alaorneto/skeleton/issues/1284)) é um centro de suporte aberto pelo cabeçalho, onde as apps publicam a própria documentação, com busca, categorias e navegação por tópicos, e que outras apps possam estender. Rotas fixas como `/o/<org>/help/` e o botão do cabeçalho só o núcleo desenha; uma app só monta rotas em `/o/<org>/apps/<label>/`.

## Decision

- O núcleo tem a costura ([#1278](https://github.com/alaorneto/skeleton/issues/1278)): `runtime.help`, o catálogo lido uma vez por processo, `register_help_center`, as rotas fixas e o botão. Esta app é a central registrada.
- Os artigos são Markdown no pacote de cada app, no dialeto fechado do núcleo. São dados versionados com a app, revisados como código e sem tabela nem edição pela interface. Por isso a app não tem modelos nem migrations.
- A busca é um índice em memória por processo: o catálogo só muda numa nova versão, e um índice em banco duplicaria o que o pacote já traz.
- É `bundled_app` e não biblioteca: uma biblioteca não pode ter telas. A extensão para outras apps fica na API de serviços, em `register_article_source` e em dois encaixes.

## Consequences

- Artigos escritos pela organização não cabem no catálogo do pacote: entram por uma app que os guarde e se registre como fonte (`register_article_source`), com a autorização dela.
- Mudar um artigo exige uma nova versão da app que o publica.
- Uma segunda central na mesma instalação é recusada pelo check `skeleton.E072`.

## Uma Ajuda por pessoa (#1328)

**Context.** A Ajuda de cada organização e a da plataforma mostravam conteúdos diferentes à mesma pessoa, e a conta e a lista de organizações não tinham Ajuda. O pedido ([#1328](https://github.com/alaorneto/skeleton/issues/1328)) é o mesmo catálogo em toda tela: os artigos das apps das organizações da pessoa e, só para quem tem papel da plataforma, os da plataforma. Uma requisição só lê uma organização, e `system_context` não cabe numa página.

**Decision.**

- O núcleo monta `/help/` (o `account_urls` da central) fora de qualquer organização, e `/platform/help/` passa a redirecionar para lá.
- As outras organizações da pessoa chegam pela cópia `HelpScope` do núcleo: tabela operacional, uma linha por membro e organização com os rótulos das apps efetivas e se a pessoa administra ali, legível só pela própria pessoa (autodescoberta por `user_id`). O job `system.help_scope` a refaz a cada hora e logo depois de entrada ou saída de membro e de ativação ou desativação de app. A organização da requisição é sempre lida na hora.
- A leitura do escopo é memorizada por requisição: uma consulta indexada por página, sem cache por processo. A issue previa um cache chaveado por `auth_version`, que não muda quando uma app é ligada ou desligada.
- `HelpService` continua lendo a organização do contexto: é ajuda dentro das telas de uma app, e o contrato da API de serviços não muda.

**Consequences.**

- Uma mudança de papel numa organização que não é a da requisição aparece em até uma hora, porque papéis não publicam eventos.
- As fontes de artigos (`register_article_source`) e as ações dos encaixes rodam no contexto da organização, então só aparecem em `/o/<org>/help/`.
- A página nunca nomeia a organização de onde veio um artigo.
