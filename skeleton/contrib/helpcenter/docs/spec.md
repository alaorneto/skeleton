# Suporte (central de Ajuda)

A app de Suporte (`skeleton_helpcenter`, `org.skeleton.helpcenter`, [#1284](https://github.com/alaorneto/skeleton/issues/1284)) é uma app first-party do núcleo (`kind: "bundled_app"`), ligada por `SKELETON_BUNDLED_APPS=helpcenter`. Ela dá o ícone **Ajuda** do cabeçalho, a base de conhecimento e a busca; abrir chamados é da app Chamados (`skeleton_support`). É [ativa por padrão](../../../../docs/extending.md#apps-first-party-ativas-por-padrão) (`runtime.activation: "default_on"`, [#1327](https://github.com/alaorneto/skeleton/issues/1327)): instalada, nasce oferecida a todas as organizações e ligada em cada uma que nunca a desligou, e o administrador da organização pode desligá-la pela tela de apps. Ela desenha a central que o núcleo monta em `/o/<org>/help/` e `/help/` (`/platform/help/` redireciona para `/help/`, [#1328](https://github.com/alaorneto/skeleton/issues/1328)) ([artigos de ajuda e central de Ajuda](../../../../docs/extending.md#artigos-de-ajuda-e-central-de-ajuda)). Não tem tabelas: os artigos vêm de `runtime.help` de cada app instalada, lidos pelo núcleo uma vez por processo.

## Contract

### Onde aparece

- O núcleo mostra o botão **Ajuda** no cabeçalho de toda tela: numa organização, só onde a central está efetiva (senão a rota responde 404); fora dela (a conta, a lista de organizações e a plataforma), quando a pessoa tem algum artigo para ler, levando a `/help/`.
- Numa organização: login, contexto da organização, app efetiva e MFA administrativo, pela guarda do núcleo. Em `/help/`: login, no contexto global.

### O que cada pessoa vê

Uma Ajuda por pessoa ([#1328](https://github.com/alaorneto/skeleton/issues/1328)): as páginas, a busca e a busca global mostram os mesmos artigos para a mesma pessoa em toda tela (`person_help_catalog` do núcleo).

- `member`: das apps efetivas em alguma organização de que a pessoa é membro ativo, onde a central também está efetiva.
- `organization_admin`: das apps efetivas em alguma organização onde ela tem `apps.manage` ou `members.manage`.
- `platform`: de todas as apps instaladas, só para quem tem um papel da plataforma.
- Quem não está em nenhuma organização lê os artigos `member` da própria central: aceitar um convite, pedir para entrar e trocar a senha (#1491).
- A organização da requisição é lida na hora; as outras, pela cópia `HelpScope` do núcleo, refeita a cada hora e logo depois de entrada ou saída de membro e de ativação ou desativação de app.
- A página nunca diz de que organização veio um artigo. Fontes de outras apps e ações dos encaixes aparecem só dentro de uma organização.
- Artigo fora do que a pessoa vê responde 404, igual a um artigo inexistente.
- `HelpService` continua lendo só a organização do contexto (apps efetivas ali e a audiência da pessoa ali).

### Páginas

- **Início:** busca, "Sobre a página em que você estava" (artigos que declaram a rota de `?from=`; o parâmetro só vale quando algum artigo declara aquela rota, nunca é um endereço), "Para começar" (até três artigos de audiência `member`; para quem não está em nenhuma organização, primeiro os de entrar em uma), artigos por categoria, os grupos das fontes de outras apps e, uma vez só no fim, "Não achou o que procurava?": as ações do encaixe `help_actions` ou, sem nenhuma, com quem falar (#1491).
- **Com quem falar:** o nome de quem administra aparece só quando a organização liga "Mostrar quem administra a organização" na configuração da app (`show_administrators`, desligada por padrão), lido por `OrganizationService.administrators`; o email, só para quem tem `members.view`. Desligada, a página só diz para falar com quem administra.
- **Categoria:** os artigos dela na ordem declarada; a descrição são os títulos dos primeiros.
- **Artigo:** Markdown do dialeto do núcleo renderizado no servidor com âncoras nos títulos, quadro "Nesta página" com os títulos de nível 2 e 3, anterior e próximo da mesma categoria e até cinco artigos relacionados (palavras-chave e rotas em comum, depois a mesma app).
- **Busca:** `POST` com CSRF; o termo nunca vai para a URL nem para um log. `GET` responde 405.

### Busca

Índice invertido em memória, montado uma vez por catálogo. Radicais, prefixos e trigramas selecionam candidatos. A linguagem comum avalia somente os permitidos, com pesos para título, palavras-chave, resumo, títulos internos e corpo, nessa ordem. Empates seguem a ordem do catálogo. A busca global usa o provedor `skeleton_helpcenter.articles`.

### Extensão

- `HelpService` (API de serviços) para outras apps lerem categorias, artigos, um artigo renderizado, a busca e a ajuda de uma rota.
- `register_article_source(ArticleSource(...))`: artigos que outra app mantém nas próprias tabelas. A fonte roda no contexto da organização, com a pessoa como ator, num savepoint; a falha dela só tira o grupo dela; endereço que não é caminho do mesmo site é descartado.
- Encaixes `skeleton_helpcenter.help_actions` (`action`, ações no fim da página inicial e ao lado da busca, como abrir um chamado) e `skeleton_helpcenter.article_panels` (`panel`, abaixo de cada artigo), com o sujeito `organization_id`.

## Acceptance

- Sem a app ligada, não há botão nem rotas de Ajuda; com ela ligada e desativada numa organização, a rota da organização responde 404 e o botão some dali.
- A mesma pessoa vê os mesmos artigos em `/help/` e em qualquer organização; artigos `platform` só com papel da plataforma; `/platform/help/` redireciona para `/help/` mantendo só `from`.
- Artigos de app não efetiva e de audiência que a pessoa não tem não aparecem em nenhuma página, na busca nem na API.
- O artigo tem sumário com âncoras que existem no HTML, anterior/próximo e relacionados.
- Busca por `POST` acha por palavra sem acento e por prefixo; `GET` na busca responde 405.
- A fonte de outra app aparece só com a app dela efetiva; a que falha não derruba a página; endereço externo é descartado.
- `HelpService` cumpre o contrato da API de serviços (ator, contexto, app desativada).
- `tests/contrib/helpcenter/` passa com a role runtime do PostgreSQL.
