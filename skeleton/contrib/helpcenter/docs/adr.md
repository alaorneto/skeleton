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
