# API de serviços: Suporte (central de Ajuda)

## Visão geral
`HelpService` dá a outras apps os artigos de ajuda que a pessoa pode ler na organização do contexto: só apps efetivas ali e só as audiências da pessoa. Com ele, uma app mostra ajuda ao lado das próprias telas ou monta a própria documentação sobre o catálogo. Artigos guardados nas tabelas de outra app entram na central por `register_article_source`.

## Dependência
`app_id`: `org.skeleton.helpcenter`. Faixa recomendada: `{"org.skeleton.helpcenter": ">=0.45.0,<0.46.0"}` (a versão acompanha a do núcleo e a faixa é atualizada na release). Importe exclusivamente `skeleton.contrib.helpcenter.service_api`. A central é uma app (`bundled_app`): a organização precisa ativá-la.

Para só **publicar** artigos, nenhuma dependência é necessária: declare `runtime.help` no manifesto ([artigos de ajuda](../../../../docs/extending.md#artigos-de-ajuda-e-central-de-ajuda)). Para só **contribuir** com um botão ou painel nos encaixes da central, também não: a contribuição vai pelo nome do encaixe.

## Serviços

### `HelpService`

Todos os métodos são de leitura, exigem organização no contexto e o ator do contexto, e respondem `Unavailable` com a app desativada.

#### `categories(*, actor) -> tuple[HelpCategoryData, ...]`
Categorias com ao menos um artigo visível, na ordem de exibição, com a contagem.

#### `articles(*, actor, category=None, app_label=None) -> tuple[HelpArticleSummary, ...]`
Artigos visíveis, de uma categoria ou de uma app, na ordem de exibição.

#### `article(*, actor, key) -> HelpArticleData`
Um artigo (`<app_label>/<slug>`) com o HTML já escapado do dialeto, o sumário (`toc`), o anterior, o próximo e os relacionados. Erros: `NotFound` para artigo inexistente, de app não efetiva ou de audiência que o ator não tem.

#### `search(*, actor, query, limit=20) -> tuple[HelpArticleSummary, ...]`
Busca sem acentos e por prefixo, melhor resultado primeiro. Erros: `InvalidInput` para `limit` fora de 1 a 50. O termo não é registrado.

#### `contextual(*, actor, route_key) -> tuple[HelpArticleSummary, ...]`
Artigos que declaram a rota (`url_name`, por exemplo `minha_app:list`).

### Fontes de artigos

`register_article_source(ArticleSource(name="<app>.<slug>", owner_app="<app>", label=..., search=..., featured=None, order=100))` em `AppConfig.ready()`. `search(*, actor, term, limit)` e `featured(*, actor, limit)` devolvem `tuple[SourceArticle, ...]` (`title`, `url`, `summary`) e autorizam pela API de serviços da própria app. Rodam no contexto da organização, num savepoint; a falha só tira o grupo; `url` precisa ser caminho do mesmo site.

### Encaixes

- `skeleton_helpcenter.help_actions` (`action`, sujeito `organization_id`): botões no fim da página inicial e ao lado dos resultados da busca.
- `skeleton_helpcenter.article_panels` (`panel`, sujeito `organization_id`): quadros abaixo de cada artigo.

## DTOs

- `HelpCategoryData(id, label, articles)`.
- `HelpArticleSummary(key, app_label, app_name, title, category, summary, url)`.
- `HelpHeading(level, text, anchor)`.
- `HelpArticleData(key, app_label, app_name, title, category, summary, url, html, toc, previous, next, related)`; `previous`, `next` e `related` são chaves.
- `SourceArticle(title, url, summary)` e `ArticleSource(name, owner_app, label, search, featured, order)`.

## Histórico de versões
- **0.25.0 (primeira versão):** `HelpService` (`categories`, `articles`, `article`, `search`, `contextual`), `register_article_source` e os encaixes `skeleton_helpcenter.help_actions` e `skeleton_helpcenter.article_panels` ([#1284](https://github.com/alaorneto/skeleton/issues/1284)).
