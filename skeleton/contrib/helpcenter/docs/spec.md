# Suporte (central de Ajuda)

A app de Suporte (`skeleton_helpcenter`, `org.skeleton.helpcenter`, [#1284](https://github.com/alaorneto/skeleton/issues/1284)) é uma app first-party do núcleo (`kind: "bundled_app"`), ligada por `SKELETON_BUNDLED_APPS=helpcenter`. Ela dá o ícone **Ajuda** do cabeçalho, a base de conhecimento e a busca; abrir chamados é da app Chamados (`skeleton_support`). É [ativa por padrão](../../../../docs/extending.md#apps-first-party-ativas-por-padrão) (`runtime.activation: "default_on"`, [#1327](https://github.com/alaorneto/skeleton/issues/1327)): instalada, nasce oferecida a todas as organizações e ligada em cada uma que nunca a desligou, e o administrador da organização pode desligá-la pela tela de apps. Ela desenha a central que o núcleo monta em `/o/<org>/help/` e `/platform/help/` ([artigos de ajuda e central de Ajuda](../../../../docs/extending.md#artigos-de-ajuda-e-central-de-ajuda)). Não tem tabelas: os artigos vêm de `runtime.help` de cada app instalada, lidos pelo núcleo uma vez por processo.

## Contract

### Onde aparece

- O núcleo mostra o botão **Ajuda** no cabeçalho só onde a central está efetiva; sem ela, as duas rotas respondem 404.
- Numa organização: login, contexto da organização, app efetiva e MFA administrativo, pela guarda do núcleo. Na plataforma: `platform_page` para quem tem algum papel de plataforma.

### O que cada pessoa vê

- Numa organização, só artigos das apps efetivas ali. Artigos `member` para todos; `organization_admin` para quem tem `apps.manage` ou `members.manage`. Artigos `platform` nunca aparecem numa organização.
- Na plataforma, os artigos de todas as apps instaladas, de todas as audiências.
- Artigo fora do que a pessoa vê responde 404, igual a um artigo inexistente.

### Páginas

- **Início:** busca, "Sobre a página em que você estava" (artigos que declaram a rota de `?from=`; o parâmetro só vale quando algum artigo declara aquela rota, nunca é um endereço), artigos por categoria e os grupos das fontes de outras apps.
- **Categoria:** os artigos dela na ordem declarada.
- **Artigo:** Markdown do dialeto do núcleo renderizado no servidor com âncoras nos títulos, quadro "Nesta página" com os títulos de nível 2 e 3, anterior e próximo da mesma categoria e até cinco artigos relacionados (palavras-chave e rotas em comum, depois a mesma app).
- **Busca:** `POST` com CSRF; o termo nunca vai para a URL nem para um log. `GET` responde 405.

### Busca

Índice invertido em memória, montado uma vez por catálogo (`search.py`). Texto sem acentos e em minúsculas; todos os termos precisam casar (palavra igual ou que começa com o termo); pesos título > palavras-chave > resumo > títulos internos > texto, com bônus para palavra exata. Até 8 termos e 200 caracteres. A busca global da organização recebe os artigos pelo provedor `skeleton_helpcenter.articles`.

### Extensão

- `HelpService` (API de serviços) para outras apps lerem categorias, artigos, um artigo renderizado, a busca e a ajuda de uma rota.
- `register_article_source(ArticleSource(...))`: artigos que outra app mantém nas próprias tabelas. A fonte roda no contexto da organização, com a pessoa como ator, num savepoint; a falha dela só tira o grupo dela; endereço que não é caminho do mesmo site é descartado.
- Encaixes `skeleton_helpcenter.help_actions` (`action`, ações no cabeçalho da central, como abrir um chamado) e `skeleton_helpcenter.article_panels` (`panel`, abaixo de cada artigo), com o sujeito `organization_id`.

## Acceptance

- Sem a app ligada, não há botão nem rotas de Ajuda; com ela ligada e desativada numa organização, a rota da organização responde 404.
- Artigos de app não efetiva e de audiência que a pessoa não tem não aparecem em nenhuma página, na busca nem na API.
- O artigo tem sumário com âncoras que existem no HTML, anterior/próximo e relacionados.
- Busca por `POST` acha por palavra sem acento e por prefixo; `GET` na busca responde 405.
- A fonte de outra app aparece só com a app dela efetiva; a que falha não derruba a página; endereço externo é descartado.
- `HelpService` cumpre o contrato da API de serviços (ator, contexto, app desativada).
- `tests/contrib/helpcenter/` passa com a role runtime do PostgreSQL.
