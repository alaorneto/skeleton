# Criar um projeto e adicionar negócio

Uma app de negócio é um módulo Django do projeto derivado — como tarefas ou anotações — construído sobre identidade, isolamento multi-tenant, autorização e auditoria fornecidos pelo núcleo. Este guia organiza o desenvolvimento em três frentes: escrever modelos e serviços seguros, declarar como a app se integra ao núcleo e publicar artefatos assinados para instalação. Antes de começar, consulte [apps, pacotes e deployment](concepts.md#apps-pacotes-e-deployment) e [registros e banco de dados](concepts.md#registros-e-banco-de-dados).

## Copiar o template sem renomear o núcleo

Crie seu projeto usando o botão de template Git do provedor ou um clone versionado. Nunca copie `.env`, `.venv`, bancos locais, `.private`, cookies ou chaves de fixture.

```sh
git clone "$TEMPLATE_REPO" meu-projeto
```

Ajuste a identidade visual e os nomes do projeto, as variáveis privadas, os hosts, o remetente de e-mail, os provedores de identidade (IdPs) e os segredos. Preserve intactos os módulos `skeleton`, os app labels do núcleo e `AUTH_USER_MODEL`. Registre as apps do projeto em `PROJECT_APPS` (`config/settings/project.py`) e suas rotas em `config/urls_project.py`. Não modifique o núcleo para acomodar regras de negócio específicas — o núcleo nunca importa `applications` nem `examples`.

```python
# config/settings/project.py
PROJECT_APPS = ["applications.tasks.apps.TasksConfig"]
```

Defina um `AppConfig` com `name="applications.tasks"` e um `label` exclusivo (como `project_tasks`), sem reutilizar labels do núcleo nem do exemplo, pois o label identifica a app no Django e nas migrations. Registre metadados em `ready()` sem consultar o banco. Tanto views quanto jobs devem chamar serviços autorizados, nunca managers internos que contornem as políticas.

## Começar uma app com `skeleton_startapp`

O ponto de partida recomendado para qualquer app nova é o gerador do núcleo, em vez de copiar `examples/notes` ou criar arquivos manualmente:

```bash
python manage.py skeleton_startapp project_tasks --app-id com.example.tasks --publisher example-publisher --model Task
```

O `.gitignore` deste repositório ignora o conteúdo de `applications/`, exceto `applications/__init__.py`, para que checkouts locais de apps desenvolvidas em repositórios próprios não sujem o `git status` do núcleo. Em um projeto derivado que versiona suas apps no mesmo repositório, remova do `.gitignore` as linhas `applications/*` e `!applications/__init__.py`; do contrário, o Git não rastreará a app gerada.

O gerador cria `applications/<package>/` (o nome do pacote segue o label por padrão; altere com `--package-name` e o diretório-pai com `--directory`) contendo:

- `apps.py`: `AppConfig` com `name = __package__` e o label informado; `ready()` registra o manifesto com `register_app` e um `TableSpec` com `read_fields`, `write_fields` e `sensitive_fields` explícitos (tuplas de nomes; listas são convertidas, mas string solta ou item inválido levanta `TypeError`). O check `E008` exige declarar como sensível todo campo não relacional chamado `password`, `token`, `token_digest`, `secret`, `private_key` ou `recovery_codes` (os mesmos nomes redigidos pela auditoria);
- `models.py`: modelo `SecuredRecord` mínimo (`code` único entre registros vivos da organização e `title`);
- `service_api.py`: `<Model>Service` (`ServiceAPI`) com `<model>_count`, `list_<model>_summaries` e `get_<model>`, DTO `<Model>Summary` e `app_label` da app;
- `views.py`, `urls.py` e `api_urls.py`: página `tenant_page` e resumo `TenantAPI` chamando o serviço, sem consultar o modelo diretamente;
- `tests/test_service_api.py`: teste de contrato `assert_service_contract(<Model>Service)` e os seis testes de cenário para os três métodos (caminho autorizado, default deny, registro privado como inexistente, isolamento A/B, app desativada e ator divergente);
- `tests/conftest.py`: fixture `skeleton_db` distribuída no wheel (`skeleton.testing.database`), que deixa o schema no template migrado a cada teste (lê o template do cache ou migra uma vez por processo, reaproveita o schema entre testes ou o recria, e usa um banco por worker com `pytest -n`) executando as asserções na role runtime;
- `templates/<app_label>/home.html` e `migrations/__init__.py`;
- `docs/spec.md`, `docs/adr.md` e `docs/service-api.md` com as seções exigidas pelo check `E012` (texto inicial para substituir). Links para a documentação do núcleo usam endereços absolutos na tag da versão instalada (`https://github.com/alaorneto/skeleton/blob/v<versão>/docs/...`), nunca caminhos relativos externos à app, funcionando também em repositórios próprios e pacotes publicados;
- `manifest.json` v2 gerado por `manifest_template`, com `runtime.urls`, `runtime.api_urls`, `runtime.service_api` e uma entrada de navegação apontando para os módulos criados. A compatibilidade nasce no piso de `runtime.service_api` (`SERVICE_API_CORE_MINIMUM`, `0.0.0`) até `<1.0.0`, e `default_enabled` nasce `false` (o campo é obsoleto e ignorado, e `package doctor` alerta quando está `true`).

O comando aplica os mesmos validadores de `skeleton.system.packages` sobre label, pacote, IDs e modelo, recusa namespaces reservados (`sk_*`, `skeleton`, `config`…) e diretórios já existentes, e nunca edita settings. Os templates de geração vivem em `skeleton/system/app_template/` dentro do wheel do core. Ao concluir, imprime os próximos passos:

1. adicionar `applications.<package>.apps.<Package>Config` em `PROJECT_APPS` (`config/settings/project.py`);
2. `python manage.py makemigrations <app_label>`;
3. `python manage.py record_infrastructure <app_label> --write` (migration de infraestrutura; veja [Migration de segurança](#migration-de-segurança));
4. `python manage.py migrate`;
5. `python manage.py sync_table_catalog`;
6. `python manage.py check_skeleton_schema`;
7. confirmar que as migrations da app não criam view, função acessível ao runtime, privilégio por coluna nem trigger em tabela técnica no schema `skeleton` (reprovado por `check_skeleton_schema`); atualizar `migrations.leaves` no manifesto, revisar `spec.md` e `adr.md` e completar a API de serviços (`service_api.py` e `docs/service-api.md`; veja [API de serviços da app](#api-de-serviços-da-app));
8. executar a suíte da app: `python -m pytest applications/<package>/tests` com `TEST_DATABASE_URL` (role `skeleton_runtime`), `TEST_MIGRATION_DATABASE_URL` (role `skeleton_owner`) e `SKELETON_TEST_ALLOW_SCHEMA_RESET=1`, em um banco `*_skeleton_test` provisionado como em `deploy/postgres/bootstrap.sql` (incluindo `GRANT CREATE ON DATABASE <banco> TO skeleton_owner` para recriar o schema); veja [Isolamento da suíte](testing.md#isolamento-da-suíte);
9. `python manage.py package doctor applications/<package>` (veja [Diagnosticar antes de empacotar](#diagnosticar-antes-de-empacotar));
10. publicar com `package build` (veja [Publicar apps e releases assinados](#publicar-apps-e-releases-assinados)).

**Repositório próprio (`--standalone`).** Com `--standalone`, o gerador cria a raiz de um repositório Git em que a app é o próprio pacote (`<directory>/<package>/`), acrescentando:

- `.gitattributes` com `export-ignore` para `.gitattributes`, `.gitignore`, `.github`, `pyproject.toml` e `README.md` (garantindo que `package build --git-ref` empacote apenas a app);
- `.gitignore` (caches, `.venv/`, `dist/`, `*.skapp`, `*.pem`, `*.key`, `.env`);
- `pyproject.toml` apenas com configuração de `pytest` (`DJANGO_SETTINGS_MODULE = "skeleton.testing.host.settings"` e plugin `skeleton.testing.host.pytest_plugin`, que importa os testes como `applications.<package>.tests.*`) e `ruff`, sem `[project]`;
- `.github/workflows/ci.yml` (serviço PostgreSQL, checkout no diretório com nome do pacote, instalação do wheel do núcleo via `SKELETON_VERSION`, `provision`, `pytest` e `doctor --git-ref HEAD`; o job de publicação vem comentado para o operador escolher onde guardar a chave);
- `README.md` com os passos locais, substituindo `PROJECT_APPS` por `SKELETON_DEV_APPS`.

**Dentro de uma suíte (`--suite`).** Com `--suite <raiz da suíte>`, a app é criada dentro do repositório de uma [suíte de apps](#criar-uma-suíte-de-apps), na versão, no publicador e nas faixas da suíte, com `suite` no manifesto e o próprio `AGENTS.md`, e entra em `members.required` do `suite.json` (com `--optional`, em `members.optional`).

O código gerado é apenas um ponto de partida: revise allowlists e `sensitive_fields` a cada campo novo e implemente todos os testes de isolamento, autorização e concorrência exigidos pelo `AGENTS.md`.

### Manifest, ativação e superfícies próprias

O manifesto (`manifest.json`) é o contrato versionado da app: identifica o componente e declara tudo o que ele exige e expõe. Cada app lê o arquivo canônico com `AppManifest.from_json(Path(self.path) / "manifest.json", app_config=self)` e o registra em `AppConfig.ready()`, separadamente dos `TableSpec` de suas tabelas. O contrato declara ID estável, versão, `publisher`, label e pacote, faixas de compatibilidade e dependências **por app ID com faixa de versão** (nunca por nome de distribuição Python).

A seção `runtime` define campos de configuração escalares, navegação, módulos de URLs e API, política de habilitação e documentação. No formato 2, inclui também `administration` (seções e telas de parâmetros) e `model_ui` (apresentação de negócio fora do admin). `ConfigField`, `MenuEntry` e specs imutáveis de apresentação derivam diretamente do manifesto canônico — não mantenha definições duplicadas. O registro em `ready()` nunca consulta o banco nem executa DDL, e todas as dependências precisam estar instaladas em versões compatíveis e sem ciclos.

**Ícones de menu.** No formato 2, cada entrada de `runtime.navigation` pode declarar seu ícone usando um de dois campos opcionais (mutuamente exclusivos): `icon` (um conceito do núcleo em `CONCEPT_ICONS` de `skeleton/common/icons.py`, como `calendar` ou `files`) ou `icon_svg` (caminho para um `.svg` próprio da app fora de `migrations/`, `templates/`, `docs/` e `wheels/`). O SVG segue o estilo de traço do núcleo: `viewBox="0 0 24 24"`, até 32 primitivas geométricas diretas (`path`, `circle`, `ellipse`, `line`, `polyline`, `polygon`, `rect`) e até 8 KiB; preenchimentos, cores, `style`, grupos, texto, referências, scripts, DOCTYPE e entidades são recusados (`skeleton/common/stroke_icons.py`). O arquivo original nunca é entregue ao navegador: o núcleo reconstrói a geometria em seu próprio `<svg>`. Pela regra **um conceito, um ícone**, um SVG igual ao do núcleo ou ao de outra app é recusado. Sem o campo, a entrada recebe o ícone `apps`. O recurso exige piso `NAVIGATION_ICON_CORE_MINIMUM` (0.10.0); o conceito e o arquivo são validados por `skeleton.E051`, e ícones inválidos nunca derrubam o processo (fazem fallback para `apps`).

**Perfis de acesso no manifesto.** No formato 2, `runtime.access_profiles` declara até 32 perfis que a app oferece e `runtime.access_profile_contributions`, até 32 contribuições a perfis de outras apps; qualquer um dos dois exige piso `ACCESS_PROFILES_CORE_MINIMUM` (0.15.0):

```json
"access_profiles": [
  {"id": "acme_orders.clerk", "label": "Atendente", "description": "Registra clientes e pedidos",
   "table_permissions": [{"table_key": "acme_orders.order", "actions": ["read", "create", "update"]},
                         {"table_key": "acme_orders.customer", "actions": ["read"]}]}
],
"access_profile_contributions": [
  {"profile": "acme_crm.sales", "table_permissions": [{"table_key": "acme_orders.order", "actions": ["read"]}]}
]
```

O `id` é `<app_label>.<nome>` da própria app, com até 64 caracteres e único entre as apps; `label` tem até 150 caracteres e `description`, até 500. Cada perfil ou contribuição traz de 1 a 64 entradas em `table_permissions`, uma por tabela **da própria app**, com ações únicas entre `read`, `create`, `update`, `delete`, `restore`, `manage_access` e `audit`; tabelas de outra app, capacidades e campos desconhecidos são recusados no `package build` e no `package doctor`, e `skeleton.E057` confere na carga que cada tabela é um `SecuredRecord` exposto da app. Uma contribuição nomeia o perfil de outra app e fica inerte enquanto nenhuma app instalada o oferece. Na organização, cada perfil vira um papel e um grupo geridos, reconciliados a cada ativação e desativação ([perfis de acesso das apps](access-control.md#perfis-de-acesso-das-apps)); o setup da app usa `AccessService.profile_group` para sugerir o grupo do perfil ao conceder acesso a registros.

**Templates de documento embarcados.** No formato 2, `runtime.document_templates` declara até 8 modelos de documento para impressão (`{"slug": "recibo", "path": "document_templates/recibo"}`), com `slug` único em `[a-z][a-z0-9-]{0,39}` e as mesmas regras de `path` dos temas. Exige piso `DOCUMENT_TEMPLATES_CORE_MINIMUM` (0.22.0) em `compatibility.skeleton`. O formato do diretório está em [modelos trazidos por apps](documents.md#modelos-trazidos-por-apps); modelos inválidos são bloqueados em `package build`, reportados em `package doctor` (`document_template_invalid`) e convertidos em `skeleton.E064` na carga. Um modelo pode trazer imagens para os textos em `images/`, citadas como `model-image:<nome>` ([imagens dos textos do modelo](documents.md#imagens-dos-textos-do-modelo)); isso exige piso `DOCUMENT_TEMPLATE_IMAGES_CORE_MINIMUM` (0.33.0), e uma imagem não citada gera o aviso `document_template_warning` no `package doctor`.

**Artigos de ajuda.** No formato 2, `runtime.help` declara o diretório dos artigos de uso da app (`{"root": "help"}`), dentro da app e fora de `migrations/`, `templates/`, `static/`, `docs/` e `wheels/`. Exige piso `HELP_CORE_MINIMUM` (0.25.0) em `compatibility.skeleton`. O formato do diretório e a central que os mostra estão em [artigos de ajuda e central de Ajuda](#artigos-de-ajuda-e-central-de-ajuda); artigos inválidos são bloqueados em `package build`, reportados em `package doctor` (`help_invalid`) e convertidos em `skeleton.E071` na carga.

**Integrações externas.** No formato 2, quatro chaves declaram o que a app troca com o mundo de fora ([integrações externas das apps](#integrações-externas-das-apps)): `runtime.outbound_hosts` (até 64 nomes DNS exatos, desde 0.40.0 ([#1476](https://github.com/alaorneto/skeleton/issues/1476)), e até 16 antes; minúsculos, com `:porta` opcional de 1 a 65535; sem curinga, esquema, caminho, credencial nem IP), `runtime.secret_fields` (até 16 segredos `{"name", "label", "help_text", "scope"}`, `name` único em `[a-z][a-z0-9_]{0,39}` nos dois escopos e diferente dos campos de configuração; `scope` é `"organization"`, o padrão, ou `"instance"`, desde 0.23.0), `runtime.inbound_webhooks` (até 8 `{"code", "label"}`) e `runtime.public_links` (até 16 `{"scope", "label", "permanent", "query", "accepts_post", "failure_limit"}`; `permanent` e `query`, de 1 a 5 nomes de parâmetro em `[A-Za-z_][A-Za-z0-9_]{0,39}`, desde 0.33.0; `accepts_post`, só com `permanent`, e `failure_limit`, de 1 a 100 e só com `accepts_post`, desde 0.37.0). `runtime.connection_steps` (desde 0.42.0, [#1486](https://github.com/alaorneto/skeleton/issues/1486)) conta, em até 8 passos `{"title", "detail", "webhook", "secret"}`, o que a organização faz para ligar a app ao provedor: `webhook` aponta um código de `inbound_webhooks` e `secret`, um segredo com escopo de organização, no máximo um dos dois por passo e sem repetir. Uma biblioteca first-party só declara `outbound_hosts`. `package build` grava em `compatibility.skeleton` o piso `APP_INTEGRATIONS_CORE_MINIMUM` (0.22.0) quando a app usa qualquer uma delas; um núcleo anterior recusa a chave como desconhecida. Um segredo com `"scope": "instance"` eleva o piso a `INSTANCE_SECRETS_CORE_MINIMUM` (0.23.0), um link com `permanent` ou `query`, a `PERMANENT_PUBLIC_LINKS_CORE_MINIMUM` (0.33.0), e um com `accepts_post`, a `POSTING_PUBLIC_LINKS_CORE_MINIMUM` (0.37.0); `connection_steps`, a `CONNECTION_STEPS_CORE_MINIMUM` (0.42.0).

**Requisitos da instância.** `runtime.requirements` (desde 0.46.0, [#1546](https://github.com/alaorneto/skeleton/issues/1546)) diz o que a instância precisa ter para a app funcionar, e o agente de deployment confere antes de instalar, atualizar ou retirar ([requisitos da instância](#requisitos-da-instância)). `package build` grava o piso `INSTANCE_REQUIREMENTS_CORE_MINIMUM` (0.46.0).

**Temas da instância embarcados.** No formato 2, `runtime.instance_themes` declara até 4 temas trazidos pela app (`{"slug": "aurora", "path": "themes/aurora"}`), com `slug` único em `[a-z][a-z0-9-]{0,31}` e `path` dentro da app (fora de `migrations/`, `templates/`, `static/`, `docs/` e `wheels/`, sem sobreposição entre temas), no formato do [pacote de tema](appearance.md#pacote-de-tema). Exige piso `INSTANCE_THEMES_CORE_MINIMUM` (0.3.0) em `compatibility.skeleton`. O `theme.json` deve declarar `id` igual a `<app_id>.theme.<slug>` e faixa `compatibility.skeleton` cobrindo a menor versão do núcleo aceita pela app. Temas inválidos são bloqueados em `package build`, reportados em `package doctor` (`instance_theme_invalid`) e convertidos em `skeleton.E047` na carga (ficando fora do catálogo sem derrubar o processo). O roteiro completo de autoria — incluindo `skeleton_startapp --with-theme <slug>` e `skeleton.testing.appearance.assert_app_themes_valid` — está em [criar e publicar um tema](themes.md#publicar-junto-de-uma-app), com exemplo em `examples/themes/caderno/`.

**Landing pages embarcadas.** No formato 2, `runtime.landing_pages` declara até 4 landing pages trazidas pela app (`{"slug": "aurora", "path": "landings/aurora"}`), com as mesmas regras de `slug` e `path` dos temas e piso `LANDING_PAGES_CORE_MINIMUM` (0.40.0). O `landing.json` usa o `id` `<app_id>.landing.<slug>`. Elas ficam disponíveis para a página inicial da instância e, conforme `scopes`, para a página pública das organizações; instalar a app não publica nenhuma. Formato, isolamento e roteiro em [landing pages](landing-pages.md#trazer-junto-de-uma-app); check `skeleton.E078`.

**Rotas, guardas e templates.** As rotas da app são montadas antes dos gateways, exclusivamente sob `/o/<org>/apps/<app_label>/` e `/api/v1/o/<org>/apps/<app_label>/`, sempre recebendo contexto organizacional validado. Antes de executar qualquer view (mesmo sem `tenant_page`), o guarda do núcleo exige:

- login (visitante anônimo redireciona para login com `next`; API responde 403 JSON);
- organização válida no contexto (404 para quem não possui vínculo);
- app ativa na organização;
- MFA cadastrado quando `SKELETON_REQUIRE_ADMIN_MFA` está ativo e o usuário possui alguma capacidade (redirecionamento para `mfa_index` no HTML; 403 `mfa_required` na API).

Ainda assim, `tenant_page` e `TenantAPI` continuam recomendados pelo tratamento padronizado de erros e fuso horário. `config.urls_project` também precede os gateways para não perder rotas do projeto. Não crie rotas organizacionais fora desse contrato.

Rotas web de organização declaradas manualmente (por exemplo em `config/urls_project.py`) devem começar com `ORG` de `skeleton.tenancy.routing` (`path(f"{ORG}relatorios/", ...)`), nunca com o literal `o/<uuid:organization_id>/`: assim `reverse` e `{% url %}` produzem `/o/<uuid>/…` no domínio principal e a URL limpa no endereço próprio da organização. Nunca monte `/o/<uuid>/` por concatenação de string; use `organization_prefix(organization_id)`. Rotas de apps montadas pelo núcleo já utilizam o conversor, e rotas de API permanecem em `api/v1/o/<uuid:organization_id>/…`. No endereço próprio da organização, rotas globais do projeto fora de `ORG` só respondem se seu prefixo constar em `SKELETON_ORGANIZATION_SITE_EXTRA_PREFIXES` ([controle de acesso](access-control.md#host-de-organização)); as demais retornam 404 lá, mantendo funcionamento normal no domínio principal.

Nos templates de apps:

- finalize o título com `· {{ site_name }}` ([interface](ui-design.md#título-e-marca-no-endereço-da-organização)), nunca com o literal "Skeleton": no endereço da organização exibe o nome dela, e no domínio principal o nome do produto configurado pela plataforma ([marca da instância](appearance.md));
- para logo, cor ou rodapé, utilize `instance_brand` (`name`, `footer_text`, `color`, `logo_url`, `logo_dark_url`, `icon_url`), disponibilizado por `organization_shell`, sem fixar "Skeleton" nem cores literais no HTML; nunca declare rotas sob a raiz reservada `brand/`;
- siga o [vocabulário visual](ui-design.md#vocabulário-visual) e o mapa de [ícones](ui-design.md#ícones): estados via `status_badge`, marcadores via `marker` e ícones de conceito via `"<conceito>"|concept_icon` (ícones de ação, como `plus` e `trash`, vão pelo nome), sem redesenhar ícones para conceitos que o núcleo já possui.

**Instalação global vs. ativação por organização.** Instalar torna o código e as migrations disponíveis no ambiente compartilhado; ativar autoriza uma organização específica a usar a app, sem instalar pacotes Python nem executar DDL. `/o/<org>/apps/` gerencia ativação e configuração exibindo a versão declarada. O estado fica persistido em `AppInstallation` (`OrganizationRecord` com UUID, infraestrutura de migration e auditoria). Se uma configuração persistida deixar de caber no manifesto (por exemplo, campo removido), apenas aquela app naquela organização é bloqueada (`configuration_valid` falso, recusa em `require_application_enabled` e remoção do menu): a tela explica o problema e nem página nem API permitem sobrescrever — a correção deve vir por data migration.

**Primeiros passos numa organização vazia (#1077).** Enquanto nenhuma app está em uso na organização, o início, o menu e `/o/<org>/apps/` mostram a quem tem `apps.manage` o cartão "Comece por aqui": liberar (a plataforma oferece a app à organização), ativar e convidar pessoas. O link para a página da organização na Plataforma aparece só para quem já administra a plataforma; quem não administra lê que deve pedir a liberação a quem administra a organização. Em `/o/<org>/apps/`, cada app liberada e desativada tem o botão **Ativar** (`POST /o/<org>/apps/<app_label>/activate/`, com CSRF e a revisão da ativação como CAS), que liga a app mantendo a configuração. Ativar leva direto a **Quem usa** (`/o/<org>/apps/<app_label>/admin/people/`, desde 0.42.0, [#1486](https://github.com/alaorneto/skeleton/issues/1486)) quem tem `access.manage`, quando a app tem [perfis de acesso](access-control.md#perfis-de-acesso-das-apps) e ninguém a usa ainda; os demais ficam na página da app, com o próximo passo na mensagem. A ativação travada pela plataforma, a dependência desativada e a revisão antiga voltam como mensagem na lista. Salvar o formulário de configuração também confirma o que foi feito. Na Plataforma, a tabela de aplicativos da organização oferece **Liberar** (a disponibilidade da app) para o que ainda não foi oferecido. Dependências e métricas de limite aparecem pelo nome de exibição: a métrica de uma app sem `label` aparece como "<nome da app>: <nome da métrica>", e `register_quota_metric` aceita `label=` desde 0.16.0.

A configuração JSON é integralmente redigida na auditoria; segredos pertencem exclusivamente à configuração privada do deployment, nunca ao JSON organizacional. Sem linha persistida em `AppInstallation`, a app permanece **desativada** na organização (`default_enabled` no manifesto não ativa apps). Na API, `If-Match` é obrigatório — use revisão virtual `"0"` na primeira gravação e a revisão atual nas seguintes — garantindo CAS, enquanto o bloqueio de `Organization` serializa a validação de dependências.

Configurar apps exige a capacidade `apps.manage` (gestor de apps `app_manager` ou administrador); quem não a possui recebe 404 no painel e na API. O painel lista apenas apps disponíveis para a organização; uma app ativa posteriormente retirada pela plataforma aparece sinalizada, com negócio bloqueado, aceitando apenas desativação (outros `PUT` retornam 400 `app_unavailable`). Telas organizacionais `custom` com `organization_admin_only` no manifesto também exigem `apps.manage` (o nome do campo permanece por compatibilidade).

**Como uma app aparece em Configurações.** Basta declarar as telas em `runtime.administration.screens`: cada tela `scope: "organization"` (a `configuration` gerada pelo núcleo ou uma `custom` com `url_name` próprio) vira uma aba da área que nomeia em `settings_area` ou, sem ela, é aberta por **Configuração › Aplicativos** enquanto a app estiver efetiva, para quem tem `apps.manage`; cada tela `scope: "platform"` com handler registrado vira uma entrada do grupo **Apps** no menu da plataforma. O rótulo é o `label` da tela, a ordem segue a `order` e o ícone é o da primeira entrada de `navigation` da app. Uma tela `custom` de organização pode ainda declarar `"require": "<app_label>.<nome>"`, uma condição registrada com `register_admin_requirement` em `ready()` que, com motivo, abre a tela só para leitura e recusa gravações com 403 (piso `ADMIN_REQUIREMENT_CORE_MINIMUM`, 0.15.0; veja [condição da tela](application-admin-ui-plan.md#condição-da-tela-require)).

O estado das apps de uma organização (`application_states()`: disponibilidade, ativação, configuração e estado efetivo com dependências) é lido em número fixo de consultas e memoizado apenas durante a requisição atual (qualquer escrita na requisição desativa o memo, e nada é cacheado entre requisições, garantindo efeito imediato de revogações). `navigation_for_user`, `require_application_enabled` e `authorized_queryset` consomem esse estado, e o menu avalia permissões de tabela em consulta única (`table_permissions`).

Desativar uma app bloqueia suas rotas próprias, o gateway e as policies e remove suas entradas de menu, mas preserva registros, UUIDs e ACLs. Como o bloqueio ocorre na camada de URL (`guard_application_urls` para `runtime.urls` e `guard_application_api_urls` para `runtime.api_urls`), até endpoints que não chamam `authorized_queryset` fecham automaticamente. Com a app (ou dependência transitiva) desativada, a API retorna 404 neutro (`{"code": "not_found"}`), enquanto `/api/v1/o/<org>/apps/<app_label>/configuration/` permanece acessível ao administrador para reativação. Reativar não concede `TablePermission`. Operações globais de instalação, atualização e retirada do código ocorrem em `/platform/updates/` via agente separado; o processo web nunca roda instalador nem DDL, e remoção de dados ou schema é estritamente offline e revisada.

Não existe interface genérica do Django admin: modelos registrados com `@admin.register` não são roteados, evitando contornar serviços de lifecycle, CAS e auditoria. Telas globais de uma app são declaradas em `administration.screens` com `scope: "platform"` e `kind: "custom"` (handler registrado por `register_admin_handler`, de `skeleton.system.administration`), montadas em `/platform/apps/<app_label>/` sob o guarda da plataforma (com reautenticação quando `sensitive`). Telas de negócio organizacional vivem no viewer em `/o/<org>/catalog/` e `/o/<org>/tables/<table_key>/`.

O [contrato de administração e interfaces](application-admin-ui-plan.md) detalha grupos automáticos, telas de parâmetros, layouts e adaptadores de serviço. Manifestos novos usam `manifest_version=2` com compatibilidade a partir do piso de `runtime.service_api` até `<1.0.0`; artefatos assinados v1 e v2 permanecem legíveis sem normalização nem alteração de bytes/digest. Embora `col_span` e `rows` (inclusive `null`) exijam `FIELD_DIMENSIONS_CORE_MINIMUM`, tanto ele quanto o piso v2 são `0.0.0` em todo núcleo publicado. `administration.screens` aceita apenas `configuration` ou `custom` de parâmetros, nunca `model_list` ou metadados de tabela; `TableSpec` — nunca o layout — define leitura, escrita e sensibilidade. Campos em `configuration_fields` do manifesto v2 podem declarar `"managed_by": "platform"` (padrão `"organization"`): a organização apenas lê e o administrador da plataforma grava por organização, exigindo o piso `PLATFORM_MANAGED_CONFIG_CORE_MINIMUM` (0.6.0), verificado no build e no `package doctor` ([configurações geridas pela plataforma](managed-settings.md#campos-de-app-geridos-pela-plataforma)).

O núcleo distribui `django-crispy-forms==2.7` e o pack SSR `skeleton_crud` no wheel. Customize a apresentação exclusivamente via `runtime.model_ui` do manifesto canônico, sem arquivos paralelos nem editor no admin. O exemplo Notes demonstra abas Identificação e Conteúdo, rótulos Código, Título e Texto e spans `code:4`, `title:8` e `body:12` com `rows:8` (veja o [exemplo JSON completo](application-admin-ui-plan.md#3-manifesto-canônico-v2)). `col_span` aceita inteiro exato de 1 a 12 e `rows` inteiro exato de 1 a 40 (omissão ou `null` mantém padrões; bool, string e float são recusados). `rows` exige textarea editável efetivo (ou override `textarea`/`json` compatível), nunca campos somente leitura, inputs, selects ou relações, sem alterar validators. Seções com `columns` 1 ou 2 definem largura padrão 12 ou 6, campos largos usam 12 e spans explícitos prevalecem. A grade preserva ordem de DOM e foco e colapsa para linha inteira até 600px.

Modelos elegíveis sem `model_ui` recebem defaults automáticos sem exigir `Form` nem templates próprios. O renderer mantém CSRF, `media`, validação, CAS e persistência em todos os formulários, incluindo perfil, acesso e configuração. O viewer genérico atende apenas `SecuredRecord` exposto via `TableSpec.expose_api=True`; `SystemRecord` e `OrganizationRecord` globais ou técnicos seguem com serviços e superfícies dedicados e não ganham CRUD por declarar layout.

### Dependências entre apps

`dependencies` mapeia cada app ID exigido para uma faixa de versão (como `{"com.example.customers": ">=1.2,<2.0"}`), e `conflicts` usa o mesmo formato para versões incompatíveis. Pré-releases dentro da faixa a satisfazem (`1.2.0-rc.1` satisfaz `>=1.0.0,<2.0.0`) em qualquer versão suportada de `packaging`; pela regra PEP 440, pré-releases do próprio limite ficam de fora (`1.0.0rc1` não satisfaz `<1.0.0` nem `>=1.0.0`). O núcleo não entra em `dependencies` — sua faixa vive em `compatibility.skeleton`, e declarar `django-skeleton` como dependência é recusado. Não existem dependências opcionais: toda integração que exige o código de outra app deve declará-la.

O mesmo resolvedor (`skeleton.system.dependencies.resolve_dependencies`) executa em quatro pontos e relata todos os problemas de uma vez com códigos estáveis:

| Momento | O que acontece com um problema |
|---|---|
| `package doctor --inventory` | Listado antes de empacotar, junto com sugestões do catálogo, se houver. |
| Prévia no agente | Recusa o plano antes de copiar o projeto ou extrair pacotes. |
| Carga do inventário no startup | Dependência faltante, fora da faixa, ciclo ou conflito falha fechado. |
| `manage.py check` (E011) | Um erro por problema, incluindo incompatibilidade de plataforma. |

| Código | Significado |
|---|---|
| `missing_dependency` | A app exigida não está instalada nem incluída no plano. |
| `incompatible_dependency_version` | A app exigida existe, mas a versão resultante está fora da faixa. |
| `dependency_cycle` | As dependências formam um ciclo; o detalhe traz o caminho. |
| `conflicting_release` | Uma app declarada em `conflicts` está presente numa versão da faixa. |
| `incompatible_platform` | `compatibility` não aceita o core, o Python ou o Django do alvo. |
| `identity_collision`, `namespace_collision` | Duas apps com o mesmo ID, label ou pacote Python. |
| `wheel_pin_conflict` | Duas apps fixam versões ou builds diferentes da mesma distribuição Python. |
| `no_compatible_release` | Ao escolher versões para um núcleo alvo, nenhuma versão publicada da app aceita esse núcleo (ou a plataforma); o detalhe traz a versão instalada. |
| `project_local_incompatible` | Uma app do projeto local (que só pode ser mantida) não aceita o núcleo alvo. |
| `resolution_too_complex` | Combinações demais para escolher o conjunto de versões; reduza as faixas ou atualize por partes. |

A ordem resolvida define o inventário e `INSTALLED_APPS`: toda app é carregada depois de suas dependências, garantindo que seu `ready()` já encontre as dependências registradas.

Acima da ativação organizacional está a **disponibilidade** controlada pela plataforma (`skeleton/system/availability.py`). `set_app_availability` (CAS, revisão virtual `0`), `grant_app` e `revoke_app` exigem administrador da plataforma e gravam apenas linhas globais:

- `grant_app` recusa conceder uma app cuja dependência esteja indisponível para a organização (`dependency_unavailable`);
- `revoke_app` recusa revogar enquanto existir dependente concedida (`dependent_granted`);
- `application_state` expõe `available`, `require_application_enabled` exige disponibilidade da app e de suas dependências (respondendo 404 via `ApplicationUnavailable` na ausência) e `configure_application` recusa ativar app indisponível (`app_unavailable`), permitindo apenas desativar;
- telas de parâmetro `custom` de apps indisponíveis para a organização somem da lista e respondem 404 direto (`ApplicationUnavailable`), mantendo acessível apenas a tela de configuração do núcleo para desativação;
- `configure_application` adquire lock via `organization_lock(user, capability="apps.manage")`, revalidando organização e capacidade após o lock em qualquer superfície (página, API ou serviço);
- sem linha de disponibilidade, a app é **indisponível** para todas as organizações; concedê-la a uma organização cria `selected` (nunca `all`), e reconceder restaura a concessão e a escolha prévia de ativação da organização.

### Default fechado e upgrade da ativação (#22)

Instalar uma app não a disponibiliza nem a ativa: toda app recém-instalada nasce em modo `selected` sem concessões (a única exceção são as [apps first-party ativas por padrão](#apps-first-party-ativas-por-padrão)) (`synchronize_inventory` cria o registro quando o inventário traz um novo componente), ficando inacessível até a plataforma conceder e a organização ativar. O campo `runtime.default_enabled` continua aceito no schema v2 para preservar pacotes assinados, mas é ignorado; `AppManifest.default_enabled` serve exclusivamente ao comando de upgrade abaixo.

Organizações que utilizavam apps ativas por padrão preservam seu estado executando `manage.py upgrade_app_activation` (use `--dry-run` para simular sem gravar). Como lê o registro vivo de manifestos e o inventário, o procedimento é um comando retomável via `AppAvailability.upgrade_state` (não uma data migration):

1. em transação global, cria `mode=all` (`pending`) para cada app instalada antes do upgrade sem linha de disponibilidade e marca linhas anteriores como `pending`;
2. em uma transação por organização sob `system_context(reason="upgrade:app-activation")`, cria `AppInstallation(enabled=True)` onde o antigo default era verdadeiro e a organização nunca havia configurado a app;
3. marca o estado como `done`.

Executar novamente após interrupção conclui sem duplicar registros, e organizações criadas depois do upgrade nunca recebem apps pré-ativadas. O conjunto "instalada antes" vem de `ComponentInstallation` quando há inventário do agente (ou de todas as apps carregadas na primeira execução, em deploy manual ou desenvolvimento). Não altere `default_enabled` no mesmo release em que rodar o upgrade. Como o exemplo Notes declara `false`, bancos antigos de desenvolvimento não o reativam automaticamente — use `set_app_availability`.

Em desenvolvimento, `manage.py set_app_availability <app_label> --mode all|selected [--grant SLUG] [--enable SLUG]` libera e ativa a app nas organizações informadas (uma transação por organização). `check_skeleton_schema` avisa quando uma app carregada não possui linha de disponibilidade. Em testes, `skeleton.testing.applications` oferece `open_app`, `activate_app` e `apps_open_by_default`.

Para registrar tipos temporariamente em testes, `skeleton.testing.registries` isola os registries do núcleo e restaura o estado original ao sair (mesmo em falha): `isolated_job_types()` (tipos de job e periódicos), `isolated_event_types()` (copia os do núcleo; consumidores vazios ou preservados com `keep_consumers=True`), `isolated_notification_types()`, `isolated_token_scopes()`, `isolated_search_providers()` (copia os [provedores de busca](#provedores-de-busca) registrados, ou começa vazio com `keep_existing=False`) e `table_spec_override(table_key, **mudanças)`. Utilize-os em uma fixture com `yield` dentro do bloco `with`, sem misturar com `monkeypatch` no mesmo registry (a ordem de teardown corromperia o estado dos testes seguintes).

Tabelas `SecuredRecord` podem habilitar anexos via `TableSpec(attachments=AttachmentPolicy(max_bytes=..., types=(...)))` — com autorização derivada do registro alvo, contagem na cota da organização e bloqueio de download até passar pelo antivírus quando configurado ([arquivos e anexos](files.md#anexos)) — e comentários via `TableSpec(comments=CommentPolicy())`, permitindo leitura e criação a quem lê o registro, edição apenas ao autor e moderação ao administrador ([comentários](comments.md)).

A ativação organizacional segue o fecho transitivo: habilitar uma app exige todas as suas dependências diretas e transitivas habilitadas; desabilitá-la exige que nenhuma app habilitada dependa dela (a mensagem lista as bloqueadoras).

Sempre que o código utiliza outra app, a dependência no manifesto é obrigatória. Os checks abaixo (que rodam sem consultar o banco) aplicam essas garantias (lista completa em [checks](checks.md)):

| Check | Regra |
|---|---|
| E014 | Uma migration da app depende de migration de outra app registrada que não está em `dependencies`. |
| E015 | Um modelo da app tem FK para modelo de outra app registrada que não está em `dependencies`. |
| E016 | `sensitive_fields` do `TableSpec` difere da especificação congelada em `InstallRecordInfrastructure`; crie uma migration nova com `record_infrastructure --write`. |
| E017 | Um `SystemRecord` declara um campo `organization`; esse nome ativa a semântica tenant em querysets e migrations. Use outro nome, como `granted_organization`. |
| W017 | `migrations.leaves` do manifesto difere das folhas reais do grafo de migrations da app. É aviso, e não erro, porque o manifesto é atualizado depois do `makemigrations`; o `build`, o `doctor` e a prévia do agente recusam a divergência. |
| E018 | A API de serviços declarada em `runtime.service_api` não resolve ou está malformada: módulo ausente ou fora do pacote da app, classe ausente, definida fora do módulo ou que não deriva de `ServiceAPI`, `app_label` diferente da app, nenhuma `@service_method`, método público sem `@service_method`, sem docstring ou com argumento posicional. |
| W018 | O manifesto (histórico) não declara `runtime.service_api`. É aviso para que pacotes assinados antigos continuem carregando; `package build` e `package doctor` já recusam a ausência. |
| E019 | Um módulo da app importa de outra app algo que não seja o `service_api` declarado dela, ou importa esse `service_api` sem declarar a app em `dependencies`. Análise estática (AST) de todos os `.py` da app, inclusive imports relativos e `from pacote import modulo`. |
| W019 | A app importa um módulo do núcleo fora das [superfícies públicas](service-api.md#superfícies-públicas-do-núcleo-para-apps). É aviso nesta versão e vira erro numa próxima. |
| E020 | Um modelo `OperationalRecord` tem `expose_api=True` ou `write_fields`; tabelas operacionais são estado de pipeline e nunca vão para o gateway. |
| E029 | Um [fluxo de processo](flows.md#validação-estrutural) declarado com `register_flow` é inválido: chave duplicada, etapa inalcançável, beco sem saída, bifurcação sem junção, gateway sem transição padrão, aprovação sem as transições de aprovado e rejeitado, condição com operador ou campo desconhecido, handler, condição ou regra de atribuição não registrados pela própria app, campo de formulário divergente ou registro de negócio que não é um `SecuredRecord` exposto da app. |
| E026 | Um `EncryptedTextField` não está em `TableSpec.sensitive_fields`, ou um keyring (`MFA_ENCRYPTION_KEYS`, `IDENTITY_PROVIDER_ENCRYPTION_KEYS`) tem chave Fernet inválida. |
| E027 | Check de banco (`check --database`): há segredos cifrados gravados, mas o keyring deles está vazio. |

Declarar uma dependência no manifesto não libera o import livre dos módulos da outra app: o único ponto de consumo permitido é o `service_api` dela.

### Rotina e configuração

No sistema de design v6 ([interface](ui-design.md#navegação), [#1276](https://github.com/alaorneto/skeleton/issues/1276)), os aplicativos ativos no trilho da organização são agrupados **por assunto/domínio** (de 2 a 5 itens por grupo; grupos de um item se juntam ao assunto mais próximo; aplicativos não contratados não aparecem), **nunca por suíte** — planos, suítes e add-ons ficam em **Configurações › Plano e aplicativos**.

O assunto vem do campo opcional `subject` de cada entrada de `runtime.navigation` (formato 2, piso `NAVIGATION_SUBJECT_CORE_MINIMUM`, 0.26.0): um rótulo de 1 a 40 caracteres, numa linha só, igual entre as apps do mesmo domínio (`"subject": "Financeiro"`; maiúsculas e minúsculas não distinguem). As entradas seguem a ordem que a suíte declara: os membros de cada suíte instalada na ordem de `members`, depois as apps avulsas ([#1316](https://github.com/alaorneto/skeleton/issues/1316)). O trilho desenha um título por assunto, na ordem em que cada um aparece; um assunto com uma só entrada entra no fim do grupo anterior (ou do seguinte, quando é o primeiro, sem passar à frente das entradas dele), e as entradas sem assunto ficam no fim, sob **Aplicativos**. O agrupamento é só apresentação (`skeleton.system.applications.group_by_subject`): não muda quem vê cada entrada.

**Ordem, portas e variantes de uma entrada** (desde 0.42.0, piso `NAVIGATION_PROFILES_CORE_MINIMUM`; [#1483](https://github.com/alaorneto/skeleton/issues/1483)). Cada entrada de `runtime.navigation` aceita ainda, todos opcionais:

| Campo | O que faz |
|---|---|
| `order` | Inteiro de 0 a 10 000 (padrão 100): a posição da entrada entre as de todas as apps; empate segue a ordem da suíte. |
| `capability` | Uma capacidade do núcleo que a pessoa também precisa ter para **ver** a entrada. |
| `permission` | `<app_label>.<modelo>:<ação>`: uma permissão de tabela que a pessoa também precisa ter para **ver** a entrada. |
| `variants` | Até 10 formas da mesma entrada, na ordem: a primeira cuja porta (`capability` e/ou `permission`, ao menos uma) a pessoa satisfaz troca o que ela declara entre `label`, `url_name`, `subject` e `order`. |

```json
{
  "label": "Meu fechamento", "url_name": "acme_orders:mine", "table_key": "acme_orders.closing",
  "subject": "Meu trabalho", "order": 30,
  "variants": [
    {"permission": "acme_orders.closing:update", "label": "Fechamento", "url_name": "acme_orders:closings", "subject": "Financeiro", "order": 10}
  ]
}
```

As portas só escondem ou renomeiam: cada rota continua decidindo o acesso no servidor. O núcleo acrescenta a entrada **Tarefas** (as tarefas abertas da pessoa nesta organização): ela abre o grupo do assunto `Trabalho` quando alguma app o usa e, sem ele, fica logo abaixo de Início. Um produto que mostra as tarefas em outra tela a tira do trilho com `SKELETON_NAVIGATION_TASKS = False` em `config/settings/project.py`; o botão do cabeçalho permanece.

Dentro de cada app, separa-se o trabalho diário da administração estrutural:

- **Rotina (`runtime.navigation` e abas da app):** telas do trabalho cotidiano — por exemplo, calendário do dia, recepção, prontuários, pedidos em aberto, movimentação de caixa e relatórios operacionais.
- **Configuração (`runtime.administration.screens`):** cadastros e parâmetros que mudam raramente — por exemplo, tipos de atendimento, consultórios, profissionais, grades de horário, tabelas de preços, categorias e regras da app. Essas telas vivem na área de configuração da organização (`/o/<org>/admin/`, grupo **Apps**, com `settings_area` ativo também em suas sub-rotas), podendo também ser acessadas pela última aba **Configuração** da área da app (sempre restrita a quem passa na porta declarada `apps.manage`, `capability` ou `permission`) ou por atalho explícito (**"Configurar …"** com o ícone `configuration`). O check `skeleton.W059` continua impedindo que a entrada raiz de `runtime.navigation` aponte diretamente para uma tela de configuração.

### API de serviços da app

Toda app expõe suas operações consumíveis por outras apps em `service_api.py`, por meio de classes de serviço em processo. O contrato normativo completo está em [API de serviços entre apps](service-api.md), e o roteiro de implementação no skill `service-api`. Em resumo:

- métodos públicos são keyword-only, recebem `actor` e devolvem DTOs imutáveis ou `Page` de DTOs, nunca modelos nem querysets;
- a autorização ocorre dentro do serviço (`authorized_queryset`, `require_record_action`, capacidades), exigindo a app provedora ativa na organização;
- o serviço participa da transação do chamador e delega efeitos externos a jobs, eventos ou `on_commit`;
- outras apps importam exclusivamente `<app>.service_api` e declaram a dependência no manifesto;
- views e endpoints da própria app também chamam `service_api`, mantendo um único caminho de regra de negócio.

A declaração no manifesto é obrigatória para novos releases:

```json
"runtime": {"service_api": {"module": "applications.tasks.service_api", "classes": ["TaskService"]}}
```

O módulo deve estar dentro do pacote da app e `classes` deve conter nomes simples. Declarar o campo exige `compatibility.skeleton` com piso mínimo `SERVICE_API_CORE_MINIMUM` (suportado por todo núcleo publicado; `package build` grava o piso no artefato). Os checks `E018`/`E019` e o `package doctor` validam o contrato, enquanto o [kit de testes](service-api.md#kit-de-testes-de-contrato) comprova autorização, isolamento e CAS. O exemplo Notes (`examples/notes/service_api.py`) e o gerador já seguem esse padrão. Imports dinâmicos (`importlib`, `__import__`) escapam da análise estática e continuam sendo verificados em revisão de código.

#### Leituras repetidas na mesma página

Uma tela costuma chamar vários métodos de serviço sobre o mesmo registro: o cabeçalho, as abas, um painel, uma contagem. Cada método autoriza e lê por conta própria, e a página paga a mesma leitura várias vezes. Para isso existe o [memo de leitura por requisição](service-api.md#memo-de-leitura-por-requisição) ([#1222](https://github.com/alaorneto/skeleton/issues/1222), núcleo 0.24.0 em diante):

```python
from skeleton.service_api import request_memo


def _project(self, actor, project_id):
    return request_memo("tasks.project", project_id, lambda: self._read_project(actor, project_id))
```

Use o memo para:

- o registro que vários métodos da mesma página leem e autorizam (o contêiner de uma tela de detalhe);
- configuração da organização que toda tela da app consulta;
- o resultado de outro serviço que a página pede mais de uma vez.

Não use o memo para:

- passar modelo ou queryset entre métodos: o valor guardado é DTO imutável, tupla, `frozenset` ou tipo primitivo, e o resto é recusado;
- leitura que muda por SQL direto na mesma requisição, como o próximo número de uma sequência;
- guardar valor entre requisições, em atributo de módulo ou em `request`: o memo termina com a requisição.

Depois da primeira gravação de registro, o memo não guarda mais nada até a requisição terminar. Numa ação que grava, leia antes o que precisar ou passe o valor adiante dentro do próprio serviço. Antes de espalhar o memo, meça a página (`tools/page_cost.py` ou o teste de orçamento da app): ele tira a releitura, não a consulta lenta.

### Apps first-party do núcleo (`skeleton/contrib`)

Algumas apps genéricas — como o calendário e o livro contábil — são distribuídas **dentro do wheel do núcleo**, em `skeleton/contrib/<pacote>`, evitando pacotes `.skapp` separados e matrizes de compatibilidade com o core. Calendário e livro contábil são **bibliotecas** (`kind: "bundled_library"`): capacidades consumidas por outras apps via API de serviços, nunca escolhidas isoladamente pela organização. A central de Ajuda (`helpcenter`) é uma app (`kind: "bundled_app"`): a organização a ativa e as outras apps a estendem pela API de serviços e pelos encaixes ([central first-party](#artigos-de-ajuda-e-central-de-ajuda)).

**Uma biblioteca não entrega telas ao usuário** ([#1113](https://github.com/alaorneto/skeleton/issues/1113)). Ela provê tabelas fundacionais, serviços, APIs e funções para as apps construídas sobre ela; quem mostra calendários, eventos, lançamentos, títulos ou relatórios é a app. Por isso uma biblioteca:

- não tem entrada no menu lateral nem no bloco de aplicativos da página inicial, nem páginas de membro, portal (`portal_urls`, `portal_api_urls`) ou interface declarativa (`model_ui`): o manifesto que declarar `navigation`, portal ou `model_ui` é recusado (`E011`);
- só tem, em `runtime.urls`, as **telas de configuração** da organização: cada rota é o `url_name` ou uma das `routes` de uma tela `kind: "custom"` de `administration.screens` com `scope: "organization"`, alcançada em Configuração › Aplicativos por quem tem `apps.manage` (`organization_admin_only`); rota fora de uma tela de configuração é recusada (`E013`). Telas de configuração da plataforma seguem as regras comuns;
- não declara quadros do painel (`E045`), encaixes nem contribuições a encaixes (`E055`/`E056`): eles pertencem à app que usa a biblioteca;
- mantém `runtime.api_urls` e, em `runtime.user_urls`, só endpoints de dados como os feeds `.ics` do calendário, nunca páginas.

Uma função da biblioteca que deveria estar à mão do usuário vira método da API de serviços, e a app construída sobre ela oferece a tela (por exemplo, `CalendarService.export_calendar` e `issue_calendar_link` para baixar ou assinar um calendário; `LedgerService.entries` e os relatórios para a contabilidade).

O contrato:

| Item | Regra |
|---|---|
| Manifest | `kind: "bundled_app"` ou `kind: "bundled_library"`, manifest v2, `app_label` com o prefixo reservado `skeleton_`, `app_config` em `skeleton.contrib.<pacote>.apps.<Config>` e módulos de runtime sob `skeleton.contrib.<pacote>.`. Sem `files` nem `python_dependencies` próprios. Bibliotecas também não possuem `configuration_fields` nem `default_enabled: true`, e só podem depender de outras bibliotecas (`library_dependency` no E011). Só uma app first-party (`bundled_app`) pode declarar `runtime.activation` ([ativas por padrão](#apps-first-party-ativas-por-padrão)) |
| Local e versão | O manifesto só é aceito dentro do pacote `skeleton` instalado, e sua versão deve ser **exatamente igual** à do core (divergência interrompe o startup com `ImproperlyConfigured`) |
| Prefixo reservado | Apps de terceiros com label `skeleton_*` ou `AppConfig` em `skeleton.contrib` são recusadas; `package build` recusa manifestos `bundled_app` ou `bundled_library` |
| Instalação | Uma biblioteca entra automaticamente em `INSTALLED_APPS` sempre que uma app instalada depende dela (seja do inventário do agente, `SKELETON_DEV_APPS` ou `PROJECT_APPS`), trazendo suas bibliotecas transitivas. O opt-in explícito continua via `SKELETON_BUNDLED_APPS=calendar,ledger` (nomes do mapa fixo `skeleton/conf/bundled.py`; nomes desconhecidos levantam `ImproperlyConfigured`). Variáveis de ambiente nunca informam import paths |
| Rotas do portal | Qualquer app em manifesto v2 pode declarar `runtime.portal_urls` e `runtime.portal_api_urls`, montando `/portal/<org>/apps/<label>/` e `/api/v1/portal/<org>/apps/<label>/` para pessoas externas com piso `PORTAL_CORE_MINIMUM` ([portal](portal.md#superfície-533)) |
| Rotas do usuário | Exclusivo de apps first-party: `runtime.user_urls` monta rotas globais da pessoa em `/me/apps/<label>/` com login obrigatório, sem cache e namespace `app_name` próprio (distinto do `app_name` organizacional). Sem organização na URL, cada view percorre as organizações do ator uma transação por vez (`for_each_organization`), ignorando onde a app não está ativa |
| Ciclo de vida | Uma `bundled_app` segue o fluxo padrão ([#67](https://github.com/alaorneto/skeleton/issues/67)): nasce indisponível (`selected` sem concessões) e desativada, salvo as [ativas por padrão](#apps-first-party-ativas-por-padrão). Já uma **biblioteca** não possui disponibilidade nem ativação próprias: fica efetiva em uma organização enquanto houver ao menos uma app efetiva dependente dela (direta ou transitivamente) e fecha quando a última sai, preservando os dados. Não aparece no painel de apps da organização, pacotes, cobrança, limites ou travas; na plataforma aparece somente para leitura listando as apps consumidoras, e tentativas de configurar disponibilidade, concessão, limites, ativação ou parâmetros retornam `code="library"`. Suas telas de configuração e rotas de API valem enquanto estiver efetiva. Retirada com preservação de dados e reinstalação estão em [deployment](deployment.md#apps-first-party) |

#### Apps first-party ativas por padrão

Disponível desde 0.28.0 ([#1327](https://github.com/alaorneto/skeleton/issues/1327)). Uma app first-party (`kind: "bundled_app"`) pode declarar `runtime.activation: "default_on"` (o padrão é `"manual"`) para vir ligada em toda organização, como a app de Suporte (`helpcenter`). O campo só é aceito em app first-party: em biblioteca, em app de terceiros ou com outro valor, a validação do manifesto o recusa, então nenhuma app de fora se ativa sozinha (o fechado por padrão de [#22](#default-fechado-e-upgrade-da-ativação-22) continua valendo para elas). Ela segue as mesmas linhas, regras e eventos de uma ativação feita à mão (`skeleton/system/default_apps.py`):

- **Disponibilidade.** Ao ser instalada (`sync_bundled_components`), a app nasce `all` em vez de `selected`. O job oferece a todas as organizações a app sobre a qual a plataforma nunca decidiu. Uma decisão da plataforma (`selected` e concessões) nunca é reescrita; numa instância em que a app já estava instalada antes, ela continua como a plataforma deixou.
- **Ativação.** Organização que nunca ligou nem desligou a app (sem linha em `AppInstallation`) a recebe ligada, pelo mesmo caminho das ativações da plataforma: trava da organização, disponibilidade, dependências e evento `app.enabled`. O administrador a desliga pela tela de apps como qualquer outra; a linha desligada é a escolha da organização e nunca é religada.
- **Quando.** Uma organização nova, na transação da criação (gancho `organization_created`); as que já existem, pelo job global de hora em hora [`system.default_apps`](jobs.md#jobs-periódicos), uma transação por organização.

O núcleo nunca importa `skeleton.contrib` (garantido em CI por `tests/unit/test_bundled_apps.py`), e a suíte do núcleo roda sem nenhuma app first-party instalada.

**Depender de uma app first-party.** Declare a first-party em `dependencies` pelo `app_id` com uma faixa compatível com a versão do core (pois ela acompanha sempre a versão do core): `"dependencies": {"org.skeleton.calendar": ">=0.45.0,<0.46.0"}`. Bibliotecas sempre satisfazem a dependência por serem instaladas junto com a app; já `bundled_app` exige presença em `SKELETON_BUNDLED_APPS`. O mapa `nome → app_id` é fixo em `skeleton/conf/bundled.py` (`BUNDLED_APP_IDS`). A organização ativa apenas a sua app — a biblioteca acompanha automaticamente. Startup (`load_deployment_inventory`), plano do agente e `package doctor --bundled-app` produzem os mesmos diagnósticos (`missing_dependency` se ausente; `incompatible_dependency_version` se fora da faixa). Nenhuma app de terceiro pode reutilizar o `app_id` de uma first-party instalada (`identity_collision`), e apps first-party entram em `INSTALLED_APPS` antes das apps gerenciadas.

**Calendário gerenciado por uma app.** Uma app que cria calendários na biblioteca de calendário mantendo o controle de acesso por regras próprias (por exemplo, espelhando equipe de atendimento) informa seu label em `CalendarService.create_shared_calendar(..., source_app="<label>", source_path="apps/<label>/...")`. O calendário torna-se **gerenciado**: renomeação, compartilhamento e exclusão pela API de serviços do calendário ou pelo gateway são recusados (`Conflict("managed_calendar")`) — apenas a app dona o altera, e a notificação de um evento gerenciado leva à página de origem enquanto a app dona estiver efetiva. Calendários preexistentes podem ser assumidos de forma idempotente com `claim_calendar(..., source_app="<label>", expected_revision=...)` sem migration de dados na app (calendários de outra app retornam `Conflict("managed_calendar")`). Para que a pessoa baixe um calendário ou o assine num cliente de calendário, a app usa `export_calendar` (texto iCalendar) e `issue_calendar_link` (endereço do feed, mostrado uma vez) na sua própria tela; renomear, compartilhar e excluir calendários não gerenciados usam `rename_calendar`, `calendar_sharing`/`set_calendar_sharing` e `delete_calendar`. `calendar_links` está depreciado ([API de serviços do calendário](../skeleton/contrib/calendar/docs/service-api.md)).

#### Depender do livro contábil (`org.skeleton.ledger`)

O livro contábil é a biblioteca first-party de partidas dobradas (livros, plano de contas, lançamentos selados, títulos a pagar e receber, baixas, recorrências e relatórios). Apps que movimentam valores financeiros lançam nele pelos seus próprios registros, sem tocar diretamente nas tabelas do livro. A referência completa está em `skeleton/contrib/ledger/docs/service-api.md`.

1. **Manifesto.** Declare a dependência — o livro contábil é instalado automaticamente com a app, inclusive no CI de repositório próprio com `SKELETON_DEV_APPS`:

   ```json
   "dependencies": {"org.skeleton.ledger": ">=0.45.0,<0.46.0"}
   ```

2. **Registro em `ready()`.** Chaves de conta e regras de lançamento são declaradas em código com o prefixo `<app_label>.`; cada organização mapeia as chaves às contas de seu plano. A regra informa a tabela de origem e a ação exigida no registro (validada por `E041`), aceitando tabelas expostas ou [tabelas derivadas](access-control.md#tabelas-derivadas) (como linhas de um documento, autorizadas pela âncora com a ação mapeada):

   ```python
   from skeleton.contrib.ledger.service_api import (
       AccountKey,
       Key,
       Param,
       PostingRule,
       RuleLine,
       register_account_key,
       register_posting_rule,
   )

   register_account_key(AccountKey(code="acme_services.revenue", label="Receita de atendimentos", kind="revenue"))
   register_posting_rule(
       PostingRule(
           code="acme_services.service_paid",
           label="Atendimento pago",
           source_table_key="acme_services.appointment",
           source_action="update",
           lines=(
               RuleLine(side="debit", account=Param("payment_account"), amount="total"),
               RuleLine(side="credit", account=Key("acme_services.revenue"), amount="total"),
           ),
       )
   )
   ```

3. **Chamadas.** O ator vem do contexto; quando há origem, a autorização decorre do registro de origem, não do livro. Valores monetários são sempre inteiros na menor unidade da moeda (`skeleton.common.money`):

   ```python
   from skeleton.contrib.ledger.service_api import LedgerService

   ledger = LedgerService()
   title = ledger.create_title(
       actor=actor,
       direction="receivable",
       amount=15000,
       due_date=day,
       description="Atendimento 42",
       category_key="acme_services.revenue",
       idempotency_key=f"appointment:{appointment.pk}",
       source_table="acme_services.appointment",
       source_id=appointment.pk,
       counterparty_name=client_name,
   )
   ledger.settle_title(
       actor=actor,
       title_id=title.sysid,
       amount=15000,
       date=day,
       payment_account_id=cash_account,
       method="pix",
       expected_revision=title.revision,
       idempotency_key=f"appointment:{appointment.pk}:paid",
   )
   # Ou um lançamento direto pela regra:
   ledger.post(
       actor=actor,
       rule="acme_services.service_paid",
       amounts={"total": 15000},
       date=day,
       description="Atendimento 42",
       source_id=appointment.pk,
       accounts={"payment_account": cash_account},
       idempotency_key=f"appointment:{appointment.pk}:posted",
   )
   ```

   O livro participa da mesma transação do chamador: se a gravação da app falhar, o lançamento é desfeito junto. Correções são sempre feitas via `reverse`, nunca editando lançamentos selados.

4. **Testes mínimos.** Com `skeleton.contrib.ledger.testing` (`enable_ledger`, `prepare_book`, `account_id`), em PostgreSQL sob a role runtime: comprove que o ator autorizado na origem lança e consulta em `entries_for_source`; que o ator sem permissão é recusado; que repetir `idempotency_key` não duplica; que a organização B nada enxerga de A; e que o livro desativado gera `Unavailable`. Veja o cenário de referência em `tests/contrib/ledger/test_scenario.py`.

### Carregar uma app em desenvolvimento (`SKELETON_DEV_APPS`)

Uma app mantida em repositório Git próprio (veja [Desenvolver uma app em repositório próprio](#desenvolver-uma-app-em-repositório-próprio)) pode ser carregada em desenvolvimento sem editar arquivos versionados: basta listar os diretórios de checkout separados por vírgula em `SKELETON_DEV_APPS`:

```sh
export SKELETON_DEV_APPS=/home/dev/src/acme_clientes
python manage.py check
python manage.py makemigrations acme_clientes   # grava em /home/dev/src/acme_clientes/migrations/
```

| Regra | Comportamento |
|---|---|
| Perfis | Aceita apenas nos perfis de desenvolvimento e teste. Perfis de produção, migração, build e setup interrompem o startup com `ImproperlyConfigured` se não estiver vazia: em produção, apps entram apenas por pacote assinado |
| Checkout | O diretório é o próprio pacote da app, com `manifest.json` na raiz, e seu nome deve coincidir com `package_name` no manifesto (clone o repositório em um diretório com esse nome) |
| Manifesto | Validado como qualquer app (`kind: "app"`); labels `skeleton_*`/`sk_*` e `AppConfig` em `skeleton.` são recusados |
| Import | Importada como `applications.<pacote>` (mesmo namespace de um release) por um *finder* dedicado a esse módulo, sem alterar `sys.path` — diretórios vizinhos não ficam importáveis e o núcleo nunca é sombreado |
| Colisão | Qualquer pacote `applications.<pacote>` já importável de outro local (como cópia em `applications/`) ou duplicado entre checkouts é recusado |

Todas as recusas levantam `ImproperlyConfigured` citando o caminho do checkout. Apps de `SKELETON_DEV_APPS` entram em `INSTALLED_APPS` depois das first-party e antes de `PROJECT_APPS`. Para rodar a suíte de uma app sem o pacote `config` de um projeto hospedeiro, utilize `skeleton.testing.host` ([testing](testing.md#projeto-hospedeiro-para-apps-em-repositório-próprio)).

### Documentação obrigatória por app

`documentation_root` aponta para um diretório versionado contendo `spec.md` (`## Contract`, `## Acceptance`) e `adr.md` (`## Context`, `## Decision`, `## Consequences`). Documente persistência, autorização, ativação e configuração, endpoints, sensibilidade, concorrência e critérios de aceite observáveis na spec, e decisões e tradeoffs no ADR. Os checks recusam documentação incompleta (veja `examples/notes/docs/`).

O mesmo diretório deve incluir `service-api.md` com a referência completa da API de serviços da app (serviços, métodos com Autorização, Erros e Efeitos, DTOs, eventos e histórico de versões; modelo no skill `service-api`). O check `E012` exige o arquivo com as seções `## Serviços`, `## DTOs` e `## Histórico de versões` em toda app com `runtime.service_api`, exigência repetida por `package build` e `package doctor`. A tela `/platform/apps/<app_label>/documentation/` renderiza o documento quando presente.

### Diagnosticar antes de empacotar

`package doctor` inspeciona o código-fonte de uma app e aponta todos os problemas que o build, a instalação ou os checks encontrariam — sem importar código, gerar artefatos nem gravar arquivos. Funciona com ou sem Django:

```sh
.venv/bin/python -m skeleton.system.packages doctor applications/tasks
.venv/bin/python manage.py package doctor applications/tasks \
  --inventory /private/target/inventory.json \
  --catalog /private/index.json --trust-store /private/trusted-publishers.json
```

Sem opções extras, valida manifesto, arquivos proibidos pelo build, `apps.py`, seções obrigatórias de `spec.md` e `adr.md` e `migrations.leaves` contra os arquivos em `migrations/`. Com `--inventory`, resolve dependências contra o ambiente alvo; com `--catalog`, sugere releases compatíveis para dependências faltantes. A saída é JSON (`ok` e lista `problems` com `code` e `message`), retornando código de saída 1 em caso de erro.

O cálculo das folhas lê `dependencies` de cada migration como literal. Se alguma migration calcular dependências dinamicamente em código, o `doctor` reporta `migration_leaves_unverified` e o `build` não consegue conferir automaticamente (exigindo conferência manual); quando determináveis e divergentes do manifesto, o `build` recusa gerar o pacote.

### Publicar apps e releases assinados

Publicar gera um artefato `.skapp` verificável — etapa distinta de instalá-lo ou aprová-lo para produção. O fluxo abrange gerar chaves do publicador, criar e validar o manifesto, construir o pacote e conferir integridade e procedência. Cada operador mantém seu próprio trust store de publicadores confiáveis: o SHA-256 prova que os bytes não foram alterados, enquanto a assinatura comprova que uma chave confiável aprovou aquele manifesto.

Os comandos funcionam tanto via `manage.py package` quanto de forma independente (sem Django configurado) por `.venv/bin/python -m skeleton.system.packages`. O agente de deployment aplica as mesmas funções puras de validação e nunca importa código de um upload antes de verificar assinatura, inventário e hashes. Assinatura prova procedência, **não** cria sandbox para Python ou migrations: aprove somente publicadores autorizados a rodar código privilegiado.

Defina `name = __package__` no `AppConfig` para que a app funcione tanto no checkout local quanto no namespace gerenciado `applications.<package_name>`. No manifesto JSON, `app_config` e módulos de runtime usam sempre o caminho gerenciado (`applications.tasks.apps.TasksConfig`, `applications.tasks.urls`); o loader adapta ao `AppConfig` local e valida a identidade. Coloque templates em `templates/<app_label>/` e arquivos estáticos em `static/<app_label>/`. Sob a política de conteúdo de mesma origem, evite `<script>` inline, atributos `style=` e handlers `on*=` ([Content-Security-Policy](deployment.md#content-security-policy)). Projetos que sobrescreverem `FILE_UPLOAD_HANDLERS` devem manter `skeleton.common.uploads.BoundedUploadHandler` em primeiro lugar para respeitar `SKELETON_UPLOAD_MAX_BYTES`. Views decoradas com `tenant_page` herdam `Cache-Control: no-store, private` (páginas que precisem de cache no navegador não devem usar esse decorador). Apps nunca gravam em `config`, settings ou arquivos de outra app e preservam todas as migrations históricas.

```sh
# Chaves ficam FORA da app e do Git; a privada é criada com modo 0600.
.venv/bin/python -m skeleton.system.packages keygen \
  --private-key /private/publisher.pem --public-key /private/publisher.pub.pem
.venv/bin/python manage.py package init \
  --output applications/tasks/manifest.json --app-id com.example.tasks \
  --app-label project_tasks --package-name tasks --publisher example-publisher \
  --app-config-class TasksConfig --version 0.1.0
# Edite o JSON canônico: nome/descrição, compatibilidade, runtime e folhas de migrations.
.venv/bin/python manage.py package validate-manifest applications/tasks/manifest.json
.venv/bin/python manage.py package build \
  --app-root applications/tasks --manifest applications/tasks/manifest.json \
  --output /private/artifacts/tasks-0.1.0.skapp --private-key /private/publisher.pem
.venv/bin/python manage.py package validate /private/artifacts/tasks-0.1.0.skapp \
  --trust-store /private/trusted-publishers.json
.venv/bin/python manage.py package inspect /private/artifacts/tasks-0.1.0.skapp \
  --trust-store /private/trusted-publishers.json
.venv/bin/python manage.py package versions --manifest applications/tasks/manifest.json
```

**Empacotar a partir de uma revisão Git.** Em apps mantidas em repositório próprio, passar `--git-ref <revisão>` faz `build` e `doctor` operarem sobre a árvore commitada exportada via `git archive`, em vez do diretório de trabalho:

```sh
.venv/bin/python -m skeleton.system.packages doctor ../acme_clientes --git-ref HEAD
.venv/bin/python -m skeleton.system.packages build --app-root ../acme_clientes --git-ref v1.2.0   --output /private/artifacts/acme_clientes-1.2.0.skapp --private-key /private/publisher.pem
```

- **Somente o que está commitado entra no `.skapp`:** alterações locais não commitadas ou arquivos não rastreados são ignorados.
- **`export-ignore` define exclusões:** marque arquivos auxiliares do repositório (`.gitattributes`, `.gitignore`, `.github/`, `pyproject.toml`, `README.md`) com `export-ignore` em `.gitattributes`. Dotfiles commitados sem essa marca são recusados como `private_file` (detectado por `doctor --git-ref HEAD` no CI). Sem `--git-ref`, todo dotfile continua sendo `private_file`.
- O manifesto é lido da árvore exportada (`manifest.json` na raiz ou `--manifest` dentro de `--app-root`). A saída inclui o hash completo `commit`, sem gravá-lo no manifesto (esquema fechado).
- `--app-root` também aceita subdiretórios do repositório (como `applications/tasks`), exportando apenas aquela subárvore.
- A revisão aceita apenas letras, dígitos e `. _ / @ -`, sem hífen inicial; `git` é executado sem shell, e a extração via `tarfile` com filtro `data` em diretório temporário privado bloqueia symlinks, hard links, arquivos especiais e travessia de caminho. Ausência de `git`, diretório fora de repositório e revisão inexistente produzem erros de pacote sem traceback.

Apps são publicadas como pacotes de componente (`kind: "app"`) contendo seus wheels em `python_dependencies`. Pacotes de release (`kind: "release"`, veja [Pacote de release](deployment.md#pacote-de-release)) são exclusivos do core, reunindo o pacote do core, lock, wheels por alvo e o wheel do agente.

O **trust store** é um JSON mantido pelo operador mapeando `publisher` para sua chave pública, como `{"example-publisher": "/private/publisher.pub.pem"}`. Valores aceitam PEM literal, caminho de arquivo PEM (relativo ao arquivo de configuração no CLI) ou `{"public_key": "/private/publisher.pub.pem", "publisher": "example-publisher"}`; a API também aceita instâncias de `Ed25519PublicKey`. Chaves privadas ficam restritas a quem publica, e chaves públicas embarcadas no pacote nunca são tratadas como âncora de confiança. Revogar ou rotacionar chaves exige atualizar explicitamente esse arquivo privado. `inspect` sem trust store sempre reporta `"trusted": false`, mesmo com hashes íntegros.

`package build` gera o inventário completo (excluindo apenas o manifesto e caches/artefatos de build conhecidos) e bloqueia symlinks, segredos, chaves privadas, arquivo de saída dentro da app, namespaces reservados, documentação incompleta e dependências fora do inventário. O `.skapp` (ZIP) contém exatamente `manifest.json`, `manifest.sig`, `app/` e wheels opcionais, com assinatura Ed25519 sobre os bytes canônicos do manifesto e SHA-256 e tamanhos sobre todos os payloads. A validação recusa entradas extras ou duplicadas, colisões normalizadas, path traversal, links, dispositivos, conflitos arquivo/diretório e excessos de limite (512 MiB comprimido, 1 GiB expandido, 256 MiB por arquivo, 4 096 membros e razão de expansão 256:1).

Dependências Python são declaradas em `python_dependencies` como `{"name": "distribution", "version": "1.2.3", "wheel": "wheels/distribution-1.2.3-py3-none-any.whl", "sha256": "<SHA256>", "marker": "python_version >= '3.12'"}` (`marker` opcional) e anexadas com `build --wheel /private/wheelhouse/distribution-1.2.3-py3-none-any.whl`. Cada pacote fixa **no máximo um wheel por distribuição** (pacotes são construídos por alvo; múltiplos wheels da mesma distribuição com marcadores PEP 508 disjuntos ficam intencionalmente fora do escopo). O build recalcula o SHA-256, valida `METADATA` (com normalização PEP 503) e namespace de cada wheel e recusa sdists, diretórios `.data` (exceto páginas de manual em `<distribuição>-<versão>.data/data/share/man/man<N>/`, que nada executa) e arquivos que invadam `core`, `config` ou `applications`. Na instalação, o ambiente novo instala os wheels pelo lock aprovado — nunca dentro do diretório da app. Incluir um wheel (`.whl`) fixa os bytes da distribuição para instalação offline, sem dispensar a revisão de segurança do código de terceiros.

Versões de componentes seguem `major.minor.patch`, enquanto distribuições Python e markers seguem PEP 440 (incluindo versões de duas partes como `8.2` ou `python_version="3.14"`). O wheelhouse completo do ambiente possui teto agregado separado de 65 536 membros e 1 GiB expandido. Apps `project-local` permanecem em `PROJECT_APPS`, precisam bater exatamente com manifesto e caminho do inventário no startup (falha fechada) e nunca são sobrescritas por pacotes de mesmo nome.

Extração offline exige um diretório destino novo e vazio: `package extract ARTIFACT --trust-store TRUST --destination /staging/applications/tasks --wheels-destination /staging/app-wheels`. Não faz merge nem sobrescrita e revalida o artefato antes da cópia. `extract_package(verified, destination, wheels_destination=...)` devolve os caminhos criados e grava o contrato canônico e a assinatura como metadados do instalador. Artefatos do core contêm apenas wheels e usam `destination=None` (omita `--destination` no CLI); o wheel do core só pode conter `skeleton/` e seu `.dist-info`, nunca sobrescrevendo arquivos do projeto derivado.

```sh
# Reassinar app/core existente: inspeção completa antes da nova assinatura,
# output novo obrigatório; aprovação da procedência é decisão do operador.
.venv/bin/python manage.py package sign /private/artifacts/tasks-0.1.0.skapp \
  --output /private/artifacts/tasks-approved.skapp --private-key /private/publisher.pem
# Publicação estática; geração monotônica e expiração são obrigatórias.
.venv/bin/python manage.py package index /private/artifacts/tasks-approved.skapp \
  --output /private/index.json --private-key /private/publisher.pem \
  --trust-store /private/trusted-publishers.json --publisher example-publisher \
  --generation 1 --expires-at 2027-01-01T00:00:00Z --channel stable \
  --artifact-base https://releases.example.test/apps/
.venv/bin/python manage.py package validate-index /private/index.json \
  --trust-store /private/trusted-publishers.json --minimum-generation 1 --channel stable
```

**Índice acumulado.** `package index` aceita também pacotes de release (gerando a entrada `kind: "core"` com digest e assinatura do release e compatibilidade e migrations do core embutido). A opção `--previous <índice anterior>` acumula releases já publicados: preserva entradas anteriores, acrescenta as novas e substitui entradas com a mesma chave (`component_id`, versão e canal). O índice anterior deve ter assinatura válida do mesmo `--publisher` e geração estritamente menor que `--generation` (pode estar expirado durante a publicação via `validate_catalog(..., allow_expired=True)`, mas o agente continua recusando índices vencidos). Passar `--previous` sem novos artefatos apenas renova geração e validade. Com `--artifact-base v0.6.0`, o campo `artifact` de cada entrada vira `v0.6.0/<arquivo>`.

```sh
.venv/bin/python manage.py package index /private/artifacts/skeleton-release-0.6.1.skapp \
  --previous /private/index/skeleton-index.json --artifact-base v0.6.1 \
  --output /private/index/skeleton-index-new.json --private-key /private/publisher.pem \
  --trust-store /private/trusted-publishers.json --publisher example-publisher \
  --generation 12 --expires-at 2027-01-31T00:00:00Z
```

#### Suítes de apps

Um produto distribuído como várias apps é publicado como uma [suíte](concepts.md#suíte-de-apps): além de um `.skapp` por app, a suíte tem o seu próprio pacote assinado, o **`.sksuite`**, e entra no índice como componente, para que o operador a instale de uma vez ("Instalar a suíte completa" em [Atualizações de aplicativos](updates.md#apps)). O manifesto da suíte é o `suite.json` da raiz do repositório ([o manifesto da suíte](#o-manifesto-da-suíte)); `skeleton_startsuite` o gera e `package suite-doctor` o confere ([criar uma suíte](#criar-uma-suíte-de-apps)).

```sh
python -m skeleton.system.packages build-suite acme --git-ref v1.4.0 --output-dir dist \
  --private-key /private/publisher.pem
python -m skeleton.system.packages index dist/*.skapp dist/*.sksuite \
  --previous previous/skeleton-index.json --artifact-base v1.4.0 \
  --output dist/skeleton-index.json --private-key /private/publisher.pem \
  --trust-store /private/trusted-publishers.json --publisher example-publisher \
  --generation 13 --expires-at 2027-01-31T00:00:00Z
```

- **`build-suite`** gera, a partir do commit de `--git-ref`, um `.skapp` de cada membro (`<app_id>-<versão>.skapp`) e o `.sksuite` (`<suite_id>-<versão>.sksuite`) em `--output-dir`, fora da raiz da suíte. Ele recusa, sem gravar nada, uma árvore com mudanças não commitadas em arquivos rastreados, uma suíte que o `suite-doctor` reprova no commit e uma saída que já existe. Um membro com `python_dependencies` recebe os wheels por `--wheel <app_id>=<caminho>`.
- **O `.sksuite`** é um zip como o `.skapp`: `manifest.json` em JSON canônico, `manifest.sig` (Ed25519 do publicador) e os arquivos que o manifesto inventaria, que são só a documentação (`documentation_root`) e o ícone da suíte. Ele não embute os pacotes das apps: fixa cada membro pelo SHA-256 do `.skapp`, então a assinatura da suíte cobre exatamente os membros publicados, dentro ou fora de um índice (envio manual, inventário, auditoria). O manifesto é `{"suite_package_format": 1, "kind": "suite", "suite_id", "version", "publisher", "suite": <o suite.json>, "members": [{"app_id", "version", "sha256", "size", "optional"}], "files": [...], "build": "<commit>"}`. `package inspect <arquivo.sksuite>` mostra o conteúdo (com `--trust-store`, confere a assinatura).
- **A entrada da suíte no índice** fica em `suites`: `{"suite_id", "kind": "suite", "version", "channel", "name", "description", "notes", "compatibility": {"skeleton", "python"}, "artifact", "digest", "signature", "publisher", "dependencies", "conflicts", "members": {"<app_id>": {"version", "digest", "optional"}}}`. Todo membro precisa ser uma entrada `kind: "app"` do mesmo índice, no mesmo canal, na versão da suíte, com o mesmo publicador e o digest que a suíte fixa; ao menos um membro é obrigatório.
- Limites: até 64 membros por suíte e 256 suítes por índice; `suite_id` segue o formato dos IDs de componente e não pode repetir um `component_id` do índice.
- `--previous` preserva as suítes já publicadas; um `.sksuite` novo com a mesma identidade (`suite_id`, versão e canal) substitui a anterior.
- **Formato 4 e piso do agente.** Um índice com `.sksuite` sai com `catalog_version: 4`; sem suíte, continua no formato 2. O formato 3 (suítes declaradas no índice sem pacote próprio, #1088) continua legível e é mantido por `--previous`, mas não é mais gerado nem misturado a uma suíte assinada. Agentes que não conhecem o formato 4 recusam o índice e marcam a fonte como indisponível (`catalogue_verification_failed`): só passe a publicar suítes assinadas quando as instâncias que leem a fonte estiverem com o agente `0.21.0` ou mais novo.

**Do formato 3 ao 4.** Um publicador que já tem suítes no formato 3 faz a primeira publicação de uma suíte assinada com `--drop-legacy-suites`, uma única vez:

```bash
python -m skeleton.system.packages index dist/*.skapp dist/*.sksuite \
  --previous previous/skeleton-index.json --drop-legacy-suites --artifact-base v1.4.0 \
  --output skeleton-index.json --private-key /caminho/da/chave/privada.pem \
  --trust-store trust.json --publisher acme --expires-at 2027-06-30T00:00:00Z --generation 9
python -m skeleton.system.packages validate-index --trust-store trust.json skeleton-index.json
```

A opção só **descarta** do índice anterior as suítes sem `.sksuite` e lista cada uma em `dropped_suites` (`suite_id`, versão e canal) na saída. Ela nunca reescreve uma entrada: os pacotes das versões antigas continuam no índice como apps, com os mesmos digests, e só a instalação "como suíte" delas sai. O índice anterior continua conferido como sempre (assinatura e publicador, em todos os canais), e a geração precisa crescer. Recompilar as versões antigas com `build-suite` não serve: os manifestos delas não declaram `suite`, e o pacote novo teria outro digest. Sem a opção, `index` recusa misturar as duas formas e a mensagem aponta para ela. Nas publicações seguintes, o índice anterior já está no formato 4 e a opção não é mais necessária.

**Verificação no agente.** Ao preparar a instalação de uma suíte assinada, o agente baixa o `.sksuite` antes de qualquer membro e confere o digest do índice, a assinatura e o publicador (`suite_signature_invalid`, `publisher_not_approved`), e que os membros fixados são exatamente os do índice, com os mesmos digests (`suite_member_set_mismatch`, `suite_member_missing`, `suite_member_digest_mismatch`). Cada pacote de membro baixado depois precisa ter o digest fixado e declarar a suíte e a versão dela (`suite_member_digest_mismatch`, `suite_member_not_declared`, `suite_member_version_mismatch`; um pacote que não é membro, `suite_member_extra`). Um digest divergente do índice segue o [aceite do administrador](updates.md#digest-diferente-do-índice-1139), também para o `.sksuite`.

O [guia de atualização](updates.md#apps) explica como publicar o índice de uma app em um repositório do GitHub e configurá-lo nas instâncias. Como boa prática, declare `migrations.from_versions` seguindo a política do core (linha atual e linha anterior, como `>=1.4.0,<=1.5.2` para `1.5.2` após a linha `1.4`); em apps, o agente respeita exatamente o `from_versions` do publicador sem forçar parada em cada linha.

O índice tem o formato `{catalog: {...}, signature: "<base64>"}`, assinado sobre o JSON canônico do corpo, com entradas contendo componente, tipo, versão, canal, compatibilidade, caminho HTTPS ou relativo do artefato, SHA-256 do ZIP, assinatura do manifesto, publicador, notas e migrations. O formato 2 (`catalog_version: 2`, gerado por `package index`) acrescenta `dependencies` e `conflicts` para que a prévia sugira dependências; o formato 3 acrescentou `suites` sem pacote próprio e continua legível, e o formato 4 traz cada suíte como componente com o seu `.sksuite` assinado ([suítes de apps](#suítes-de-apps)); índices no formato 1 continuam válidos e, em ambos, o manifesto dentro do artefato baixado é a autoridade final. Índices expirados, adulterados ou com geração inferior à última confirmada são rejeitados; canais seguem allowlist do operador e o agente consulta apenas fontes previamente autorizadas. `package versions` diferencia distribuições instaladas de checkouts (`origin: source`) e manifestos locais (`project-local`); um JSON isolado nunca comprova release instalado.

Para testar a publicação com o exemplo Notes, rode `package build --app-root examples/notes --manifest examples/notes/manifest.json --output /private/notes.skapp --private-key /private/publisher.pem` e cadastre o publicador `skeleton-examples` no trust store. Ativação e configuração organizacionais continuam independentes da instalação global.

## Registrar um cliente nativo

Um projeto derivado com aplicativo desktop (nativo) realiza dois registros operacionais no servidor, sem alterar código do núcleo:

1. **Login e API.** Configure a chave do provedor OIDC e cadastre o cliente com `python manage.py native_client register --client-id acme-desktop --name "Acme Desktop" --redirect-uri http://127.0.0.1/callback` ([provedor OIDC](authentication-sso.md#provedor-oidc-para-clientes-nativos-603)). O aplicativo descobre o servidor em `GET /api/v1/server/`, autentica pelo navegador do sistema com PKCE e acessa `/api/v1/` com o access token ([API](api.md#access-tokens-oidc-de-clientes-nativos)). Para restringir o cliente a tabelas específicas, passe `--scope`.
2. **Atualizações.** Publique cada versão como GitHub Release com feed Velopack, pacotes e envelope assinado, declarando o cliente em `SKELETON_NATIVE_CLIENTS_CONFIG` ([clientes nativos](updates.md#clientes-nativos-606)).

Lembre-se de declarar `token_methods` nas views das apps consumidas pelo aplicativo nativo; sem isso, tokens recebem 403 `token_not_allowed`.

## Desenvolver uma app em repositório próprio

Apps de negócio podem viver em repositórios Git independentes, fora de qualquer projeto derivado. Nesse modelo, o repositório **é** o pacote Python da app e nunca contém cópia do núcleo — fornecido pelo wheel de uma release ou por um checkout do Skeleton ao lado.

```text
acme_clientes/            <- checkout; o nome do diretório é o nome do pacote
  .gitattributes          <- export-ignore do que não vai no pacote
  .gitignore
  .github/workflows/ci.yml
  pyproject.toml          <- só configuração de pytest/ruff (export-ignore)
  README.md               <- (export-ignore)
  manifest.json
  __init__.py  apps.py  models.py  service_api.py  views.py  urls.py  api_urls.py
  migrations/  templates/  docs/  tests/
```

| Passo | Como |
|---|---|
| Criar | `python manage.py skeleton_startapp acme_clientes --standalone --directory ../ --app-id com.example.clientes --publisher example-publisher` gera a estrutura ([Começar uma app](#começar-uma-app-com-skeleton_startapp)); depois execute `git init`, `git add -A` e `git commit` |
| Carregar no desenvolvimento | Defina `SKELETON_DEV_APPS=/caminho/acme_clientes` em um projeto Skeleton e rode `makemigrations`, `record_infrastructure --write`, `migrate` e `runserver` normalmente ([Carregar uma app em desenvolvimento](#carregar-uma-app-em-desenvolvimento-skeleton_dev_apps)); válido apenas nos perfis de desenvolvimento e teste |
| Testar sem projeto | Use `DJANGO_SETTINGS_MODULE=skeleton.testing.host.settings` (projeto hospedeiro do wheel) com o plugin de pytest configurado no `pyproject.toml` gerado ([testing](testing.md#projeto-hospedeiro-para-apps-em-repositório-próprio)) |
| Banco de teste | `python -m skeleton.testing.database provision --database <nome>_skeleton_test [--workers N]`, a partir do SQL distribuído no wheel ([em paralelo](testing.md#fixture-distribuída-em-paralelo-e-com-template)) |
| Diagnosticar e empacotar | Rode `package doctor --git-ref HEAD` no CI e `package build --git-ref <tag>` na publicação: somente arquivos commitados e sem `export-ignore` entram no `.skapp` ([Publicar](#publicar-apps-e-releases-assinados)) |

**Fixar a versão do núcleo no CI da app.** Cada release do núcleo publica `django_skeleton-<versão>-py3-none-any.whl` e o wheel da biblioteca de protocolo de que ele depende, `skeleton_protocol-<versão do agente>-py3-none-any.whl` (a versão que o núcleo fixa em `skeleton-protocol==`, não a do núcleo), como assets, com SHA-256 no corpo da release e em `SHA256SUMS` ([workflow](workflow.md#artefatos-de-cada-release-496)). O `ci.yml` gerado lê `SKELETON_VERSION` e roda o script `install-core.sh`, gerado em `.github/` do repositório da app: ele baixa o `SHA256SUMS` de `https://github.com/<repositório do núcleo>/releases/download/v<versão>/` (repositório público, sem token), pega o wheel do núcleo e o único `skeleton_protocol-*.whl` listado, confere os dois com `sha256sum --check --strict` e só então instala; um checksum divergente, um wheel ausente ou dois wheels do protocolo param o CI. Atualize `SKELETON_VERSION` em uma mudança dedicada da app acompanhada do ajuste em `compatibility.skeleton`. Repositórios gerados antes da 0.22.0 montam o nome do wheel do protocolo com `SKELETON_VERSION` e falham com 404 a partir da 0.21.0: gere uma app nova com `skeleton_startapp --standalone` (ou uma suíte com `skeleton_startsuite`) e copie para o repositório o `install-core.sh` de `.github/` e o passo "Instalar o núcleo da release" do `ci.yml`.

**Depender de uma app first-party.** Declare o `app_id` em `dependencies` (por exemplo `"org.skeleton.calendar": ">=0.45.0,<0.46.0"`, veja [Apps first-party](#apps-first-party-do-núcleo-skeletoncontrib)) e habilite a app no CI via `SKELETON_BUNDLED_APPS` no `env` do job (como `SKELETON_BUNDLED_APPS: calendar`); sem ela instalada, o startup recusa a dependência. Importe apenas o `service_api` dela.

**`AGENTS.md` da app.** Instruções específicas da app para agentes ficam em um `AGENTS.md` na raiz do repositório, referenciando o `AGENTS.md` do núcleo na versão de `compatibility.skeleton` sem repetir regras gerais ([contrato](../AGENTS.md#contrato-de-agentes-em-apps-e-projetos-derivados)). Como o gerador não cria esse arquivo, ao adicioná-lo inclua `AGENTS.md export-ignore` em `.gitattributes`.

**Limites.** Nunca versione cópias do núcleo nem arquivos de `config/` no repositório da app; nunca defina `SKELETON_DEV_APPS` em produção (onde apps entram somente via pacote assinado instalado pelo agente); mantenha a chave privada de assinatura fora do repositório (o job de publicação em `ci.yml` vem comentado justamente para o operador definir o armazenamento da chave).

## Criar uma suíte de apps

Uma [suíte](concepts.md#suíte-de-apps) reúne as apps de um produto num repositório, todas na mesma versão, publicadas num índice que as declara juntas e instaladas pela plataforma num único plano. Crie uma suíte quando as apps mudam juntas e não fazem sentido em versões desencontradas; uma app que evolui sozinha ou que serve a mais de um produto fica melhor no [próprio repositório](#desenvolver-uma-app-em-repositório-próprio), como dependência.

### Gerar a suíte

```bash
python manage.py skeleton_startsuite acme --suite-id com.example.acme --publisher example-publisher \
  --app acme_clientes --app acme_atendimento=com.example.atendimento --optional-app acme_relatorios \
  --display-name "Acme" --description "Apps base da Acme." --directory ..
```

| Opção | Uso |
|---|---|
| `acme` (posicional) | Diretório do repositório, criado dentro de `--directory` (padrão: o diretório atual). |
| `--suite-id` | Identificador estável da suíte (`suite_id`), no formato dos IDs de componente; não pode ser o `app_id` de uma app membro. |
| `--publisher` | Publicador da suíte e de todas as apps membros. |
| `--app` | Uma app membro **obrigatória**, repetível: o label, ou `label=app_id`. Sem `app_id`, ele é `<suite-id>.<label>` com `_` trocado por `-`. Ao menos uma. |
| `--optional-app` | Uma app membro **opcional**, no mesmo formato de `--app`, repetível. Até 64 apps somando as duas listas. |
| `--display-name`, `--description` | Nome e descrição que o operador vê em "Atualizações de aplicativos" (o nome padrão é o diretório). |
| `--suite-version` | Versão inicial da suíte e de todas as apps (padrão `0.1.0`). |

O gerador valida tudo antes de escrever (labels e IDs repetidos ou reservados, versão, nomes), recusa um diretório existente e nunca edita settings. Ele cria:

```text
acme/
  suite.json          <- o manifesto da suíte (abaixo)
  icon.svg            <- ícone da suíte, SVG de traço como os ícones de menu das apps
  docs/README.md      <- documentação da suíte (documentation_root)
  AGENTS.md           <- link para o AGENTS.md do núcleo + regras da suíte
  README.md           <- desenvolvimento, testes, versão e publicação
  .gitattributes      <- export-ignore dos arquivos do repositório e de todo AGENTS.md
  .gitignore
  pyproject.toml      <- pytest com o projeto hospedeiro, sem testpaths (acha os testes de cada app); ruff
  .github/workflows/ci.yml
  acme_clientes/      <- uma app, gerada pelos mesmos modelos do skeleton_startapp, mais o seu AGENTS.md
  acme_atendimento/
  acme_relatorios/
```

Cada app é igual à de [`skeleton_startapp`](#começar-uma-app-com-skeleton_startapp), com o manifesto já na versão, no publicador e na faixa de compatibilidade da suíte e com `"suite": "<suite_id>"`, e ganha um `AGENTS.md` que aponta para o da raiz ([contrato de agentes](../AGENTS.md#contrato-de-agentes-em-apps-e-projetos-derivados)). O workflow descobre as apps pelos diretórios com `manifest.json`: carrega todas em `SKELETON_DEV_APPS`, roda `suite-doctor --git-ref HEAD`, `django check --fail-level WARNING` e os testes de todas; o job de publicação vem comentado, para o operador decidir onde guardar a chave.

### O manifesto da suíte

O `suite.json` é um formato fechado (campo desconhecido é recusado), com `kind: "suite"`:

```json
{
  "manifest_version": 1,
  "kind": "suite",
  "suite_id": "com.example.acme",
  "name": "Acme",
  "description": "Apps base da Acme.",
  "version": "1.4.0",
  "publisher": "example-publisher",
  "compatibility": {"skeleton": ">=0.21.0,<1.0.0", "python": ">=3.12,<3.15"},
  "members": {
    "required": ["com.example.acme.acme-clientes", "com.example.atendimento"],
    "optional": ["com.example.acme.acme-relatorios"]
  },
  "dependencies": {"com.example.crm": ">=2.0.0,<3.0.0"},
  "conflicts": {},
  "documentation_root": "docs",
  "icon": "icon.svg",
  "configuration": [
    {"name": "regiao", "type": "str", "default": "", "label": "Região", "managed_by": "organization"}
  ],
  "release_notes": "Primeira versão."
}
```

| Campo | Regra |
|---|---|
| `suite_id`, `name`, `description` | Identidade da suíte; `suite_id` não pode ser o `app_id` de um membro. |
| `version` | A versão da suíte. Todo membro repete a mesma versão no próprio manifesto. |
| `publisher` | O publicador da suíte; todo membro tem o mesmo. |
| `compatibility` | Faixas `skeleton` e `python` da suíte (a mínima de `skeleton` é a primeira versão do núcleo que conhece suítes, `0.21.0`). A faixa de cada membro precisa cobrir a da suíte. |
| `members` | `required` (ao menos um) e `optional`, por `app_id`, sem repetição e sem um membro nas duas listas; até 64 no total. Um obrigatório nunca depende de um opcional. |
| `dependencies`, `conflicts` | Outras suítes ou apps fora da suíte, por faixa de versão. O núcleo entra só em `compatibility.skeleton`. |
| `documentation_root` | Diretório da documentação da suíte. |
| `icon` | Opcional: um `.svg` da suíte, validado como os ícones de menu das apps em `icon_svg` ([manifest](#manifest-ativação-e-superfícies-próprias)) (SVG de traço, refeito a partir da geometria e nunca servido como arquivo original). |
| `configuration` | Opcional: campos no formato de `configuration_fields` das apps (manifesto v2, sem `section_id`), sem nomes de segredo. |
| `release_notes` | Opcional: notas da versão. |

Cada app membro declara a suíte no próprio manifesto, no campo `suite` (o vínculo vale nos dois sentidos, para que uma app solta nunca seja tomada por membro). Só apps de terceiros (`kind: "app"`) podem ter `suite`, e o campo exige uma `compatibility.skeleton` a partir da `0.21.0`, porque um núcleo anterior recusa o campo.

### Desenvolver e testar

As apps de uma suíte são carregadas como as de um repositório próprio, com `SKELETON_DEV_APPS` listando o diretório de cada uma, separados por vírgula ([carregar uma app em desenvolvimento](#carregar-uma-app-em-desenvolvimento-skeleton_dev_apps)); cada diretório tem o nome do pacote da app. Os testes de todas rodam juntos a partir da raiz da suíte, com o [projeto hospedeiro](testing.md#projeto-hospedeiro-para-apps-em-repositório-próprio):

```sh
export DJANGO_SETTINGS_MODULE=skeleton.testing.host.settings
export SKELETON_DEV_APPS="$(for m in $PWD/*/manifest.json; do printf '%s,' "$(dirname "$m")"; done)"
python -m pytest
```

A suíte também existe em desenvolvimento: o núcleo lê o `suite.json` do diretório acima de cada checkout de `SKELETON_DEV_APPS` (a estrutura de `skeleton_startsuite`) e registra a suíte com origem `development`, só nos perfis de desenvolvimento e teste. Os membros carregados entram na suíte como numa instalação (os opcionais carregados contam como escolhidos), por isso `python -m django check --fail-level WARNING` passa sem `skeleton.W063` e acusa `skeleton.E063` quando um membro tem outra versão que a do `suite.json`. Deixar um membro fora de `SKELETON_DEV_APPS` não é erro. Uma app que declara `suite` sem esse `suite.json` acima dela recebe o `W063`: clone o repositório da suíte inteiro. O CI gerado roda esse check ([referência dos checks](checks.md)).

Para acrescentar uma app a uma suíte existente, use o gerador de apps com `--suite`: ele cria a app dentro da suíte, na versão, no publicador e nas faixas da suíte, com `suite` no manifesto, e a inclui no fim de `members.required` do `suite.json` (com `--optional`, de `members.optional`), a única parte que ele reescreve. A suíte precisa estar consistente antes (todas as apps na versão da suíte), o `--publisher` precisa ser o da suíte, e `--suite` não se combina com `--standalone` nem com `--directory`:

```bash
python manage.py skeleton_startapp acme_faturas --suite ../acme --app-id com.example.acme.faturas --publisher example-publisher
python manage.py skeleton_startapp acme_painel --suite ../acme --optional --app-id com.example.acme.painel --publisher example-publisher
```

**Integração entre as apps.** Uma app da suíte usa outra declarando-a em `dependencies` e importando só o `service_api` dela ([API de serviços entre apps](service-api.md)). Como as apps sobem de versão juntas, declare a faixa da linha da suíte, como `">=1.4.0,<2.0.0"`: ela aceita as próximas versões sem mudança e só precisa ser revista numa versão *major*. Estar no mesmo repositório não muda nenhuma regra: modelos, `services.py`, forms e views de outra app continuam fora do contrato (`E019`).

### Versionar a suíte

A versão da suíte está no `suite.json` e se repete no manifesto de cada app membro. Mude-a sempre de uma vez:

```sh
python -m skeleton.system.packages suite-version ../acme 1.5.0
```

O comando grava a nova versão no `suite.json` e no `manifest.json` de cada app membro e devolve a versão anterior e a nova. Ele não grava nada quando a nova não é maior que a da suíte e a de cada membro, quando falta um membro ou quando uma dependência entre apps da suíte deixaria de aceitá-la (ajuste essas faixas primeiro, numa versão *major*); se a escrita falhar no meio, os arquivos já gravados voltam ao que eram. Ele não muda `compatibility`, `migrations.from_versions` nem os temas: revise-os na mesma mudança.

Escolha o nível pela mudança mais forte entre todas as apps: uma quebra de compatibilidade na API de serviços de qualquer app pede versão *major* da suíte (precedida de depreciação), uma funcionalidade nova pede *minor*, e uma correção pede *patch*. O custo de versionar junto é que uma app sem mudança também ganha a versão nova e passa pela atualização, com a janela de manutenção que o plano exigir; é por isso que apps que evoluem em ritmos diferentes ficam melhor fora da suíte. Siga para `migrations.from_versions` a mesma política do núcleo, a linha atual e a anterior ([publicar](#publicar-apps-e-releases-assinados)).

### Diagnosticar a suíte

```sh
python -m skeleton.system.packages suite-doctor ../acme --git-ref HEAD
```

Também disponível como `manage.py package suite-doctor`. Com `--git-ref`, confere a árvore commitada (como `doctor --git-ref`), e `--bundled-app` informa as apps first-party do alvo. A saída é JSON com `ok`, `suite_id`, `version`, `problems` da suíte e, em `members`, o resultado do [`package doctor`](#diagnosticar-antes-de-empacotar) de cada app, rodado com as outras apps da suíte como provedoras da API de serviços: uma app que importa o `service_api` de outra sem declará-la em `dependencies` recebe `undeclared_dependency`. Como no `doctor`, `python -m skeleton.system.packages` termina com código 1 quando algo reprova.

| Código | Gravidade | Significado |
|---|---|---|
| `suite_file_missing`, `suite_file_invalid` | erro | `suite.json` ausente ou fora do formato (campo desconhecido, `kind`, membros repetidos ou nas duas listas, `suite_id` de um membro, ícone que não é SVG de traço, `configuration` inválida, `documentation_root` inexistente). |
| `suite_file_outdated` | erro | `suite.json` no primeiro formato (só `suite_id`, `name`, `description` e `members` em lista): converta com `suite-migrate`. |
| `suite_member_missing` | erro | Um `app_id` de `members` não tem diretório com o manifesto na suíte. |
| `suite_app_invalid`, `suite_app_duplicated` | erro | Um diretório com manifesto inválido, ou duas apps com o mesmo `app_id`. |
| `suite_member_not_declared`, `suite_member_other_suite` | erro | Um membro sem `suite` no manifesto, ou com outra suíte. |
| `suite_version_mismatch` | erro | Um membro numa versão diferente da versão da suíte. |
| `suite_publisher_mismatch` | erro | Um membro com publicador diferente do da suíte. |
| `suite_compatibility_not_covered` | erro | A faixa `skeleton` ou `python` de um membro não cobre a da suíte (conferida nos limites das duas faixas). |
| `suite_dependency_excludes_version` | erro | Uma app depende de outra da suíte numa faixa que não aceita a versão da suíte. |
| `suite_required_depends_on_optional` | erro | Um membro obrigatório depende de um opcional; a suíte é instalada sem os opcionais. |
| `suite_app_not_member` | erro ou aviso | Uma app do repositório fora de `members`: erro quando ela declara esta suíte em `suite`, aviso quando não declara. |

### Migrar o primeiro formato

O primeiro `suite.json` (só `suite_id`, `name`, `description` e `members` em lista) é recusado com `suite_file_outdated`. Converta-o uma vez:

```sh
python -m skeleton.system.packages suite-migrate ../acme
```

O comando escreve o manifesto novo com todos os membros obrigatórios, acrescenta `suite` ao manifesto de cada um (subindo `compatibility.skeleton` para a faixa da suíte quando ela começa antes da `0.21.0`) e cria o diretório `docs` com um `README.md` quando ele não existe. Versão, publicador e faixa `python` vêm dos membros quando eles concordam; quando não, passe `--version`, `--publisher` ou `--python` (a faixa `skeleton` da suíte pode ser dada em `--skeleton`). Ele grava tudo ou nada, e recusa um `suite.json` que já está no formato novo.

### Publicar e instalar

Na tag `v<versão da suíte>`, gere os pacotes das apps e o `.sksuite` de uma vez com `package build-suite acme --git-ref v<versão> --output-dir dist ...` e um índice com todos eles, como em [suítes de apps](#suítes-de-apps). Publique o índice e os pacotes no release do repositório da suíte ([atualizações de apps](updates.md#apps)). Na instância, o operador cadastra a fonte e usa "Instalar a suíte completa" em "Atualizações de aplicativos"; depois de instalada, cada app segue o caminho normal de atualização.

## Exemplo completo existente: Note

O exemplo didático em `examples/notes` (`app_label` `example_notes`) é opt-in e pode permanecer desativado em projetos reais. Nunca coloque módulos de negócio próprios nesse namespace. Para ativá-lo localmente:

```sh
export SKELETON_ENABLE_EXAMPLE_APP=true
.venv/bin/python manage.py migrate
.venv/bin/python manage.py sync_table_catalog
.venv/bin/python manage.py check_skeleton_schema
```

### Modelo

O modelo utiliza herança abstrata de `SecuredRecord`: metadados sistêmicos, organização e campos de acesso são colunas diretas da tabela `Note`, sem tabela-pai compartilhada:

```python
from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models import Q
from skeleton.common.models import SecuredRecord


class Note(SecuredRecord):
    code = models.CharField(max_length=64)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, validators=[MaxLengthValidator(10000)])

    class Meta(SecuredRecord.Meta):
        constraints = SecuredRecord.Meta.constraints + [
            models.UniqueConstraint(
                fields=("organization", "code"),
                condition=Q(deleted_at__isnull=True),
                name="example_notes_note_live_code",
            ),
        ]
        ordering = ("created_at", "sysid")
```

O campo `body` pode ser vazio (até 10 000 caracteres) e é marcado como sensível: usuários autorizados leem seu conteúdo normalmente, mas a auditoria grava `[REDACTED]` preservando o registro de que houve alteração (isso não cifra a coluna na tabela de negócio). A unicidade em `(organization, code)` vale apenas entre registros vivos: organizações diferentes podem usar o mesmo código, e excluir logicamente uma nota libera o código para outra — nesse caso, tentar restaurar a nota antiga retorna conflito sem sobrescrever a nova. Cada gravação valida o registro antes de escrever e só pergunta ao banco o que ainda não sabe; uma condição (`CheckConstraint`) de comparações simples não custa nenhuma instrução ([validação na gravação](data-model.md#validação-na-gravação)).

### Spec allowlist

`NotesConfig.ready` registra a tabela com allowlists explícitas:

```python
from skeleton.system.registry import TableSpec, register
from .models import Note

register(
    TableSpec(
        model=Note,
        description="Anotações de demonstração do contrato de registros",
        label="Anotações",
        scope="organization",
        read_fields=("code", "title", "body", "owner", "visibility", "owning_group"),
        write_fields=("code", "title", "body"),
        sensitive_fields=("body",),
        expose_api=True,
    )
)
```

As allowlists aceitam apenas campos concretos, sem `eval` nem travessia arbitrária de relações. Na leitura, `owner` e `owning_group` retornam UUIDs (nunca perfis ou grupos privados); eles e `visibility` ficam fora de `write_fields`, pois alterar acesso requer o endpoint/serviço de `manage_access`. Campos sistêmicos são sempre somente leitura. `expose_api=True` habilita as rotas do gateway, mas não concede permissão (`TablePermission` continua obrigatória).

- **Numeração automática:** códigos gerados por sequência entram em `sequence_fields=(("code", "<chave da sequência>"),)` e ficam fora de `write_fields`, sendo preenchidos na criação pelo formulário e pela API ([sequências](sequences.md#campos-preenchidos-pelo-gateway-156)).
- **Busca textual:** declare `search_fields=("code", "title")` em campos textuais legíveis e não sensíveis (`E031`). No fluxo de `skeleton_startapp`, rode `makemigrations` e depois `record_infrastructure <app> --write`. Na primeira instalação o comando congela também os índices de busca. O empacotador reconhece a operação nas migrations e exige o núcleo 0.34.0 ou posterior no pacote publicado. O manifesto inicial do scaffold mantém o piso das capacidades que já declara, permitindo gerar e migrar a app no checkout local antes de publicar o novo núcleo. Para uma tabela já publicada com `InstallSearchIndex`, adicione em nova migration `InstallSearchFragmentIndex("minha_app", "pedido", fields=["code", "title"])` com dependência de `("sk_system", "0025_require_pg_trgm")`. Mantenha os campos na ordem declarada e o índice de rótulo de `InstallSearchIndex(label="title")`. A ausência do índice novo gera aviso e mantém só a busca léxica na lista. Uma divergência reprova a verificação. Veja [a linguagem](api.md) e [a API pública](service-api.md#busca-textual).

### Busca global

Tabelas com `search_fields` podem participar da busca global ([#585](https://github.com/alaorneto/skeleton/issues/585)), permitindo pesquisar um termo simultaneamente em todas as tabelas marcadas que o ator lê na organização:

```python
from skeleton.system.registry import GlobalSearchPolicy, TableSpec

TableSpec(..., expose_api=True, search_fields=("code", "title"), global_search=GlobalSearchPolicy(order=100))
```

Requisitos verificados por `E044`: ser `SecuredRecord` com `expose_api=True`, declarar `search_fields` e possuir campo de título legível (`list.title_field` em `model_ui` ou, na ausência, `title`, `name` ou `code` em `read_fields`). `order` (0 a 9999, padrão 100) define a ordem dos grupos, com desempate pelo rótulo da tabela. A marcação **não** concede acesso: a busca aplica `apply_search` sobre `authorized_queryset` apenas nas tabelas em que o ator tem leitura (`TablePermission`, escopos do token e app ativa) e retorna somente `sysid`, título e o endereço da página do registro, agrupados por tabela (pois rankings entre tabelas distintas não são comparáveis). Como cada tabela marcada executa uma consulta por busca, marque apenas tabelas onde faz sentido procurar por nome ou código. O gateway fica em `skeleton.records.search.global_search` ([#581](https://github.com/alaorneto/skeleton/issues/581)).

Com a marcação ativa, a tabela passa a responder em `GET /api/v1/o/<org>/search/` ([busca global na API](api.md#busca-global)), via `SearchService` ([API de serviços](service-api.md#searchservice)) e pela caixa de busca no cabeçalho web em `/o/<org>/search/` ([navegação](ui-design.md#navegação)). Na web, o termo vai sempre por `POST` e nunca aparece numa URL ([privacidade](privacy.md#termo-da-busca-global)).

A marcação só serve a uma tabela `SecuredRecord` exposta e abre sempre a página genérica do registro. O que fica fora disso — o conceito que vive numa [tabela derivada](#contêiner-e-tabelas-derivadas), o resultado que deve abrir a tela da própria app, a busca por um código exato — entra na busca por um [provedor de busca](#provedores-de-busca).

### Provedores de busca

Uma app acrescenta grupos à busca global registrando um `SearchProvider` em `AppConfig.ready()` (desde 0.24.0, [#1245](https://github.com/alaorneto/skeleton/issues/1245)): um provedor para cada conceito que a pessoa procura pelo nome ou pelo código. `skeleton.system.search_providers` é [superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps) expondo `SearchProvider`, `ProviderHit`, `ProviderResults` e `register_search_provider`. O grupo do provedor aparece ao lado dos grupos das tabelas marcadas nas três superfícies da busca: a página, o `SearchService` e a API REST. Exemplo completo do provedor `example_notes.codes` em `examples/notes`, que busca anotações por código com o motor comum e abre a página da própria app:

```python
# examples/notes/search.py
from django.urls import reverse
from django.utils.translation import gettext_lazy

from skeleton.system.search_providers import ProviderHit, ProviderResults, SearchProvider, register_search_provider
from skeleton.tenancy.context import current_context

from .service_api import NoteService


def notes_by_code(*, actor, term, limit):
    # Autoriza pela API de serviços da própria app: só o que o ator lê, default deny.
    page = NoteService().search_notes(actor=actor, term=term, codes_only=True, page_size=limit)
    organization_id = current_context().organization_id
    hits = tuple(
        ProviderHit(
            label=note.title,  # o título: como a pessoa reconhece o resultado
            url=reverse("example_notes:note", kwargs={"organization_id": organization_id, "note_id": note.sysid}),
            detail=note.code,  # a segunda linha: um código, um estado
        )
        for note in page.items
    )
    return ProviderResults(hits=hits, has_more=page.next_cursor is not None)


CODES = SearchProvider(
    name="example_notes.codes",  # "<owner_app>.<slug>", slug [a-z0-9_]{1,40}
    owner_app="example_notes",  # app_label de quem registra (prefixo de name)
    label=gettext_lazy("Anotações por código"),  # título do grupo
    search=notes_by_code,
    order=50,  # mesma escala de GlobalSearchPolicy.order (0 a 9999, padrão 100)
    table_key="example_notes.note",  # porta opcional, como a de um quadro do painel
    action="read",
)


def register():
    register_search_provider(CODES)  # chamado no NotesConfig.ready()
```

- **Contrato de `search`:** recebe só argumentos nomeados: `actor`, `term` já normalizado (2 a 200 caracteres, espaços colapsados) e `limit` já validado (1 a 20). Devolve `ProviderResults(hits, has_more=False, more_url="")` com `ProviderHit(label, url, detail="", ref=None, concept="")`. `ref` (UUID do objeto) e `concept` (`"<app>.<slug>"`, herdado de `SearchProvider.concept` quando omitido no hit) são opcionais e permitem que [sinais de contexto](#sinais-de-contexto) anotem e priorizem o resultado; tabelas com `TableSpec.global_search` recebem `ref` (o `sysid`) e `concept` (a `table_key`) automaticamente do núcleo. O que vier além de `limit` é cortado (e o grupo passa a ter `has_more`). `label` e `detail` são texto simples, de uma linha e até 200 caracteres, sempre escapados na página. Qualquer outro retorno é erro da app e o grupo fica de fora.
- **Endereços:** `url` e `more_url` são caminhos da mesma origem, gerados com `reverse` (`/o/<org>/...`). Um resultado com outro endereço (`https://…`, `//host`, `javascript:`, caminho relativo) é descartado, e também o endereço cuja query string repete o termo. O descarte gera o log `search.provider_discarded` só com o nome do provedor e a quantidade.
- **Nome e validação:** `register_search_provider` nunca levanta exceção, para que uma app não derrube a instância. O registro que não serve (nome fora de `<owner_app>.<slug>`, nome repetido por outro provedor, `search` não chamável ou que não aceita `actor`, `term` e `limit`, `order` fora de 0 a 9999) fica fora da busca e é apontado pelo check [`skeleton.E070`](checks.md#tabela), que também recusa `owner_app` não instalada ou biblioteca first-party, `table_key` sem `TableSpec`, `action` inválida, capacidade desconhecida e rótulo vazio. O dono `skeleton` é reservado ao núcleo.
- **Quando roda:** o núcleo só chama o provedor com a app dona efetiva na organização (instalada, disponível, ativa e com dependências) e com a porta satisfeita (`(table_key, action)` entre as permissões de tabela da pessoa ou `capability` entre as capacidades dela). Nunca chama para uma pessoa externa nem fora de uma organização. Estados de app e permissões são lidos uma vez por requisição, qualquer que seja o número de provedores. A porta apenas oculta o grupo — nunca concede acesso: `search` roda no contexto de tenant da requisição, com o ator, dentro de um savepoint, nunca em `system_context`, e deve autorizar pela API de serviços da própria app (default deny, `authorized_queryset`). Com token de API, os escopos do token valem pelo mesmo caminho.
- **Falha isolada:** se `search` levanta uma exceção, só o grupo dele fica de fora; os outros grupos vêm e a resposta continua 200. O erro vai para o log `search.provider_failed` com a classe e a pilha sanitizada, sem a mensagem e sem o termo. Recusas da própria autorização (`Forbidden`, `Unavailable`, `NotFound`, `PermissionDenied`) não são erro: o grupo simplesmente não existe para aquela pessoa.
- **Ordem:** os grupos saem pela ordem declarada, tabelas e provedores juntos (`order`, depois rótulo e chave). O grupo sem resultado não aparece.
- **Mais resultados:** com `has_more`, `more_url` leva à tela da app onde a busca continua (uma lista com filtro próprio). O núcleo nunca acrescenta o termo a esse endereço, e a app também não deve. Sem `more_url`, a página oferece "Ver mais resultados", que repete a busca por `POST` só naquele grupo com `limit=20`.
- **O termo é dado da pessoa:** o provedor não grava o termo em log, evento, mensagem de erro, URL ou nome de arquivo ([privacidade](privacy.md#termo-da-busca-global)).
- **Tempo:** `search` roda dentro da requisição da busca, sob o [orçamento de tempo das páginas](ui-design.md#orçamento-de-tempo-das-páginas): uma consulta indexada, sem `outbound_http` e sem chamar outra app lenta. Para saber se há mais, peça `limit + 1` linhas.
- **Núcleo anterior a 0.24.0:** a app declara `compatibility.skeleton` a partir de `0.24.0`, ou protege o import como o exemplo faz (`find_spec("skeleton.system.search_providers")`) para continuar carregando num núcleo sem provedores.
- **Testes:** `skeleton.testing.registries.isolated_search_providers()` isola o registro para registrar um provedor só do teste. Teste o provedor pela busca (`SearchService().search`) no PostgreSQL com a role runtime: caminho autorizado, default deny, isolamento A/B e app desativada, como qualquer método da API de serviços.

**O que registrar.** Cada app — e cada app de uma [suíte](#criar-uma-suíte-de-apps) — registra os seus conceitos principais, aqueles que a pessoa procura pelo nome ou pelo código: clientes, contratos, pedidos, itens de um cadastro. Um provedor por conceito, com o rótulo no plural que a pessoa usa. Tabelas de apoio e de configuração não entram.

**O que vai no título e no detalhe.** O título (`label`) é como a pessoa reconhece o item: o nome ou o título. O detalhe (`detail`) é uma linha curta que desempata dois itens parecidos: um código, um estado, uma data. Os dois mostram apenas o que a tela aberta pelo resultado já mostra a esse ator.

**O que não entra.** Conteúdo sensível nunca vai para a busca: nenhum campo de `sensitive_fields`, corpo de texto livre, conteúdo de documento ou anexo, nem como critério de procura nem no título ou no detalhe. Dado pessoal só entra quando é o próprio identificador do conceito (o nome de um cliente) e apenas para quem já o lê na tela da app.

O núcleo registra um provedor próprio, `skeleton.people` ("Pessoas", ordem 900): acha um membro da organização pelo nome ou pelo email e abre o vínculo na área de acesso, com o email e os papéis dela no detalhe. Só existe para quem lê a lista de membros (capacidade `members.view`, que um token de API nunca tem).

#### Sinais de contexto

Uma app — ou um add-on — pode anotar e priorizar resultados de um conceito de outra app sem inverter dependências registrando um `SearchSignal` em `AppConfig.ready()` (desde 0.33.0, [#1382](https://github.com/alaorneto/skeleton/issues/1382)):

```python
from skeleton.system.search_providers import HitBadge, SearchSignal, Signal, register_search_signal


def annotate_patients(*, actor, refs):
    # Uma única consulta em lote pela API de serviços da própria app (default deny).
    appointments = AppointmentService().today_by_patient(actor=actor, patient_ids=refs)
    return {
        patient_id: Signal(badge=HitBadge(text=info.label, tone="warning"), weight=80)
        for patient_id, info in appointments.items()
    }


register_search_signal(
    SearchSignal(
        name="med_scheduling.today_appointment",
        owner_app="med_scheduling",
        concept="med_patients.patient",
        providers=("med_patients.patients",),  # vazio () anota qualquer grupo que emita o conceito
        annotate=annotate_patients,
        order=100,
        table_key="med_scheduling.appointment",
        action="read",
    )
)
```

- **Execução e isolamento:** depois de todos os provedores e tabelas rodarem, cada sinal visível (app dona efetiva e porta satisfeita; nunca para pessoa externa) é chamado uma única vez com o lote de `refs` distintos do conceito (até 20 por grupo), no contexto de tenant da requisição, com o ator, dentro de um savepoint e nunca em `system_context`. Recusas (`PermissionDenied`, `ServiceRefusal`, `NotFound`, `Http404`) ou exceções descartam só as anotações daquele sinal (`search.signal_failed` registra apenas classe e posição no código, nunca o termo nem o texto da pílula).
- **Saneamento e ordem:** `HitBadge(text, tone)` aceita apenas os cinco tons fixos de estado (`success`, `brand`, `warning`, `danger`, `neutral`) e texto de 1 a 40 caracteres (cortado no limite e escapado no template); `weight` aceita inteiros de 0 a 100. Tom desconhecido, texto vazio ou peso fora da faixa são descartados (`search.signal_discarded` só com o nome do sinal e a contagem). Cada resultado recebe até duas pílulas e seu peso final é o **maior** peso entre os sinais dele (nunca a soma), ordenando de forma estável dentro do próprio grupo sem mover os grupos entre si. O sinal nunca acrescenta resultados.
- **Validação e tempo:** registros inválidos — inclusive sobre `concept` que nenhum provedor nem tabela pesquisável declara ou com provedor inexistente — ficam fora da busca e são apontados por [`skeleton.E075`](checks.md#tabela). Os sinais entram no orçamento de tempo da página e da paleta (`SKELETON_REQUEST_BUDGET_MS`): faça uma única consulta por sinal e use `request_memo` para o que se relê.

#### Acessos recentes

Ao abrir a paleta (`Ctrl K`) ou a página de busca sem termo, a pessoa vê até os 10 registros mais recentes que abriu na organização ([#1384](https://github.com/alaorneto/skeleton/issues/1384)). Para participar dos acessos recentes:

1. **Declarar `concept` e `resolve` no `SearchProvider`:** `resolve(*, actor, refs) -> Mapping[UUID, ProviderHit]` recebe em lote os `UUID` abertos recentemente pela pessoa, autoriza pela API de serviços da própria app (default deny, no contexto de tenant da requisição, dentro de um savepoint, nunca em `system_context`) e devolve `ProviderHit(label, url, detail)` para os que continuam visíveis. Itens ausentes (sem leitura, excluídos, anonimizados ou app desativada) somem silenciosamente. Tabelas marcadas com `TableSpec.global_search` são resolvidas automaticamente pelo núcleo.
2. **Gravar na tela de detalhe (apenas `GET` bem-sucedido):** chame `SearchService().record_recent_access(actor=request.user, concept="<app>.<conceito>", ref=record.sysid)` (ou `record_recent_access` de `skeleton.service_api.search`) apenas na view `GET` bem-sucedida da tela do registro — nunca em `HEAD`, API REST, redirecionamento, portal ou pessoa externa. O núcleo já grava na página genérica `web:record` das tabelas com `TableSpec.global_search`. A gravação roda em `on_commit`, em contexto isolado, sem zerar o `request_memo` da requisição.
3. **Sinal do núcleo `skeleton.recent`**. Resultados abertos pela própria pessoa no dia ganham a pílula neutra “Aberto por você hoje” (peso 10) na busca com termo. O núcleo compara `(concept, ref)` em lote. Dois conceitos com o mesmo UUID mantêm marcação e peso independentes. Sinais de apps continuam recebendo apenas os UUIDs do conceito declarado.

### Migration de segurança

`examples/notes/migrations/0001_initial.py` cria o modelo e instala sua infraestrutura de segurança no mesmo arquivo, dependendo de `("sk_audit", "0002_record_infrastructure")`. Mantenha todos os campos herdados, constraints e managers gerados pelo Django. Exemplo da operação:

```python
from skeleton.common.migration_operations import InstallRecordInfrastructure

InstallRecordInfrastructure(
    "example_notes",
    "note",
    {
        "scope": "organization",
        "sensitive_fields": ["body"],
        "columns": [
            {"name": "sysid", "type": "UUIDField", "sensitive": False},
            {"name": "created_at", "type": "DateTimeField", "sensitive": False},
            {"name": "updated_at", "type": "DateTimeField", "sensitive": False},
            {"name": "created_by", "type": "UUIDField", "sensitive": False},
            {"name": "updated_by", "type": "UUIDField", "sensitive": False},
            {"name": "deleted_by", "type": "UUIDField", "sensitive": False},
            {"name": "deleted_at", "type": "DateTimeField", "sensitive": False},
            {"name": "revision", "type": "PositiveBigIntegerField", "sensitive": False},
            {"name": "organization_id", "type": "UUIDField", "sensitive": False},
            {"name": "owner_id", "type": "UUIDField", "sensitive": False},
            {"name": "visibility", "type": "CharField", "sensitive": False},
            {"name": "owning_group_id", "type": "UUIDField", "sensitive": False},
            {"name": "code", "type": "CharField", "sensitive": False},
            {"name": "title", "type": "CharField", "sensitive": False},
            {"name": "body", "type": "TextField", "sensitive": True},
        ],
    },
)
```

Nunca escreva essa especificação à mão. Após `makemigrations` e revisão do histórico, use o comando dedicado:

```bash
python manage.py record_infrastructure <app_label>          # só lista
python manage.py record_infrastructure <app_label> --write  # cria a migration
```

Sem `--write`, o comando compara cada `TableSpec` da app com a última `InstallRecordInfrastructure` nas migrations em disco (sem tocar no banco) e relata o que está ausente (`missing`) ou divergente (`columns`, `sensitive`, `scope`, `immutable_fields`, `append_only`, `seal`, `seal_parent`, `writes`, `list_index`, `guard_version`). Com `--write`, gera uma migration **nova** (`NNNN_record_infrastructure.py`) dependendo da folha atual da app e de `("sk_audit", "0002_record_infrastructure")` apenas com as operações pendentes; quando a tabela já tem especificação congelada, a operação nova a leva em `replaces=`, e desfazer a migration reinstala a anterior em vez de remover a proteção (#1224). A especificação é construída por `build_infrastructure_specification(model, spec)` e congelada no arquivo, garantindo que o DDL durante o `migrate` dependa exclusivamente dela e do modelo histórico.

Quando o núcleo publica uma nova `guard_version` (como a versão `2`, que torna `created_at` e `created_by` imutáveis no guard e usa `gen_random_uuid()` na PK da auditoria), apps existentes com infraestrutura congelada na versão anterior recebem o aviso `skeleton.W052`. Rode `python manage.py record_infrastructure <app_label> --write` (ou crie uma migration com `UpgradeRecordGuards`) e atualize `migrations.leaves` no manifesto sem alterar migrations antigas.

O comando nunca altera migrations existentes nem cria arquivos vazios. Ele recusa escrever se houver mais de uma folha, se ainda não existir migration para o modelo, se as colunas do modelo histórico divergirem do modelo atual (rode `makemigrations` antes) ou se o alvo for uma app do núcleo. Revise o arquivo gerado — especialmente a lista `sensitive` — antes de commitar.

**Migrations que o guard aceita (#1011).** O guard de uma tabela de registro recusa um `UPDATE` que mantém a revisão e qualquer `DELETE` de uma linha viva; uma migration que faz isso passa nos testes (o banco deles está vazio) e falha em produção, sob manutenção, como a `sk_flows.0009` da 0.11.0. O check `skeleton.E054` lê as migrations de toda app com tabelas de registro, sem importá-las, e o `package doctor` e o `package build` aplicam as mesmas regras: num `RunSQL`, todo `UPDATE` de tabela de registro inclui `revision = revision + 1` no `SET` (com o alias, `revision = s.revision + 1`); nenhum `DELETE` apaga dela (a exclusão é lógica, pelos serviços); e uma variável `skeleton.*` só vale para a transação (`SET LOCAL` ou `set_config(..., true)`). O texto de uma f-string é lido com `?` no lugar de cada valor, então o nome da tabela continua conferido. `skeleton.W054` avisa o que não dá para verificar sem executar: `RunPython` que chama `.update(` ou `.delete(` e `RunSQL` com texto que não é literal. A prévia da atualização mostra também o que desfazer cada migration faz com os dados (`data`: `lost` para um `RunSQL` ou `RunPython` com reverso vazio e para a remoção de campo ou modelo, `depends` para constraint, campo alterado e reverso real), e trata as `lost` como "não podem ser desfeitas".

**Migrations numa transação só.** O agente de deployment aplica todas as migrations pendentes de uma atualização numa única transação quando pode ([migrations numa transação](deployment.md#migrations-numa-transação-1000)): se uma falhar, nenhuma fica gravada e a versão anterior volta sem restaurar backup. Uma migration com `atomic = False` (por exemplo, para `CREATE INDEX CONCURRENTLY` ou `AddIndexConcurrently`) obriga a atualização inteira ao modo uma a uma, em que uma falha só se desfaz restaurando o backup; reserve-a para índices em tabelas grandes e publique-a, se possível, numa versão separada das demais mudanças de schema. Dentro da transação única, `SET LOCAL` de uma migration não passa para a seguinte (as variáveis `skeleton.*` do contexto voltam ao valor do início), e uma migration de dados não deve depender de efeitos de commit (por exemplo, de outra conexão enxergar as linhas que ela escreveu).

Use o mesmo fluxo sempre que adicionar ou alterar colunas e relações auditáveis (a operação nova entra depois da alteração, sem substituir `CreateModel`), nunca consultando o catálogo editável nem importando o modelo atual dentro de migrations.

### Tabela global da app e comando do operador

Uma tabela de referência compartilhada entre todas as organizações (como um catálogo global) deriva de `SystemRecord` com `TableSpec(scope="global")`, sem gateway. Ela só aceita escrita em contexto de sistema sem organização, reforçado no modelo e no guard congelado com `"writes": "system"` ([tabelas globais de apps](table-catalog.md#tabelas-globais-de-apps)): views, serviços e consumidores de eventos não conseguem gravá-la. O exemplo `examples/notes` inclui `NoteCategory` (migration `0003_note_category`, gerada com `makemigrations` + `record_infrastructure --write` e consolidada) e o comando de carga correspondente:

```python
# examples/notes/management/commands/load_note_categories.py
from skeleton.tenancy.context import command_context

with command_context(reason="example_notes:load_note_categories"):
    NoteCategory(code=code, title=title).save()
```

```bash
python manage.py load_note_categories ADM=Administrativa OPS=Operação
```

`command_context` é a única superfície pública que abre contexto de sistema para uma app: permitida exclusivamente em `management/commands/` (`E019` bloqueia nos demais módulos) e apenas no topo da execução (dentro de requisição, tenant, job, consumidor ou outro contexto levanta `InvalidContext`). O motivo vai para a auditoria como `source=system:command:<motivo>`. Apps que gravavam tabelas globais por outro caminho devem seguir a nota de migração em [tabelas globais de apps](table-catalog.md#tabelas-globais-de-apps).

## Registros que não mudam depois de um ato

Registros que se tornam definitivos após um ato formal de negócio (como assinar um documento ou efetivar um lançamento) combinam `SealableMixin` e `seal_fields`: após o selo, o próprio banco impede alterações nessas colunas, no selo e, por padrão, na exclusão lógica. As regras completas estão em [modelo de dados](data-model.md#registros-selados-526). Exemplo de implementação em uma app:

```python
# models.py
from django.db import models

from skeleton.common.models import SealableMixin, SecuredRecord


class Document(SealableMixin, SecuredRecord):
    title = models.CharField(max_length=200)
    body = models.TextField()
    delivered = models.BooleanField(default=False)  # Fora de seal_fields: continua editável.
    corrects = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    seal_fields = ("title", "body", "corrects")
    immutable_fields = ("corrects_id",)


class DocumentSection(SecuredRecord):
    document = models.ForeignKey(Document, on_delete=models.PROTECT, related_name="sections")
    text = models.TextField()
    seal_parent = "document"  # Congelada com o documento (#528).
    immutable_fields = ("document_id",)
```

```python
# apps.py, em ready()
from skeleton.system.registry import AttachmentPolicy, SealPolicy, TableSpec, register

register(
    TableSpec(
        model=Document,
        description="Documentos assinados",
        read_fields=("title", "body", "delivered", "corrects"),
        write_fields=("title", "body", "delivered"),  # Nunca sealed_at, sealed_by nem seal_digest (E040).
        expose_api=True,
        attachments=AttachmentPolicy(max_bytes=5_000_000, types=("application/pdf",)),
        seal=SealPolicy(attachments="frozen", comments="open"),
    )
)
```

```sh
python manage.py makemigrations acme_docs
python manage.py record_infrastructure acme_docs --write   # congela a chave seal e o guard
```

```python
# services.py: o ato de assinar, autorizado e com CAS
from skeleton.common.sealing import digest
from skeleton.records.sealing import seal_record


def sign(document, *, user, expected_revision):
    sections = [{"sysid": s.pk, "text": s.text} for s in document.sections.order_by("sysid")]
    return seal_record(document, user=user, expected_revision=expected_revision, extra={"sections": sections})
```

- `seal_record` exige `update` no documento, bloqueia a linha, valida a revisão e grava o selo. O resumo (`seal_digest`) cobre campos congelados, anexos congelados e `extra`, servindo de entrada para uma assinatura digital. Outras apps operam via `RecordSealService`, enviando `extra_digest` calculado com `digest(...)`.
- Invariantes que dependem de linhas relacionadas (como "o documento precisa ter ao menos uma seção") podem ser declaradas em `seal_condition_sql`: expressão SQL sobre `NEW` congelada na migration e validada pelo banco na transição, restrita a tabelas da própria app (recusa `;`, comentários e `$`).
- **Correções ocorrem sempre por adendo**, nunca editando nem desselando o registro original: crie um novo documento selado apontando `corrects` para o original.
- `corrects` figura em `seal_fields` e `immutable_fields` simultaneamente (não muda desde a criação e entra no selo), combinação aceita pelo [modelo de dados](data-model.md#registros-selados-526) e pelo kit de testes.
- Valide o contrato com `skeleton.testing.sealing.assert_sealed_contract` ([testes](testing.md#kit-do-selo)).

## Contêiner e tabelas derivadas

Quando uma equipe colabora em itens filhos pertencentes a um contêiner comum (itens de uma área de trabalho, linhas de um documento), apenas o contêiner é um `SecuredRecord` exposto; os filhos são `OrganizationRecord` não expostos com `access_parent`, herdando toda a autorização da **âncora** ([tabelas derivadas](access-control.md#tabelas-derivadas)). O exemplo abaixo usa os modelos de teste do núcleo (`tests/integration/derived_support.py`):

```python
# models.py
from django.db import models

from skeleton.common.models import OrganizationRecord, SecuredRecord


class Workspace(SecuredRecord):  # A âncora: dono, visibilidade e concessões valem aqui.
    title = models.CharField(max_length=100)


class WorkItem(OrganizationRecord):  # Derivada: sem dono, visibilidade nem concessão próprios.
    workspace = models.ForeignKey(Workspace, on_delete=models.PROTECT, related_name="items")
    title = models.CharField(max_length=100)
    status = models.CharField(max_length=20, default="open")
    immutable_fields = ("workspace_id",)  # Um filho nunca muda de pai (E042).


class WorkItemLine(OrganizationRecord):  # Dois saltos: linha -> item -> área.
    item = models.ForeignKey(WorkItem, on_delete=models.PROTECT, related_name="lines")
    text = models.TextField(default="")
    immutable_fields = ("item_id",)
```

```python
# apps.py, em ready()
from skeleton.system.registry import TableSpec, register

register(
    TableSpec(
        model=Workspace,
        description="Área de trabalho.",
        read_fields=("title",),
        write_fields=("title",),
        expose_api=True,
    )
)
register(
    TableSpec(
        model=WorkItem,
        description="Item de uma área de trabalho.",
        read_fields=("workspace", "title", "status"),
        write_fields=(),
        expose_api=False,
        access_parent="workspace",
    )
)
register(
    TableSpec(
        model=WorkItemLine,
        description="Linha de um item.",
        read_fields=("item", "text"),
        write_fields=(),
        expose_api=False,
        access_parent="item",
    )
)
```

```sh
python manage.py makemigrations acme_work
python manage.py record_infrastructure acme_work --write   # a infraestrutura de sempre; access_parent não muda o banco
```

```python
# services.py: o serviço autoriza o filho como qualquer tabela
from skeleton.access.policies import authorized_queryset, require_parent_action, require_record_action


def open_items(*, user, workspace_id):
    return authorized_queryset(WorkItem, user=user, action="read").filter(workspace_id=workspace_id, status="open")


def add_item(*, user, workspace, title):
    require_parent_action(WorkItem, workspace, user=user, action="create")  # update na área
    item = WorkItem(organization=workspace.organization, workspace=workspace, title=title)
    item.save()
    return item


def close_item(item, *, user, expected_revision):
    require_record_action(item, user=user, action="update")  # update na área
    item.status = "closed"
    item.revision = expected_revision
    item.save(update_fields={"status"})
    return item
```

```python
# tests/test_work_items.py (PostgreSQL com a role runtime)
from skeleton.testing.derived import assert_derived_access_contract
from skeleton.testing.service_api import build_service_scenario


def test_items_follow_the_workspace(isolated_db):
    scenario = build_service_scenario(WorkItem, slug="work")  # As permissões vão para a tabela âncora.

    def make_anchor(*, organization, owner):
        workspace = Workspace(organization=organization, owner=owner, visibility="private", title="Área")
        workspace.save()
        return workspace

    def make_item(workspace):
        item = WorkItem(organization=workspace.organization, workspace=workspace, title="Item")
        item.save()
        return item

    assert_derived_access_contract(
        child_model=WorkItem, make_anchor=make_anchor, make_child=make_item, scenario=scenario
    )
```

- `TablePermission`, escopos de token e concessões são avaliados na âncora com mapeamento de ação: `read` no filho exige `read` na âncora; `create`, `update`, `delete` e `restore` exigem `update`; `manage_access` no filho é sempre negado.
- Eventos de domínio, notificações, anexos, comentários, selo, `AccessService.can`/`require`, histórico de auditoria e origem de lançamento no livro contábil suportam filhos derivando a autorização da âncora.
- Permanecem fechados para tabelas derivadas: gateway genérico de registros, API REST genérica e OpenAPI, seletor de referências, `RecordOperations`, concessão direta de `TablePermission`/`RecordGrant`, CSV, interface declarativa e sujeito de fluxo. A app apresenta e edita os filhos em suas próprias páginas.

## Imagens no texto formatado

Um campo de texto formatado aceita imagens quando a tabela e o campo declaram as duas pontas ([#1373](https://github.com/alaorneto/skeleton/issues/1373)): a tabela lista o campo em `AttachmentPolicy.image_fields` ([imagens do texto formatado](files.md#imagens-do-texto-formatado)), e o layout dá ao campo `"widget": "markdown"` com `"image"` em `markdown_features` (piso `MARKDOWN_IMAGES_CORE_MINIMUM`, 0.33.0; `skeleton.E076` reprova uma ponta sem a outra):

```json
{"name": "body", "widget": "markdown", "markdown_features": ["paragraph", "emphasis", "lists", "link", "image"]}
```

Na interface declarativa o núcleo faz o resto: o editor recebe a rota de envio e o registro (ou, num registro novo, um rascunho assinado no campo oculto `__image_draft`), e o gateway de registros, em toda criação e edição pela web, pela API ou pela importação CSV, **liga ao registro as imagens que o texto cita** na mesma transação e recusa citar a imagem de outro registro, de outra pessoa ou de outra organização com a mensagem do campo ("Esta imagem não pertence a este registro. Envie a imagem de novo."; 400 na API). A imagem que deixou de ser citada continua anexada ao registro, para que uma versão antiga do texto restaurada continue mostrando-a.

Num formulário próprio da app, que grava o registro pelo serviço dela, o mesmo caminho passa pelo [`FileService`](service-api.md#fileservice):

```python
from skeleton.common.markdown import FEATURES
from skeleton.service_api.files import FileService
from skeleton.web.markdown_widget import MarkdownTextarea

files = FileService()
upload = files.inline_image_upload(actor=request.user, table_key="minha_app.relato", field="texto",
                                   draft=request.POST.get("rascunho"))  # None no primeiro GET
form.fields["texto"].widget = MarkdownTextarea(features=(*FEATURES, "image"), images=upload)
form.fields["rascunho"].initial = upload.draft  # campo oculto, devolvido no envio

# no envio, na transação da app:
relato = Relato(sysid=upload.draft_record_id, ...)   # o registro novo fica com o sysid do rascunho
relato.save()
files.bind_inline_images(actor=request.user, table_key="minha_app.relato", record_id=relato.pk,
                         texts={"texto": relato.texto}, expected_revision=relato.revision)
```

Na edição, `inline_image_upload(..., record_id=relato.pk)` dispensa o rascunho, e `bind_inline_images` também confere as citações. Sem `bind_inline_images`, as imagens de um registro novo continuam provisórias e o job `files.orphans` as exclui no prazo.

## Documentos para impressão

Uma tabela emite documentos em PDF a partir dos seus registros ao declarar `DocumentPolicy` no `TableSpec` ([emissão de documentos](documents.md#emissão)). A política diz quais marcadores o corpo pode usar e como preenchê-los a partir do registro; o template (timbre, página e corpo-padrão) é escolhido na emissão entre os da organização.

```python
# examples/notes/apps.py, em ready()
from skeleton.system.registry import DocumentPolicy, TableSpec, register


def _note_values(note):
    return {"codigo": note.code, "anotacao": note.title}


register(
    TableSpec(
        model=Note,
        # ...
        documents=DocumentPolicy(fields=("codigo", "anotacao"), values=_note_values),
    )
)
```

- `values` roda no job de emissão e na tela, com o registro já autorizado; devolva só campos declarados em `fields` e nada que a pessoa não possa ler.
- `issue_action` (padrão `update`) é a ação exigida no registro para emitir; ver e baixar exigem `read`.
- `templates` restringe os códigos de template oferecidos; sem ele, valem todos os templates ativos da organização.
- `markdown_fields` (desde a 0.33.0) lista os campos de `fields` cujo valor é Markdown do dialeto, como um campo de texto formatado do registro. O marcador sozinho numa linha do corpo (`{descricao}`) imprime o texto formatado e as imagens do registro; em outro lugar, sai como texto escapado ([imagens no corpo](documents.md#imagens-no-corpo)). As imagens precisam ser do registro de onde se emite.
- `external_reader` (desde a 0.35.0) é `pode_ler(registro, pessoa) -> bool`: com ele, a pessoa externa baixa no portal os documentos `available` do registro quando a função responde sim, conferida a cada pedido ([download pelo portal](documents.md#download-pelo-portal-1445)). Sem ele, nenhum documento da tabela sai pelo portal.
- Uma app que precisa funcionar em núcleos anteriores ao 0.22.0 importa `DocumentPolicy` dentro de `try`/`except ImportError`, como `examples/notes`.

## Integrações externas das apps

Uma app fala com provedores (mensageria, pagamentos, prefeitura) por cinco superfícies do núcleo, sempre declaradas no manifesto e registradas em `ready()` ([#1200](https://github.com/alaorneto/skeleton/issues/1200)). O exemplo completo está em `examples/notes/integrations.py`: o provedor chama o webhook da app, o job envia por email um link de uso único para a anotação e confirma o evento ao provedor com o token da organização.

| Superfície | Manifesto | Código | Onde roda |
|---|---|---|---|
| HTTP de saída | `outbound_hosts` | `OutboundService().request(...)`, com `client_certificate=ClientCertificate(...)` para TLS mútuo (desde 0.36.0) | job, consumidor ou comando; recusado durante uma requisição |
| Segredos da organização ou da instância | `secret_fields` | `AppSecretService().get(actor=None, name=...)` | `system_context` de uma organização (job, consumidor, verificador de webhook) |
| Credencial de um registro da app | (nenhum) | coluna `AppSecretField()` num modelo da app | o serviço da app grava; quem lê é o código da app |
| Webhooks recebidos | `inbound_webhooks` | `register_inbound_webhook("<app>.<código>", verifier, job)` | rota `/hooks/<org>/<app>/<código>/` e job da app |
| Links públicos | `public_links` | `register_public_link("<app>.<escopo>", handler)` e `PublicLinkService().issue(...)` | rota `/l/<org>/<token>/` sem conta |
| Email | (nenhuma) | `MailService().send(...)` | job do núcleo, com nova tentativa |

```python
# examples/notes/integrations.py (resumo)
class ProviderVerifier:
    def verify(self, request):  # InboundRequest: cabeçalhos, query e corpo; nunca a requisição Django
        secret = AppSecretService().get(actor=None, name="provider_token")
        expected = hmac.new(secret.reveal().encode(), request.body, hashlib.sha256).hexdigest()
        if secret is None or not hmac.compare_digest(expected, request.header("x-notes-signature")):
            raise InboundRejected("invalid_signature")
        return InboundEvent(event_id=request.json()["id"])

    def challenge(self, request):  # GET de confirmação da URL; None responde 404
        return request.query.get("challenge")


def process_provider(*, delivery_id):  # job run_as="system", owner_app="example_notes"
    delivery = InboundWebhookService().delivery(actor=None, delivery_id=delivery_id)
    link = PublicLinkService().issue(actor=None, scope="confirm", table_key="example_notes.note", ...)
    MailService().send(actor=None, to=..., subject=..., text=link.url, idempotency_key=f"provider:{delivery.sysid}")
    OutboundService().request(actor=None, method="POST", url="https://api.notes-provider.example/v1/acks", ...)
```

- **HTTP de saída.** Só os hosts (e portas) de `outbound_hosts`; qualquer outro é recusado antes do DNS (`Forbidden` `refused:host_not_declared`). Valem todas as proteções de `skeleton.common.outbound_http`: só HTTPS nas portas de `SKELETON_OUTBOUND_HTTP_PORTS` (`skeleton.E065` aponta uma porta declarada fora dela), endereços públicos (o nome que resolve para um IP privado é `refused:blocked_address`), redirecionamento devolvido como 3xx e nunca seguido, prazo e corpo limitados (`max_response_bytes` de 64 KiB por padrão e até 16 MiB, para o arquivo que um job baixa, #1463; `truncated=True` acima dele). A troca inteira termina em 20 segundos. Para um provedor que só responde depois de um trabalho longo, como um modelo de linguagem, o job passa `timeout_seconds`, de até 240 ([#1480](https://github.com/alaorneto/skeleton/issues/1480)): o núcleo mantém a transação do job aberta no banco durante a espera, e o prazo do job (`timeout_s`, 300 segundos por padrão) precisa caber a chamada e o resto do trabalho. O job guarda o arquivo baixado com `FileService.attach(actor=None)`, num registro de tabela da própria app. Falha de rede é `Unavailable("network_error")`, e o job tenta de novo. Dentro de uma requisição HTTP a chamada é recusada (`outbound_in_request`); `skeleton.W062` já avisa no código. Corpo e cabeçalhos nunca vão para o log.
- **Segredos da instância.** Alguns provedores assinam com um segredo que é da plataforma, não de cada cliente: o *app secret* de um app de mensageria que atende todas as organizações, o *verify token* do `GET` de confirmação. A app declara esse segredo com `"scope": "instance"` ([#1208](https://github.com/alaorneto/skeleton/issues/1208)), e o operador da plataforma o grava uma vez em **Plataforma › Aplicativos › app › Segredos da instância** (`/platform/apps/<app_label>/secrets/`), com autenticação recente. A organização não vê nem grava esse segredo: ele não aparece na tela de configuração dela, e `write_secrets` o recusa. A leitura é a mesma `AppSecretService().get`, com as mesmas regras: só a app dona, em `system_context` de uma organização onde ela está ativa, e o valor é o mesmo em todas. O nome é único entre os dois escopos, então um nome sempre indica um só segredo. A tabela é global (`sk_system.InstanceAppSecret`), cifrada com o mesmo `APP_SECRET_ENCRYPTION_KEYS` e rotacionada com ele.
- **Segredos.** O administrador da organização (`apps.manage`) grava cada segredo na tela de configuração da app, num campo que nunca mostra o valor (`SecretInput`); em branco mantém o gravado. O valor fica cifrado com `APP_SECRET_ENCRYPTION_KEYS` e a auditoria registra só que mudou (`[REDACTED]`). Só a app que o declarou o lê, em `system_context` da organização; `reveal()` dá o texto no momento do uso. Nunca ponha o texto em log, evento, mensagem de erro, URL ou nome de arquivo.
- **Credencial de um registro** (desde 0.29.0, [#1341](https://github.com/alaorneto/skeleton/issues/1341)). Quando o segredo é de cada registro e não da app (o token de cada conta que a pessoa liga a um provedor, a chave de cada certificado enviado), ele fica numa coluna do modelo da própria app: `provider_token = AppSecretField(blank=True, default="")`, importado de `skeleton.service_api.app_secrets`. O serviço da app grava o texto, que vai ao banco cifrado com `APP_SECRET_ENCRYPTION_KEYS` (a app nunca escolhe keyring; passar outro é `TypeError`); a leitura dá um `SealedSecret`, e o texto vazio fica vazio, sem exigir keyring. Declare a coluna em `TableSpec.sensitive_fields` (`skeleton.E026` reprova a ausência, e a auditoria grava só que mudou) e nunca em `read_fields`, num DTO, no valor inicial de um formulário ou numa exportação. A coluna entra em `rotate_encryption_keys --keyring APP_SECRET_ENCRYPTION_KEYS`, organização por organização, e em `skeleton.E027` quando o keyring está vazio com valor gravado ([rotação das chaves](maintenance.md#rotação-das-chaves-de-cifra)). O exemplo é `example_notes.Note.provider_token`.
- **Webhooks recebidos.** O job registrado precisa ser da própria app, `run_as="system"` (transacional) e de payload `{"delivery_id": "uuid"}`; `skeleton.E067` confere o par manifesto e registro. O fluxo da rota está em [webhooks recebidos por apps](webhooks.md#webhooks-recebidos-por-apps).
- **Página da app na organização** (desde 0.42.0, [#1486](https://github.com/alaorneto/skeleton/issues/1486)). Uma app com segredos da organização, webhooks recebidos ou `connection_steps` ganha em `/o/<org>/apps/<app_label>/admin/` o bloco **Como ligar**: os passos declarados, mais um para cada webhook e segredo que nenhum passo aponta; o endereço de cada webhook, com botão de copiar (ele não é segredo: quem aceita a chamada é o verificador da app); e o formulário da chave, com a versão do que está gravado. A situação vem só do que o núcleo guarda: falta a chave, chave gravada ou recebendo avisos (há uma entrega registrada). Ela não diz que o provedor aceitou a chave, o que só a app sabe, e nunca mostra o valor. Um segredo da instância não aparece ali.
- **Links públicos.** O handler recebe um `PublicLinkVisit` (organização, escopo, tabela, registro, método, campos do formulário) e devolve um `HttpResponse` ou um `PublicLinkPage`; nunca vê a requisição, a sessão nem um membro. Um GET não gasta uso; um POST cuja resposta não é erro gasta um, sob lock. Um escopo `"permanent": true` emite links sem validade que só respondem a GET; um escopo com `"query"` recebe esses parâmetros em `PublicLinkVisit.query`; e o handler que responde `PublicLinkDocument()` entrega o documento do núcleo anexado com `PublicLinkService().attach_document` (desde 0.33.0, [#1404](https://github.com/alaorneto/skeleton/issues/1404); a app de exemplo tem o escopo `verify`). Um escopo permanente com `"accepts_post": true` aceita POST sem gastar uso e para depois de `failure_limit` respostas 4xx na hora, com `PublicLinkVisit.failures_left` (desde 0.37.0, [#1453](https://github.com/alaorneto/skeleton/issues/1453); a app de exemplo tem o escopo `kiosk`). Um método `allow_external` da app dona do escopo emite o link no portal, para a pessoa que ele autorizou (desde 0.38.0, [#1457](https://github.com/alaorneto/skeleton/issues/1457), [portal](portal.md#superfícies-do-núcleo-para-os-recursos-da-própria-app-741)). `skeleton.E068` confere o par manifesto e handler. Regras completas em [controle de acesso](access-control.md#links-públicos-de-apps).
- **Email.** Um destinatário por mensagem, sem quebra de linha no endereço ou no assunto, idempotente pela chave da app ([notificações](notifications.md#email-enviado-por-apps)).
- **Testes.** `skeleton.testing.outbound.outbound_double()` troca o transporte de saída por respostas preparadas e bloqueia a rede no bloco: uma chamada não preparada ou um socket aberto reprova o teste com `NetworkAccessBlocked`. O CI nunca chama um serviço real. Cada requisição registrada diz em `client_certificate` se apresentou certificado de cliente (desde 0.36.0), nunca o PEM.

## Requisitos da instância

Uma app pode depender de algo que só quem opera a instância resolve: um chaveiro, o servidor de email, uma variável de ambiente, a credencial da plataforma num provedor. Declare isso em `runtime.requirements` ([#1546](https://github.com/alaorneto/skeleton/issues/1546)): sem a declaração, a falta aparece no meio da instalação ou no primeiro uso; com ela, aparece na prévia, com o motivo e o lugar onde se resolve.

```json
"requirements": [
  {"setting": "APP_SECRET_ENCRYPTION_KEYS", "reason": "Cifra o token de cada conta ligada ao provedor."},
  {"setting": "EMAIL_URL", "level": "recommended", "reason": "Envia os lembretes por email."},
  {"environment": "ACME_LAB_REGION", "reason": "Define a região do laboratório."},
  {"secret": "client_secret", "reason": "Autentica a plataforma no provedor."}
]
```

São de 1 a 16 itens, cada um com exatamente uma destas chaves, sem repetir:

| Chave | O que é | Como o agente confere |
|---|---|---|
| `setting` | Uma configuração da instância, pelo nome da variável, das que ficam vazias ou desligadas até alguém as definir (lista abaixo). | Está definida, no ambiente ou em **Configuração da instância**, e o catálogo aceita o valor. Uma chave liga/desliga precisa estar ligada. |
| `environment` | Uma variável de ambiente que é da app, fora do catálogo: maiúsculas, com o prefixo da app. Nomes do núcleo (`DJANGO_`, `SKELETON_`), do sistema e de credencial (`..._TOKEN`, `..._SECRET`, `..._PASSWORD`) são recusados. | Está definida e não vazia no serviço do agente. |
| `secret` | Um dos `secret_fields` da app com `"scope": "instance"`. | Não recusa: o segredo só pode ser gravado depois que a app existe. O plano avisa que falta informá-lo. |

- `setting` aceita os chaveiros `APP_SECRET_ENCRYPTION_KEYS`, `BILLING_ENCRYPTION_KEYS`, `FILES_STORAGE_ENCRYPTION_KEYS`, `IDENTITY_PROVIDER_ENCRYPTION_KEYS` e `INTEGRATION_ENCRYPTION_KEYS`; `EMAIL_URL`, `SKELETON_PUBLIC_URL`, `SKELETON_ORGANIZATION_BASE_DOMAIN`, `SKELETON_ORGANIZATION_CUSTOM_DOMAINS`, `SKELETON_BILLING_ENABLED`, `SKELETON_INSIGHTS_ENABLED`, `SKELETON_FILES_CLAMAV_ADDRESS`, `WEBPUSH_VAPID_PRIVATE_KEY_FILE` e `WEBPUSH_VAPID_SUBJECT`. Uma configuração que o núcleo já preenche sozinho (idioma, limites, segundo fator) não entra: ela pareceria ausente funcionando.
- `reason` é obrigatório (uma linha, até 300 caracteres) e é o que a pessoa lê na tela: diga para que a app usa aquilo, sem repetir o nome da variável.
- `level` é `required`, o padrão, ou `recommended`. O obrigatório ausente recusa o plano; o recomendado aparece como aviso. Use `required` só quando a app não funciona sem ele, porque ele também impede atualizar as outras apps da instância enquanto faltar.
- O manifesto nunca leva o valor, e nenhuma mensagem o mostra.
- `APP_SECRET_ENCRYPTION_KEYS` é exigido de toda app com `secret_fields` ou `inbound_webhooks`, declarado ou não. Declare mesmo assim, para dar o motivo. Uma app que só usa `AppSecretField` precisa declarar: `skeleton.W080` avisa quando falta.
- Na aplicação em execução, `check --deploy` avisa dos mesmos requisitos (`skeleton.W081`), e o registro da app os traz em `AppManifest.requirements`.

A mesma declaração serve à instalação pela suíte: cada membro diz o que precisa, e a prévia junta as apps que pedem a mesma coisa num item só. O que o agente faz com ela está em [requisitos e configuração](deployment.md#requisitos-e-configuração-1545-1546).

## Artigos de ajuda e central de Ajuda

Disponível desde 0.25.0 ([#1278](https://github.com/alaorneto/skeleton/issues/1278)). O cabeçalho de toda página tem o botão **Ajuda**, entre Tarefas e a conta, que abre a central de Ajuda da instância: a documentação de uso das apps, com busca, categorias e navegação por tópicos. O núcleo dá o botão, as rotas fixas e dois contratos; quem desenha a central é uma app (a first-party `skeleton_helpcenter`, [#1284](https://github.com/alaorneto/skeleton/issues/1284)).

**Publicar artigos.** A app declara `"help": {"root": "help"}` em `runtime` e entrega o diretório:

```text
help/
  index.json
  visao-geral.md
  criar-anotacao.md
```

```json
{
  "categories": [{"id": "primeiros-passos", "label": "Primeiros passos", "order": 10}],
  "articles": [
    {
      "slug": "visao-geral",
      "title": "Visão geral das anotações",
      "category": "primeiros-passos",
      "file": "visao-geral.md",
      "summary": "O que a app faz e por onde começar.",
      "keywords": ["anotação", "nota"],
      "audience": "member",
      "routes": ["example_notes:home"],
      "order": 10
    }
  ]
}
```

- **Categorias** (`id` em `[a-z0-9][a-z0-9-]{0,59}`, `label` até 80 caracteres, `order`) são compartilhadas: duas apps que declaram o mesmo `id` aparecem na mesma categoria, com o rótulo da primeira app (por label) e a menor ordem.
- **Artigos** (até 200 por app): `slug` único na app, `title` até 120 caracteres, `category` declarada no mesmo `index.json`, `file` com o `.md` diretamente no diretório, `summary` até 300, até 20 `keywords`, `audience` (`member`, o padrão, para quem é membro de uma organização onde a app está efetiva; `organization_admin`, só para quem administra uma organização onde a app está efetiva; `platform`, só para quem tem um papel da plataforma), até 20 `routes` e `order`.
- **Texto:** Markdown do [dialeto do núcleo](ui-design.md#texto-formatado-markdown), renderizado só no servidor por `skeleton.common.markdown.render_html`: sem HTML, imagens ou tabelas, links só `https://` ou caminhos locais. Os títulos viram os tópicos do artigo (`skeleton.common.markdown.headings` e `render_html(..., anchors=True)`).
- **Ajuda contextual:** `routes` são nomes de rota (`url_name`) das páginas que o artigo explica. Numa página assim, o botão Ajuda leva `?from=<nome da rota>` e a central mostra "Sobre a página em que você estava". Só um nome de rota que algum artigo declara passa; endereço ou nome desconhecido é ignorado, então o parâmetro nunca redireciona.
- **Nada além de dados:** o diretório tem só o `index.json` e os `.md` que ele nomeia; chave desconhecida, arquivo sobrando, link simbólico ou caminho para fora são recusados (`skeleton.E071`, `help_invalid`).

**Ler o catálogo.** `skeleton.system.help` é [superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps): `help_catalog()` devolve `HelpCatalog` (`categories`, `articles`, `article(key)`, `category(id)`, `route_keys`, `only(apps=..., audiences=...)`) com os artigos de todas as apps instaladas, lidos uma vez por processo; `effective_help_catalog(audiences=...)` mantém, dentro de uma organização, só as apps efetivas ali; `person_help_catalog(user)` (desde 0.28.0, [#1328](https://github.com/alaorneto/skeleton/issues/1328)) devolve o catálogo da pessoa, o que a Ajuda mostra em qualquer tela. Cada `HelpArticle` tem `key` (`<app_label>/<slug>`), app, título, categoria, resumo, palavras-chave, audiência, rotas, ordem e o Markdown em `body`.

**Registrar a central.** Uma única app registra a central no `ready()`:

```python
from skeleton.system.help import HelpCenter, register_help_center

register_help_center(
    HelpCenter(
        owner_app="skeleton_helpcenter",
        urls="skeleton.contrib.helpcenter.help_urls",  # montado em /o/<org>/help/, namespace "help"
        account_urls="skeleton.contrib.helpcenter.account_help_urls",  # /help/, namespace "account_help"
    )
)
```

- Cada módulo nomeia uma rota `home`, o destino do botão. O núcleo clona as rotas com uma guarda em cada view: na organização, login, contexto de tenant, a app dona efetiva ali (senão 404) e o MFA administrativo; em `/help/`, só login, no contexto global, como as páginas da conta. Com `account_urls`, `/platform/help/` e as páginas abaixo dele redirecionam para `/help/`, mantendo só `from` ([#1328](https://github.com/alaorneto/skeleton/issues/1328)). Uma central que declara só `platform_urls` (registrada antes de #1328) continua montada em `/platform/help/`, com a guarda de papel da plataforma e o botão só nas páginas da plataforma, como antes.
- Fora de uma organização (a conta, a lista de organizações e a plataforma), o botão leva a `/help/` sempre que a pessoa tem algum artigo para ler; dentro dela, a `/o/<org>/help/`.
- Sem central registrada, ou com a dona não efetiva na organização, não há botão e as rotas respondem 404.

**Uma Ajuda por pessoa.** Desde 0.28.0 ([#1328](https://github.com/alaorneto/skeleton/issues/1328)), a central mostra, em toda tela, os mesmos artigos para a mesma pessoa (`person_help_catalog`):

- `member`: os das apps efetivas em alguma organização de que ela é membro ativo, onde a central também está efetiva;
- `organization_admin`: os das apps efetivas em alguma organização que ela administra (`apps.manage` ou `members.manage`);
- `platform`: os de todas as apps instaladas, só para quem tem um papel da plataforma (quem vê "Administrar plataforma").

Uma requisição só lê uma organização, então as outras chegam por uma cópia: `HelpScope` (`skeleton/system/help_scope.py`, tabela operacional `sk_system_helpscope`), uma linha por membro e organização só com os rótulos das apps efetivas e se a pessoa administra ali, legível apenas pela própria pessoa (`own_rows`). O job `system.help_scope` a refaz por organização a cada hora e, com a central registrada, logo depois dos eventos `membership.created`, `membership.deactivated`, `app.enabled` e `app.disabled`; a linha de quem saiu é apagada. A organização da requisição é sempre lida na hora. A página nunca nomeia a organização de onde veio um artigo, e as fontes de artigos e os botões dos encaixes continuam só dentro da organização. Quem não está em nenhuma organização lê só os artigos `member` da app da central, que dizem como entrar em uma ([#1491](https://github.com/alaorneto/skeleton/issues/1491)).
- Uma segunda central diferente, uma dona que não é app instalada ou é biblioteca, e um módulo fora do pacote da dona são recusados e apontados por `skeleton.E072`.

**A central first-party.** A app de Suporte (`skeleton_helpcenter`, `org.skeleton.helpcenter`, [#1284](https://github.com/alaorneto/skeleton/issues/1284)), que dá o ícone Ajuda do cabeçalho, a base de conhecimento e a busca, é uma app (`bundled_app`), não biblioteca: tem telas. Ela é ligada por `SKELETON_BUNDLED_APPS=helpcenter` e é [ativa por padrão](#apps-first-party-ativas-por-padrão) ([#1327](https://github.com/alaorneto/skeleton/issues/1327)): instalada, nasce oferecida a todas as organizações e ligada em cada uma, e o administrador pode desligá-la. Mostra os artigos da [Ajuda da pessoa](#artigos-de-ajuda-e-central-de-ajuda) ([#1328](https://github.com/alaorneto/skeleton/issues/1328)), em `/o/<org>/help/` e em `/help/`, com categorias, sumário de tópicos, anterior e próximo da categoria, relacionados e busca por `POST` num índice em memória por processo (sem acento, sem maiúsculas, por prefixo, o título pesando mais que o texto). Uma app de organização constrói sobre ela sem importar código além do `service_api` ([API de serviços da central](../skeleton/contrib/helpcenter/docs/service-api.md)):

- `HelpService` (`categories`, `articles`, `article`, `search`, `contextual`) lê o catálogo da organização do contexto (apps efetivas ali e a audiência da pessoa ali), para ajuda dentro das telas da app;
- `register_article_source(ArticleSource(...))` acrescenta à página inicial e à busca artigos que a app guarda nas próprias tabelas (uma base de conhecimento da organização): a fonte roda no contexto de tenant, num savepoint, autoriza pela própria API de serviços, e a falha dela só omite o grupo dela;
- os encaixes `skeleton_helpcenter.help_actions` (botões da página inicial, como "Abrir chamado") e `skeleton_helpcenter.article_panels` (quadros ao lado do artigo) recebem contribuições só pelo nome;
- o provedor de busca global `skeleton_helpcenter.articles` leva os artigos à busca do cabeçalho.

## Canal de suporte da plataforma

Organizações falam com a plataforma por chamados de suporte guardados numa app, o **canal de suporte** ([#1283](https://github.com/alaorneto/skeleton/issues/1283); a app first-party é a de chamados, `skeleton_support`). O chamado é dado da organização e fica nas tabelas da app. O núcleo dá à app canal só o que ela não alcança sozinha: a fila da plataforma, que atravessa organizações, e um caminho auditado para a plataforma ler e responder um chamado ([decisão](access-control.md#decisão-suporte-da-plataforma)).

1. **Registro.** Em `AppConfig.ready()`, a app chama `register_support_channel(SupportChannel(owner_app="<app_label>", screen_id="<id>"))`, de `skeleton.service_api.platform_support`. `screen_id` é uma tela da plataforma da própria app (`administration.screens` com `scope: "platform"` e `kind: "custom"`): ela mostra a fila e cada chamado, pelos parâmetros `organization` e `ticket`, e é o destino do aviso da plataforma. Só há um canal por instalação; registro inválido ou repetido aparece no check `skeleton.E073`, sem derrubar a instância.
2. **Publicação.** A cada escrita de um chamado dirigido à plataforma, na mesma transação, a app chama `PlatformSupportService().publish(actor=..., ticket_id=..., code=..., title=..., status=..., awaiting=..., opened_at=..., priority=..., category=..., closed_at=...)`. `awaiting` diz quem deve agir (`platform`, `organization` ou `nobody`). O índice nunca recebe o texto, as mensagens nem as pessoas. Quando o chamado passa para a vez da plataforma, os administradores dela recebem o aviso `platform.support_ticket`, depois do commit.
3. **Fila.** Na tela da plataforma, `queue(actor=..., awaiting=..., include_closed=..., only_closed=..., cursor=...)`, `queue_totals(actor=...)` (quantos esperam cada lado, quantos são urgentes e desde quando) e `queue_entry(actor=..., organization_id=..., ticket_id=...)` leem o índice, só para o administrador da plataforma e fora de organização.
4. **Atendimento.** Para ler e responder um chamado, a tela abre `with in_organization(actor=request.user, organization_id=...)`: um `system_context(reason="platform:support")` para aquela organização, onde a app canal está efetiva. Lá dentro a app usa os próprios serviços com `actor=None` (ou o ator do contexto) e só toca chamados que o índice lista para a plataforma. Cada linha gravada é auditada com o administrador da plataforma como ator.

5. **Chamado já escrito** (desde 0.42.0). Com `SupportChannel(..., new_url_name="<app>:<rota>")`, a rota da organização que abre um chamado, telas do núcleo oferecem um chamado pronto, como o pedido de certificado de um [domínio próprio](organization-sites.md#domínio-próprio-passo-a-passo). A página recebe `?draft=<código>&ref=<sysid>`, nunca o texto, e o pede a `ticket_draft(actor=..., code=..., ref=...)`, no contexto de tenant da requisição; a resposta é `TicketDraft(subject, body)` ou `None` (código desconhecido, registro de outra organização ou pessoa sem permissão), e a pessoa confere antes de enviar.

Os testes usam a role runtime e trocam a app chamadora como em `tests/integration/test_platform_support_channel.py`.

**Os chamados first-party e as filas de atendimento.** A app Chamados (`skeleton_support`, `org.skeleton.support`, [#1285](https://github.com/alaorneto/skeleton/issues/1285)) é o canal registrado: uma app (`bundled_app`) ligada por `SKELETON_BUNDLED_APPS=support`, liberada pela plataforma e ativada pela organização. A administração da organização, e quem ela põe no grupo do perfil **Solicitantes à plataforma** ([#1329](https://github.com/alaorneto/skeleton/issues/1329); cada um acompanha só os que abriu), abre chamados para a plataforma (código `CH-<ano>-<número>` por organização, sem lacunas), a conversa e o ciclo de vida (aberto, em atendimento, aguardando a organização, resolvido, fechado, cancelado) correm pelo motor de fluxos, e a plataforma trata a fila na tela `queue` ([especificação](../skeleton/contrib/support/docs/spec.md)). Com a app de Suporte efetiva, os botões "Abrir chamado" e "Meus chamados" aparecem na página inicial dela. Uma app de organização monta o próprio atendimento sobre ela sem importar código além do `service_api` ([API de serviços dos chamados](../skeleton/contrib/support/docs/service-api.md)):

- `register_queue(QueueSpec(key="<app>.<nome>", owner_app="<app>", label=..., prefix="AB", categories=...))` em `ready()` cria uma fila da organização, numerada `AB-<ano>-<número>`; abre quem está no perfil **Solicitantes de atendimento** e responde quem está no grupo do perfil **Atendentes** (os perfis de acesso da app de chamados), enquanto a app dona da fila está efetiva;
- `SupportService` abre, lista, lê e conduz os chamados, sempre decidindo o lado do ator (quem abriu, atendente ou plataforma) e exigindo `expected_revision`;
- os eventos `skeleton_support.ticket_opened` e `skeleton_support.ticket_changed` levam código, fila, situação e quem deve agir, e o encaixe `skeleton_support.ticket_panels` recebe quadros abaixo da conversa.

## Visibilidade da app no menu

Uma entrada de menu da app (`runtime.navigation`) aparece para quem tem a permissão de tabela da entrada. Quando essa permissão não basta para dizer se a pessoa tem algo a usar na app (por exemplo, todos leem a tabela, mas só veem os registros concedidos a eles), a app registra um predicado em `ready()` (desde 0.16.0, [#1078](https://github.com/alaorneto/skeleton/issues/1078)):

```python
# acme_projects/apps.py, em ready()
from skeleton.system.navigation_visibility import register_navigation_visibility

from .service_api import ProjectService  # a API de serviços da própria app

# Aparece para quem pode criar projetos ou já tem algum projeto concedido.
register_navigation_visibility("acme_projects", lambda *, actor: ProjectService().has_access(actor=actor))
```

- `predicate(*, actor) -> bool` responde se as entradas da app aparecem para a pessoa; com `False`, elas saem do menu lateral e do bloco de aplicativos da página inicial. Sem predicado, nada muda.
- Só esconde: as páginas da app continuam decidindo o acesso no servidor, e a URL direta responde exatamente como antes. O predicado autoriza pela API de serviços da própria app, no contexto de tenant da requisição, nunca em `system_context`.
- Falha aberta: exceção, resposta que não é booleana ou consulta cancelada pelo orçamento de tempo (`statement_timeout` de 200 ms num savepoint) mostram as entradas, e o log registra só o `app_label` (`navigation_visibility_failed`, `navigation_visibility_slow`). O resultado é lido uma vez por requisição.

Quando só uma das entradas da app deve sumir, registre o predicado pela rota dela, no lugar do `app_label` (desde 0.42.0): `register_navigation_visibility("acme_projects:archive", ...)`. Para uma regra que é só uma permissão ou capacidade, prefira os campos `permission` e `capability` da entrada ([rotina e configuração](#rotina-e-configuração)), que não executam consulta.

### Número de pendências no menu

Uma entrada de menu pode levar o número do que espera a pessoa naquela tela (desde 0.42.0, [#1483](https://github.com/alaorneto/skeleton/issues/1483)). `skeleton.system.navigation_counts` é superfície pública e a app registra uma contagem por rota em `ready()`:

```python
from skeleton.system.navigation_counts import register_navigation_count

register_navigation_count("acme_orders:home", lambda *, actor: OrderService().pending(actor=actor))
```

- `count(*, actor) -> int | None` roda só quando o trilho é desenhado, como a pessoa da página e no contexto de tenant da requisição, nunca em `system_context`: autoriza pela API de serviços da app, como qualquer leitura. Conte só o que pede ação da pessoa, não o total de registros.
- Zero e `None` não desenham nada; acima de 9 aparece "9+". O número vai também em texto para quem ouve a página.
- Todas as contagens da página dividem 100 ms (`NAVIGATION_COUNTS_BUDGET_MS`), num savepoint: consulta acima do orçamento é cancelada. Recusa, erro ou resposta que não é inteiro tira só aquele número, com registro no log pelo `app_label` (`navigation_count_failed`, `navigation_counts_slow`).

As bibliotecas first-party (Calendário, Livro contábil) nunca aparecem no menu nem no bloco de aplicativos ([#1113](https://github.com/alaorneto/skeleton/issues/1113)): suas telas de configuração são abertas por Configuração › Aplicativos, com a linha "Usada por <apps>" listando as apps efetivas que dependem delas.

## Quadros do painel da organização

Uma app pode oferecer quadros para o painel inicial interno da organização ([páginas em blocos](ui-design.md#páginas-em-blocos)) registrando um `DashboardWidget` em `AppConfig.ready()` ([#620](https://github.com/alaorneto/skeleton/issues/620)). `skeleton.system.dashboard_widgets` é [superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps) expondo `DashboardWidget`, `register_dashboard_widget`, `HomeHeading` e `register_home_heading`. Exemplo completo do quadro `example_notes.recent` em `examples/notes`:

```python
# examples/notes/widgets.py
from django.utils.translation import gettext_lazy

from skeleton.system.dashboard_widgets import DashboardWidget, register_dashboard_widget

from .service_api import NoteService


def recent_context(*, request, actor):
    # Autoriza pela API de serviços da própria app: só o que o ator lê, default deny.
    return {"notes": NoteService().recent_notes(actor=actor, limit=5)}


RECENT = DashboardWidget(
    name="example_notes.recent",  # "<owner_app>.<slug>", slug [a-z0-9_]{1,40}
    owner_app="example_notes",  # app_label de quem registra (prefixo de name)
    label=gettext_lazy("Anotações recentes"),  # editor e título padrão do quadro
    template="example_notes/widgets/recent.html",
    context=recent_context,
    table_key="example_notes.note",  # porta opcional, como uma entrada de menu
    action="read",
)


def register():
    register_dashboard_widget(RECENT)  # chamado no NotesConfig.ready()
```

```django
{# examples/notes/templates/example_notes/widgets/recent.html #}
{% load i18n %}{% if notes %}<ul class="space-y-2 text-sm/6">{% for note in notes %}<li><a href="{% url 'web:record' organization_id 'example_notes.note' note.sysid %}">{{ note.title }}</a></li>{% endfor %}</ul>{% else %}<p class="text-sm/6 text-body-subtle">{% translate "Nenhuma anotação ainda." %}</p>{% endif %}
```

- **Nome e validação:** nome repetido com declaração divergente, slug inválido ou prefixo diferente de `owner_app` levanta `ImproperlyConfigured` no `ready()`. O check `skeleton.E045` recusa `owner_app` não instalada, `table_key` sem `TableSpec`, `action` inválida, template ausente ou `context` não chamável.
- **Visibilidade:** `visible_widgets(user)` retorna apenas quadros de apps efetivas na organização atual (instalada, disponível, ativa e com dependências; somente apps com manifesto) cuja porta o ator satisfaz (`(table_key, action)` ou `capability`). As permissões são consultadas em uma única query. A porta apenas oculta o quadro — nunca concede acesso, pois o `context` deve autorizar via API de serviços da própria app.
- **Renderização segura:** `skeleton.web.widgets.render_widget(request, widget)` executa `context` no contexto de tenant da requisição (nunca em `system_context`) dentro de um savepoint e renderiza o template da app com o dicionário retornado somado a `organization_id`, `widget` e `csrf_token`, sem processadores de contexto. Qualquer exceção degrada para o quadro neutro "Este quadro não está disponível agora." (erros inesperados são registrados por `log_internal_error` com classe e pilha sanitizada, sem a mensagem; recusas da API de serviços como `NotFound`, `Forbidden` e `Unavailable` não contam como erro interno), garantindo que nenhum quadro cause erro 500 na página.
- **Encaixe do núcleo** (desde 0.15.0, [#1055](https://github.com/alaorneto/skeleton/issues/1055)): o painel é o [encaixe](#encaixes-de-interface) `skeleton.dashboard` do núcleo (`kind="panel"`, `subject=("organization_id",)`, valor sempre tirado do contexto de tenant) e cada quadro registrado é também a contribuição equivalente, com o mesmo nome, app, rótulo, template e porta. `visible_widgets` e `render_widget` filtram e executam o quadro pelas regras dos encaixes, sem mudar o que a pessoa vê nem o número de consultas; o painel mostra no máximo 50 quadros por pessoa (`MAX_SLOT_LIMIT`). `python manage.py skeleton_slots` lista os quadros como contribuições de `skeleton.dashboard`. O nome do quadro ocupa o mesmo espaço dos nomes de contribuição: uma contribuição já registrada com esse nome recusa o quadro. Registre quadros sempre por `register_dashboard_widget`: uma contribuição feita com `contribute` a `skeleton.dashboard` não aparece no editor e é apontada por `skeleton.E056`.
- **Carregado depois da página** (desde 0.21.0, [#1166](https://github.com/alaorneto/skeleton/issues/1166)): `DashboardWidget.deferred` é `True` por padrão. O painel aplica o portão e desenha só o cartão com "Carregando…" ([regiões adiadas](ui-design.md#regiões-adiadas)); o `context` roda numa requisição própria, em `/o/<org>/dashboard/widgets/<nome>/` (`web:dashboard-widget`), que repete tudo: o nome existe, o quadro é adiado, a app está efetiva e a pessoa passa no portão (`visible_widgets`). Nome inexistente e quadro que a pessoa não vê respondem o mesmo 404, e a rota não aceita parâmetro algum. O `context` continua rodando no contexto de tenant da requisição, num savepoint, nunca em `system_context`, e continua autorizando pela API de serviços da app; uma falha ou o tempo esgotado aparecem só no próprio cartão. Use `deferred=False` apenas para um quadro que lê pouco e precisa aparecer junto com a página; o campo explícito exige `compatibility.skeleton` a partir de `DEFERRED_PANELS_CORE_MINIMUM` (0.21.0), conferido por `skeleton.E045`. Apps anteriores, que não declaram nada, passam a ter os quadros adiados sem mudança.
- **Uso no painel:** o administrador adiciona o quadro ao [início interno](ui-design.md#início-da-organização) em `/o/<org>/admin/pages/home/` (bloco `widget`). No painel, ele é exibido como cartão com `label` como título apenas para quem passa na porta. Desativar a app oculta o quadro sem invalidar a página, e religá-la o restaura.

### Regiões do Início

Um quadro com `region` (desde 0.42.0, [#1483](https://github.com/alaorneto/skeleton/issues/1483)) entra sozinho no Início de quem ele serve, sem que o administrador o publique:

| Região | Onde aparece | Moldura |
|---|---|---|
| `now` | No topo: o próximo passo da pessoa. Um por app; use [`now-panel.html`](ui-design.md#componentes-das-telas-de-trabalho) no template | nenhuma |
| `main` | Na coluna principal, antes dos blocos | cartão com `label` como título |
| `side` | Na coluna lateral, que só existe quando há o que mostrar nela | cartão com `label` como título |

```python
register_dashboard_widget(
    DashboardWidget(
        name="acme_orders.next",
        owner_app="acme_orders",
        label=_("Próxima entrega"),
        template="acme_orders/home/next.html",
        context=next_context,
        table_key="acme_orders.order",
        region="now",
        order=10,  # posição dentro da região; o padrão é 100
        visible=lambda *, actor: OrderService().delivers(actor=actor),  # só esconde
        deferred=False,
    )
)
```

- O portão e `visible(*, actor)` dizem para quem é o quadro; os dois só escondem, e o `context` continua autorizando pela API de serviços da app. Um `context` que devolve `None` (ou recebe uma recusa do serviço) não mostra nada: a região fica como se o quadro não existisse. Num quadro adiado (o padrão), o lugar já foi desenhado e a resposta vira a linha "Nada precisa de você agora."; por isso, decida em `visible` quando a pessoa não deve ver o quadro.
- Quando alguma app preenche `main` para a pessoa, o conteúdo dela substitui o [Início do núcleo](ui-design.md#início-do-núcleo) inteiro, com o destaque da tarefa atrasada. Só o que quem administra resolve (pedidos para entrar, fatura em atraso, convites vencidos) continua antes dele, com o título **Administração da organização**: não repita esses assuntos num quadro da app. Um quadro em `now` só tira o destaque do núcleo. Blocos que o administrador publicou continuam, depois dos quadros da região. Sem quadro em `main`, vale o Início do núcleo.
- `frame=False` deixa o quadro de `main` ou `side` sem o cartão em volta, só com o título: use quando o template desenha uma tabela, que já é o próprio cartão.
- Um quadro com região não aparece entre as escolhas do editor nem como bloco `widget`.
- O template recebe o `csrf_token` da página, então um quadro pode ter um formulário `POST` curto para uma rota da própria app.
- `register_home_heading("acme_orders", heading, order=100)` troca o título do Início: `heading(*, actor)` devolve `HomeHeading(title, line="")` (texto simples) ou `None` para deixar o título à próxima app e, por fim, ao núcleo. Roda junto com a página: leia pouco. Um erro custa só o título.
- `region` fora da lista, `order` que não é inteiro, `visible` não chamável e `compatibility.skeleton` que admite núcleo anterior a 0.42.0 são apontados por `skeleton.E045`.

### Seções e áreas da Configuração

Uma app (ou uma suíte, por qualquer das suas apps) pode ter a própria seção no trilho de Configuração, acima de **Pessoas e acesso**, com áreas cujas abas são telas de administração de uma ou mais apps (desde 0.42.0, piso `SETTINGS_AREAS_CORE_MINIMUM`; [#1483](https://github.com/alaorneto/skeleton/issues/1483)):

```json
"administration": {
  "settings_sections": [{"id": "orders", "label": "Pedidos", "order": 10}],
  "settings_areas": [
    {"id": "work", "label": "Trabalho", "section": "acme_orders.orders", "order": 10, "icon": "calendar", "description": "Prazos e etiquetas."}
  ],
  "sections": [{"id": "parameters", "label": "Parâmetros"}],
  "screens": [
    {"id": "deadlines", "section_id": "parameters", "label": "Prazos", "order": 10, "scope": "organization", "kind": "custom", "url_name": "acme_orders:deadlines", "organization_admin_only": true, "settings_area": "acme_orders.work"}
  ]
}
```

- O nome de uma seção ou área é `<app_label>.<id>`. Uma app de **outro pacote** põe a tela dela na mesma área com `"settings_area": "acme_orders.work"`, sem importar nem declarar dependência: é só um nome, como nos encaixes. Se a app dona da área não estiver efetiva na organização, a tela fica solta.
- As abas seguem o `order` das telas, de qualquer app; cada uma aparece só para quem passa na porta da tela, e uma área sem abas visíveis some. A tela inclui `components/settings-eyebrow.html` e `components/settings-tabs.html`, como as do núcleo, para mostrar as mesmas abas na mesma ordem.
- Uma tela sem `settings_area` (ou de área que ninguém declara) é aberta por **Configuração › Aplicativos** e pelo cartão da visão geral. Quem passa só na porta dela, sem `apps.manage`, a encontra no trilho, sob **Apps**.

## Encaixes de interface

Disponível desde 0.15.0 (epic [#1050](https://github.com/alaorneto/skeleton/issues/1050)). Um **encaixe** é um lugar reservado por uma app nas próprias telas: um destaque no cabeçalho de um registro, um aviso, um painel, uma ação, uma aba. Qualquer outra app o preenche com uma **contribuição** registrada só pelo nome do encaixe, sem importar a app dona e sem declará-la em `dependencies`: se a dona não estiver instalada ou efetiva na organização, a contribuição fica inerte. O núcleo filtra as contribuições (apps efetivas, porta, `visible`), executa cada uma isolada, desenha com os próprios componentes, checa as declarações e oferece um kit de testes.

`skeleton.system.slots` é [superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps) com `Slot`, `declare_slot`, `SlotContribution`, `contribute`, `Highlight`, `Notice` e `SlotItem`; `skeleton.web.slots` (com as tags `{% load skeleton_slots %}`) desenha o encaixe na tela dona. O caminho completo:

1. a app dona declara o `Slot` no `AppConfig.ready()` e escreve `{% render_slot %}` na tela ([declarar](#declarar-um-encaixe));
2. outra app registra a `SlotContribution` no `ready()` dela, só pelo nome ([contribuir](#contribuir-num-encaixe));
3. a cada requisição, o núcleo mostra à pessoa só o que ela pode ver ([regras de segurança](#regras-de-segurança-dos-encaixes));
4. `manage.py check` e `manage.py skeleton_slots` apontam e listam o que foi declarado ([diagnosticar](#diagnosticar-encaixes-e-contribuições));
5. `assert_slot_contract` prova a contribuição ([testar](#testar-uma-contribuição)).

Os nomes `orders` (dona de uma tela de cliente) e `crm` (que contribui nela) são ilustrativos; o [exemplo em `examples/notes`](#exemplo-em-examplesnotes) roda na suíte.

### Os cinco tipos

| Tipo | Quando usar | `context` devolve | A contribuição precisa de |
|---|---|---|---|
| `highlight` | Um número ou estado curto sobre o sujeito, no topo da tela ("Cliente desde 2019", "3 pedidos em aberto") | `Highlight` ou tupla de até três (`HIGHLIGHT_LIMIT`) | `context` |
| `notice` | Uma situação que pede atenção da pessoa (pendência, bloqueio, prazo) | `Notice` | `context` |
| `panel` | Um bloco com conteúdo próprio da app que contribui (uma lista curta, um resumo) | Um mapeamento, entregue ao `template` da contribuição | `context` e `template` |
| `action` | Um botão na barra de ações que abre uma tela da app que contribui (`method="get"`) ou envia um formulário a ela (`method="post"`) | `None`/`True` (habilitada) ou `False` (desabilitada) | `url_name`; `context` opcional |
| `tab` | Uma aba na navegação do registro que leva a uma página da app que contribui | `None`/`True` ou `False` | `url_name`; `context` opcional |

`None` num destaque, aviso ou painel significa "nada a mostrar agora". Os componentes de cada tipo (indicadores, mensagem, cartão, botões e links de aba) estão em [encaixes na interface](ui-design.md#encaixes-de-interface). Prefira o tipo mais simples: um destaque ou aviso não exige template e sai sempre no padrão visual do núcleo; use `panel` só quando o conteúdo não couber em até três indicadores.

### Declarar um encaixe

A app dona declara o encaixe no `AppConfig.ready()`:

```python
# applications/orders/apps.py, em OrdersConfig.ready()
from django.utils.translation import gettext_lazy

from skeleton.system.slots import Slot, declare_slot

declare_slot(
    Slot(
        name="orders.customer_highlights",  # "<owner_app>.<slug>", slug [a-z0-9_]{1,40}
        owner_app="orders",
        kind="highlight",  # highlight, notice, panel, action ou tab
        subject=("customer_id",),  # parâmetros que a tela passa, todos sysid (UUID) terminados em _id
        label=gettext_lazy("Destaques do cliente"),  # documenta o encaixe (listagem e introspecção)
        description=gettext_lazy("Indicadores curtos no topo da página do cliente."),
        audience="member",  # "member" (telas da organização) ou "external" (portal)
        limit=12,  # máximo de contribuições desenhadas, de 1 a 50 (MAX_SLOT_LIMIT)
    )
)
```

E a tela dona desenha o encaixe onde ele deve aparecer, passando o sujeito com os nomes de `subject`:

```django
{% load skeleton_slots %}
{% render_slot "orders.customer_highlights" customer_id=customer.sysid %}
```

- **Onde fica cada tipo:** destaques e avisos logo abaixo do cabeçalho da página; painéis no corpo; ações dentro da barra de ações (`div.toolbar`) do cabeçalho; abas dentro do `<nav class="link-tabs">` da tela, que o núcleo preenche só com os links. Sem contribuição visível, `render_slot` não escreve nada: para não deixar uma moldura vazia, `{% slot_items "orders.customer_highlights" customer_id=customer.sysid as itens %}{% if itens %}…{% render_slot … %}…{% endif %}` testa antes de desenhar, sem executar o `context` de novo.
- **Leiaute próprio:** `slot_items` entrega os `SlotItem` (`contribution`, `data`, `urls`, `url`, `enabled`) para uma tela que desenhe por conta própria; em Python, `skeleton.web.slots.resolve_slot(request, nome, **sujeito)` e `render_slot_html` fazem o mesmo. O resultado fica guardado na requisição para o mesmo encaixe, pessoa e sujeito.
- **Sujeito:** só `UUID`s (`sysid`) com exatamente os nomes de `Slot.subject`; nunca código comercial, email ou outro dado pessoal. Sujeito que não confere é erro de programação da tela dona (`ValueError`), nunca escolha do cliente.
- **Contrato público:** nome, tipo e `subject` de um encaixe são contrato da app dona, como um método da [API de serviços](service-api.md): renomear ou mudar o sujeito desliga em silêncio as contribuições existentes (só `skeleton.W056` no modo estrito as aponta), então exige versão *major*, precedida de depreciação. Documente os encaixes da app (nome, tipo, sujeito, onde aparecem) em `documentation_root`, ao lado da API de serviços.
- **Registro:** nome fora do formato ou que não começa com `owner_app` e outro objeto com um nome já registrado levantam `ImproperlyConfigured` no `ready()`; o mesmo objeto de novo é aceito.
- **Encaixes do núcleo:** o núcleo declara quatro encaixes de membro. Nos três primeiros, o sujeito é `("organization_id",)`, tirado sempre do contexto de tenant da requisição, nunca do cliente:
  - `skeleton.dashboard` (`panel`, limite 50): o painel inicial da organização, que recebe quadros só por `register_dashboard_widget` ([quadros do painel](#quadros-do-painel-da-organização));
  - `skeleton.header` (`action`, limite 3, desde 0.25.0, [#1289](https://github.com/alaorneto/skeleton/issues/1289)): atalhos só de ícone no cabeçalho da organização, à esquerda de Notificações e separados por um divisor; exige `icon` ou `icon_svg` e `method="get"`;
  - `skeleton.user_menu` (`action`, limite 5, desde 0.25.0, [#1289](https://github.com/alaorneto/skeleton/issues/1289)): atalhos com ícone e rótulo no menu da conta, logo depois de "Minha conta"; aceita `icon` ou `icon_svg` (padrão `apps`) e exige `method="get"`.
  - `skeleton.member_leaving` (`notice`, limite 8, `subject=("membership_id", "user_id")`, desde 0.42.0, [#1485](https://github.com/alaorneto/skeleton/issues/1485)): o que fica pendente no aplicativo quando alguém sai da organização, na tela de remover a pessoa. Devolva um `Notice` só quando houver algo pendente ("3 reuniões marcadas com ela"), com a contagem lida pela própria API de serviços, que autoriza o ator. A contribuição só informa: nada é transferido por ela, e num núcleo anterior ela fica inerte.

  Contribuições a `skeleton.header` ou `skeleton.user_menu` exigem `compatibility.skeleton` a partir de `SHELL_SLOTS_CORE_MINIMUM` (0.25.0, em `skeleton.system.shell_slots`), não funcionam em bibliotecas (`skeleton.E056`) e não aparecem fora de uma organização (`/`, `/profile/`, `/platform/`) nem no portal. Como o `visible` desses atalhos roda em toda página da organização, mantenha-o barato (ou memoizado na requisição com `request_memo`). Exemplo:

  ```python
  contribute(
      SlotContribution(
          slot="skeleton.header",
          name="support.inbox_shortcut",
          owner_app="support",
          label=gettext_lazy("Atendimentos"),
          url_name="support:inbox",
          icon="inbox",  # conceito de skeleton.common.icons.CONCEPT_ICONS (ou icon_svg da app)
          table_key="support.conversation",
      )
  )
  ```

### Contribuir num encaixe

Outra app registra a contribuição no `ready()` dela, só pelo nome do encaixe:

```python
# applications/crm/apps.py, em CrmConfig.ready()
from django.utils.translation import gettext_lazy

from skeleton.system.slots import Highlight, SlotContribution, contribute

from .service_api import LoyaltyService  # a API de serviços da própria app, nunca a da dona


def loyalty(*, request, actor, customer_id):
    # Autoriza pela API de serviços da própria app (default deny); NotFound esconde a contribuição.
    membership = LoyaltyService().membership(actor=actor, customer_id=customer_id)
    if membership is None:
        return None  # nada a mostrar para este cliente
    return Highlight(
        label=gettext_lazy("Cliente desde"),
        value=membership.since.year,
        tone="info",  # neutral, info, success, warning ou danger
        href_name="crm:membership",  # rota da própria app, com namespace
        href_args=("customer_id",),  # só valores do sujeito entram no link
    )


contribute(
    SlotContribution(
        slot="orders.customer_highlights",  # o encaixe, como texto: não precisa existir
        name="crm.loyalty",  # "<owner_app>.<slug>" de quem contribui
        owner_app="crm",
        label=gettext_lazy("Fidelidade"),
        order=50,  # menor primeiro; empate pelo nome
        context=loyalty,
        table_key="crm.membership",  # porta opcional: (table_key, action) ou capability
        action="read",
    )
)

# Uma aba que leva a uma página do crm; sem context, só a porta decide se ela aparece.
contribute(
    SlotContribution(
        slot="orders.customer_tabs",
        name="crm.history",
        owner_app="crm",
        label=gettext_lazy("Fidelidade"),
        url_name="crm:customer-history",  # recebe organization_id e customer_id
        table_key="crm.membership",
    )
)
```

- **`context(*, request, actor, **sujeito)`** devolve o dado do tipo ([tabela acima](#os-cinco-tipos)) e lê só pela API de serviços da própria app, sem efeitos colaterais: ele roda a cada desenho da página. Num `panel`, o mapeamento devolvido chega ao `template` da contribuição somado a `organization_id`, `slot`, `contribution` e `csrf_token` (desde 0.42.0, [#1498](https://github.com/alaorneto/skeleton/issues/1498)): um `<form method="post">` do painel leva `{% csrf_token %}` como em qualquer página.
- **`visible(*, actor, **sujeito)`** é opcional e só esconde (por exemplo, quando o cliente não tem cartão). A **porta** (`table_key` com `action`, ou `capability`) funciona como a de uma entrada de menu: lida uma vez por requisição, também só esconde.
- **Links:** `href_name` (destaque e aviso) e `url_name` (ação e aba) são nomes completos de rota da app que contribui, com o namespace (num encaixe `external`, o do portal da app, `"crm_portal:card"`). O núcleo os resolve com `reverse` passando só a organização do contexto (`organization_id`) e valores do sujeito: os nomeados em `href_args` ou, numa ação ou aba, todos os do encaixe; por isso a rota de uma ação ou aba recebe exatamente `organization_id` e os parâmetros do `subject`. Um nome em `href_args` fora do sujeito é recusado, e nada além desses valores entra na URL.
- **Ação com `method="post"`:** sai como formulário com CSRF; a view de destino é da app que contribui e reautoriza a operação, como qualquer `POST`.
- **Ícone (`icon` e `icon_svg`, desde 0.25.0, [#1289](https://github.com/alaorneto/skeleton/issues/1289)):** campos opcionais de `SlotContribution` (nunca os dois juntos; `contribute` recusa ambos com `ImproperlyConfigured`). `icon` nomeia um conceito de `skeleton.common.icons.CONCEPT_ICONS`; `icon_svg` aponta para um ícone de traço 24×24 dentro do pacote da app, validado e reconstruído como os ícones do menu (`skeleton.system.app_icons`, regra "um conceito, um ícone" entre menu e atalhos: o mesmo SVG na entrada de menu e no atalho da mesma app é aceito; o de outra app é recusado). Obrigatório em `skeleton.header`, opcional em `skeleton.user_menu` e aceito (ignorado pelo desenho) nos demais encaixes.
- **Registro:** `contribute` recusa nome fora do formato ou fora de `owner_app`, outro objeto com um nome registrado, `method` diferente de `get`/`post`, `order` não inteiro, `context` ou `visible` não chamáveis, `template` que não termina em `.html` e `icon` junto com `icon_svg`, mas não exige o encaixe declarado.

### Contribuir para uma app que pode não estar instalada

Uma app que estende vários produtos contribui nos encaixes de todos eles sem depender de nenhum: a contribuição cita o encaixe só como texto, nunca importa a app dona e não a declara em `dependencies` (importar o `service_api` da dona exigiria a dependência, `skeleton.E019`).

- **Dona ausente ou desligada:** se nenhuma app instalada declara o encaixe, a contribuição fica registrada e inerte; ela aparece no dia em que a dona for instalada e ficar efetiva na organização, sem nova versão de quem contribui. Na organização em que a dona estiver desativada, o encaixe some com as contribuições.
- **Checks:** o `skeleton.E056` só checa contribuições a encaixes declarados nesta instalação; uma contribuição a encaixe ausente não gera erro, porque é uso legítimo. Para pegar um nome digitado errado em desenvolvimento ou na CI, ligue `SKELETON_SLOTS_STRICT = True`, que avisa com `skeleton.W056`, e teste a contribuição com o kit numa instalação que tenha a dona.
- **Dados:** o sujeito é só um `sysid` da dona. O `context` não lê a tabela da dona: procura os próprios dados por essa chave (por exemplo, a `Membership` do `crm` guarda o `customer_id`), sempre pela API de serviços da própria app, filtrando pela organização do contexto. Um `sysid` que não existe ou é de outra organização deve se comportar como "nada a mostrar" (`None` ou `NotFound`), nunca vazar dados.

### Regras de segurança dos encaixes

- **A porta e `visible` apenas ocultam.** Quem decide o que a pessoa vê é o `context`, pela API de serviços da própria app (`authorized_queryset`, `require_record_action`, capacidades), com default deny. Uma contribuição sem porta cujo `context` não pergunta à API de serviços aparece para todos: o kit reprova esse defeito.
- **Nada em `system_context`.** Cada `context` roda no contexto de tenant da requisição (num encaixe `external`, no contexto do portal, com métodos `@service_method(allow_external=True)`; veja [acesso externo](access-control.md#acesso-externo-portal)), num savepoint, e nunca troca de organização.
- **Sujeito e links só com `sysid`.** Nenhum dado pessoal circula pelo encaixe; os links levam só a organização e os valores do sujeito, e a rota de destino reautoriza.
- **Texto escapado.** Rótulos, valores e textos devolvidos são escapados pelos componentes do núcleo; o template de um `panel` segue as regras de templates de app ([interface](ui-design.md)), sem script inline nem estilo embutido.
- **Falha isolada.** `PermissionDenied`, `NotFound`, `Forbidden` e `Unavailable` escondem a contribuição sem log; outra exceção, retorno fora do tipo ou link que não resolve escondem a contribuição (no `panel`, a caixa neutra "Este conteúdo não está disponível agora.") e registram `slots.contribution_failed` com classe e pilha sanitizada, sem a mensagem. Uma exceção em `visible` registra `slots.visible_failed`. Nenhuma contribuição derruba a tela dona com erro 500.
- **Custo fixo.** Permissões, capacidades e estados das apps são lidos uma vez por requisição, qualquer que seja o número de encaixes na tela; cada `context` roda uma vez por encaixe, pessoa e sujeito.
- **Um savepoint por encaixe** ([#1333](https://github.com/alaorneto/skeleton/issues/1333)). Os `visible` de um encaixe rodam num só savepoint, e os `context` também, em vez de um por contribuição (cada savepoint custa duas instruções, `SAVEPOINT` e `RELEASE`). Se uma contribuição levanta uma exceção que não é recusa, ou deixa a transação da página quebrada (um erro de banco que a app engoliu fora de um savepoint próprio), o savepoint do encaixe volta, com o que as contribuições antes dela gravaram, e o encaixe roda de novo com um savepoint por contribuição, onde a falha é registrada uma vez e escondida como sempre. Por isso um `context` ou `visible` pode rodar duas vezes na mesma requisição quando outra contribuição do encaixe falha: ele só lê, ou grava o que pode gravar de novo (uma linha de trilha deduplicada), e nunca faz efeito fora do banco. `request_memo` não guarda nada depois de uma gravação de registro, então nenhuma leitura sobrevive ao rollback.

### Painéis adiados

Um `panel` que pode demorar (uma agregação, uma leitura grande) declara `SlotContribution(..., deferred=True)` (desde 0.21.0, [#1166](https://github.com/alaorneto/skeleton/issues/1166)). Contribuições são síncronas por padrão; só painéis de encaixes de membros (`audience="member"`) podem ser adiados, e `skeleton.E056` recusa `deferred` em outro tipo, em encaixe do portal ou numa app cujo `compatibility.skeleton` admite núcleo anterior a `DEFERRED_PANELS_CORE_MINIMUM` (0.21.0).

- **Na página:** o encaixe aplica o filtro de sempre (apps efetivas, portão, `visible`) e desenha a moldura com o rótulo e uma [região adiada](ui-design.md#regiões-adiadas) com "Carregando…"; o `context` não roda. A região é desenhada sem os processadores de contexto do casco ([#1333](https://github.com/alaorneto/skeleton/issues/1333)): adiar um painel não acrescenta consulta à página.
- **Na rota:** `/o/<org>/slots/<encaixe>/<contribuição>/?<sujeito>` (`web:slot-panel`, montada por `skeleton.web.slots.slot_panel_url`) recebe só a organização, os dois nomes e os `sysid` do sujeito, exatamente pelos nomes de `Slot.subject`; qualquer outro parâmetro, valor repetido ou que não é UUID responde 404. A rota repete o filtro e roda o `context` como `panel_html`, no contexto de tenant da requisição e num savepoint. Uma recusa da API de serviços da app responde o mesmo 404 de um nome inexistente; `None` responde vazio e a moldura some; outra exceção mostra a caixa neutra só nessa moldura.
- **Em telas com layout próprio:** `{% slot_items %}` devolve o item adiado com `data=None` e `deferred_url`; desenhe a região com `{% slot_panel_region item %}`.
- **Em testes:** `resolve_slot(..., load_deferred=True)` e `render_slot_html(..., load_deferred=True)` rodam o painel adiado no lugar, como o kit faz nos passos 1 a 5.

### Diagnosticar encaixes e contribuições

- **Checks:** `python manage.py check` aponta encaixes incoerentes (`skeleton.E055`: app dona, tipo, `audience`, `subject`, `limit`) e contribuições que não cabem num encaixe declarado nesta instalação (`skeleton.E056`: parte incompatível com o tipo, template inexistente, `url_name` que não resolve com `organization_id` e o `subject`, tabela e ação da porta, contribuição direta a `skeleton.dashboard`, e nos atalhos `skeleton.header`/`skeleton.user_menu` `method="post"`, ícone ausente no cabeçalho, ícone inválido ou repetido de outra app e piso `compatibility.skeleton` abaixo de 0.25.0); `skeleton.W056` só com `SKELETON_SLOTS_STRICT = True` ([referência dos checks](checks.md)).
- **Listagem:** `python manage.py skeleton_slots [--app <label>] [--json]` lista cada encaixe com dono, tipo, `audience`, `subject` e limite, e as contribuições em ordem de desenho (nome, app, `order`), marcando como inertes as de encaixes que nenhuma app instalada declara; com `--app`, mostra os encaixes da app (com todas as contribuições) e só as contribuições dela nos demais. O comando lê apenas o registro do processo: não consulta o banco nem executa `context` ou `visible`. Na API de serviços, `skeleton.service_api.inspection.app_slots()` devolve o mesmo por app (`AppSlots`). Com o exemplo ligado:

  ```text
  example_notes.note_highlights  owner example_notes, highlight, member, subject note_id, limit 6
      100  example_notes.freshness  (example_notes)
  skeleton.dashboard  owner skeleton, panel, member, subject organization_id, limit 50
      100  example_notes.recent  (example_notes)
  skeleton.header  owner skeleton, action, member, subject organization_id, limit 3
    (no contributions)
  skeleton.member_leaving  owner skeleton, notice, member, subject membership_id user_id, limit 8
  skeleton.user_menu  owner skeleton, action, member, subject organization_id, limit 5
    (no contributions)
  ```

- **Por que a contribuição não aparece:** confira, nesta ordem, se o encaixe está declarado (a listagem não marca a contribuição como inerte); se as duas apps estão efetivas na organização; se a pessoa passa na porta e o `visible` é verdadeiro; se o encaixe está na audiência certa (membro ou portal); se `Slot.limit` não cortou a lista; se o `context` devolveu `None` ou foi recusado pela API de serviços; e, nos logs, os eventos `slots.contribution_failed`, `slots.visible_failed` e `slots.incompatible_contribution` com o nome da contribuição.

### Testar uma contribuição

`skeleton.testing.slots.assert_slot_contract` prova, em PostgreSQL com a role runtime, o contrato mínimo de uma contribuição: checks, quem pode vê, default deny, app que contribui e app dona desativadas, isolamento A/B, `context` que lança sem derrubar a página e links só com `sysid` ([testar contribuições em encaixes](testing.md#testar-contribuições-em-encaixes)). As duas apps ficam abertas e ativas em A e B, e o `subject_factory` cria o sujeito em cada organização:

```python
from skeleton.testing.applications import activate_app, open_app
from skeleton.testing.service_api import build_service_scenario
from skeleton.testing.slots import SLOT_CONTRACT_STEPS, assert_slot_contract


def test_loyalty_highlight(skeleton_db):
    scenario = build_service_scenario(Membership, slug="crm-loyalty")  # a tabela da app que contribui
    for label in ("orders", "crm"):
        open_app(label)
        for organization in (scenario.a, scenario.b):
            activate_app(label, organization.pk)
    steps = assert_slot_contract(
        "crm.loyalty",
        scenario=scenario,
        subject_factory=lambda organization: {"customer_id": make_membership(scenario, organization).customer_id},
        allowed_actor=scenario.member,
        denied_actor=scenario.denied,
    )
    assert steps == tuple(SLOT_CONTRACT_STEPS)  # num painel adiado: (*SLOT_CONTRACT_STEPS, *DEFERRED_PANEL_STEPS)
```

Para testar a contribuição a uma app que não é dependência, rode o teste num projeto (ou no [projeto hospedeiro](testing.md#projeto-hospedeiro-para-apps-em-repositório-próprio)) que instale as duas, ou registre no próprio teste uma app de fixture como dona e declare nela um `Slot` com o mesmo nome dentro de `isolated_slots()`, como faz `tests/integration/test_slots_kit.py`. `resolve_slot_for` e `render_slot_for` resolvem ou desenham o encaixe como uma pessoa, para conferir o HTML.

### Exemplo em `examples/notes`

A app de exemplo declara um encaixe e contribui nele (`examples/notes/slots.py`, chamado pelo `NotesConfig.ready()`):

```python
NOTE_HIGHLIGHTS = Slot(
    name="example_notes.note_highlights",
    owner_app="example_notes",
    kind="highlight",
    subject=("note_id",),
    label=gettext_lazy("Destaques da anotação"),
    description=gettext_lazy("Indicadores curtos no topo da página de uma anotação."),
    limit=6,
)


def freshness(*, request, actor, note_id):
    note = NoteService().get_note(actor=actor, note_id=note_id)  # NotFound hides the contribution.
    days = max((timezone.now() - note.updated_at).days, 0)
    stale = days >= STALE_AFTER_DAYS
    return Highlight(
        label=gettext("Atualizada há"),
        value=days or gettext("menos de 1"),  # "Atualizada há menos de 1 dia" on the day of the change
        unit=ngettext("dia", "dias", days or 1),
        tone="warning" if stale else "neutral",
        detail=gettext("Considere revisar o conteúdo.") if stale else "",
    )


FRESHNESS = SlotContribution(
    slot=NOTE_HIGHLIGHTS.name,
    name="example_notes.freshness",
    owner_app="example_notes",
    label=gettext_lazy("Atualização"),
    context=freshness,
    table_key="example_notes.note",
    action="read",
)
```

A página da nota (`/o/<org>/apps/example_notes/notes/<sysid>/`, rota `example_notes:note`, aberta pelo título na página inicial da app) desenha o encaixe em `examples/notes/templates/example_notes/note.html` com `slot_items` e `render_slot`, e mostra "Atualizada há N dias" a quem pode ler a nota (em tom de atenção depois de 90 dias). Outra app poderia contribuir no mesmo encaixe só pelo nome `example_notes.note_highlights`. `tests/integration/test_notes_slot_example.py` aplica `assert_slot_contract` à contribuição e confere a página.

## Assistente de configuração da organização

Apps podem contribuir passos para o **assistente de configuração da organização** (desde 0.18.0, [#1106](https://github.com/alaorneto/skeleton/issues/1106)): uma sequência guiada que reúne os cadastros iniciais das apps efetivas na organização, sem misturar regras de domínio no núcleo.

### Registrar um passo

No `AppConfig.ready()` da app, chame `register_setup_step` (`skeleton.system.setup_wizard`, [superfície pública](service-api.md#superfícies-públicas-do-núcleo-para-apps)):

```python
from django.utils.translation import gettext_lazy as _

from skeleton.system.setup_wizard import SetupStep, register_setup_step

register_setup_step(
    SetupStep(
        code="acme_rooms.rooms",
        owner_app="acme_rooms",
        order=100,
        label=_("Salas"),
        description=_("Cadastre ao menos uma sala onde as reuniões acontecem."),
        url_name="acme_rooms:setup-rooms",
        is_done=has_any_room,
    )
)
```

- `code` tem a forma `<app_label>.<nome>` (único no processo); `owner_app` precisa coincidir com o prefixo de `code` e ser uma app instalada (`skeleton.E060`).
- `order` é um inteiro que define a sequência global entre todas as apps efetivas (empate desempata por `code`). Passos de apps indisponíveis ou desativadas na organização não entram na trilha.
- `url_name` é uma rota de organização (`organization_id`) no namespace `<owner_app>:` validada no startup por `skeleton.E060`.
- `is_done(actor)` roda no contexto de tenant da requisição, isolado em savepoint e **nunca** em `system_context`; deve consultar os serviços da própria app com o `actor` recebido. Em caso de exceção, falha fechado (`False`) e registra `setup_wizard_step_check_failed` sem quebrar a tela.
- Os passos desbloqueiam em sequência: ficam navegáveis os passos concluídos (`done=True`) e o primeiro pendente (`current=True`); passos posteriores permanecem bloqueados (`unlocked=False`).
- Para consultar o progresso em código, use `SetupWizardService().progress(actor=actor)` ([catálogo do núcleo](service-api.md#setupwizardservice)).

### View e moldura do passo

A rota da app autoriza a requisição normalmente (por exemplo, `@tenant_page(capability="apps.manage")` e checagem da app ativa) e chama `setup_step_context(request, organization_id, "acme_rooms.rooms")` (`skeleton.web.setup_wizard`):

```python
from django.http import HttpResponseRedirect
from django.shortcuts import render

from skeleton.web.setup_wizard import setup_step_context
from skeleton.web.views import tenant_page


@tenant_page(capability="apps.manage")
def setup_rooms(request, organization_id):
    frame = setup_step_context(request, organization_id, "acme_rooms.rooms")
    if isinstance(frame, HttpResponseRedirect):
        return frame
    return render(request, "acme_rooms/setup_rooms.html", {**frame, "form": form})
```

- Se o passo ainda estiver bloqueado (há passo anterior pendente), `setup_step_context` devolve um `HttpResponseRedirect` redirecionando para o primeiro passo pendente.
- O template do passo estende `skeleton/web/setup_wizard_step.html` e preenche o bloco `wizard_body` com o formulário de verdade, herdando a trilha `components/flow-steps.html`, o título e o resumo do passo.
- O rodapé padrão (`wizard_footer`) traz **Voltar** e **Fazer depois** (desde 0.42.0, [#1486](https://github.com/alaorneto/skeleton/issues/1486)): deixar para depois não grava nada e leva ao Início, que continua mostrando o passo pendente. Para pôr o botão de salvar na mesma linha, preencha o bloco com `{% include "skeleton/web/components/wizard-actions.html" with form_id="setup-rooms" submit_label=_("Salvar e continuar") %}`, onde `form_id` é o `id` do formulário do passo.
- O núcleo expõe `/o/<org>/setup/` (`web:organization-setup`, exigindo `apps.manage`), que redireciona ao primeiro passo pendente (ou ao primeiro passo se tudo estiver pronto), exibe o cartão **"Passo N de M"** na página inicial enquanto `ready` for `False` (somente para quem pode configurar e com passos pendentes) e mostra **"Configuração inicial"** em **Configuração › Aplicativos** enquanto houver ao menos um passo efetivo.
- **Passo Equipe, do núcleo** (desde 0.42.0, [#1486](https://github.com/alaorneto/skeleton/issues/1486)): depois dos passos das apps vem `/o/<org>/setup/team/` (`web:setup-team`), só para quem também tem `invitations.manage`. É um formulário com várias linhas de e-mail e papel; cada linha é um convite de `issue_invitation`, com as mesmas regras de papel, vaga e convite pendente, e uma linha recusada volta com o motivo enquanto as outras já saíram. O passo é opcional: conta no "Passo N de M", mas não bloqueia os outros, não muda `ready` e não aparece em `SetupWizardService`, que responde só pelos passos das apps.
- Em testes, isole o registro com `skeleton.testing.registries.isolated_setup_steps()`.

## Permissões e fluxo HTML

Bootstrap e sincronização garantem automaticamente `TablePermission` para `organization_admin` em tabelas expostas; o papel `member` não recebe concessões automáticas. Para conceder acesso a outros usuários, acesse `/o/<org>/access/roles/`, crie um papel, atribua as ações desejadas (`read`, `create`, `update`, `delete`, `restore` e, se aplicável, `manage_access` e `audit`) em `table-permissions` e vincule pessoas via `MemberRole` ou `GroupRole` + `GroupMember`. Todas essas operações exigem administração da organização e, em produção, MFA.

Fluxo ponta a ponta na interface HTML:

1. faça login real em `/accounts/login/`;
2. acesse o painel `/o/<org>/` e descubra as tabelas disponíveis em `/o/<org>/catalog/`;
3. abra a listagem `/o/<org>/tables/example_notes.note/`;
4. crie uma anotação em `/o/<org>/tables/example_notes.note/new/` com `code`, `title` e `body` (CSRF obrigatório; nasce com `owner=ator` e `visibility=private`);
5. consulte o detalhe em `.../<sysid>/` e edite em `.../<sysid>/edit/` (formulário inclui campo oculto de revisão);
6. gerencie o compartilhamento em `.../<sysid>/access/` (`owner`, `visibility` e `owning_group`, exigindo `manage_access` + propriedade ou administração);
7. exclua logicamente em `.../<sysid>/delete/` e restaure em `.../<sysid>/restore/` via POST com revisão (`GET` nunca altera estado; tombstones saem da lista viva);
8. confira o histórico em `/o/<org>/audit/`, onde `body` aparece redigido e contagem e listagem respeitam a autorização.

As páginas de erro do Django (`400.html`, `403.html`, `403_csrf.html`, `404.html` e `500.html`) vêm do núcleo (`skeleton/web/templates/`) e estendem `skeleton/web/error_base.html` ([interface](ui-design.md#páginas-de-erro)). Um projeto derivado pode sobrescrevê-las colocando arquivos de mesmo nome em `templates/` na raiz do projeto (lembrando que `500.html` não pode usar `{% url %}` nem variáveis de contexto). Erros operacionais em views devem usar `skeleton.web.errors.error_response`, nunca `render` direto com `error.html`. Fora as páginas de erro, nunca sobrescreva os templates do shell do núcleo (`skeleton/web/base.html`, `error_base.html`, `platform/base.html`, `skeleton/portal/base.html`, `skeleton/email/base.html`, `account/base_entrance.html`, `account/base_manage.html`): `manage.py check` alerta com `skeleton.W046` porque cópias locais deixam de receber evoluções do núcleo. A marca é configurada em [aparência da instância](appearance.md), e temas seguem [criar e publicar um tema](themes.md).

A interface exibe apenas os botões autorizados, mas o servidor revalida todas as ações. Um membro comum que ganha leitura via visibilidade `organization` continua sem permissão de escrita. Novos relacionamentos de negócio exigem `PROTECT`, guarda de mesma organização e seletor autorizado de FK.

### Partes lentas de uma tela da app

O que pode atrasar uma tela da app (uma agregação grande, um cálculo, uma consulta a outra app que pode demorar) não roda na requisição da página: vira uma [região adiada](ui-design.md#regiões-adiadas) com rota própria ([#1162](https://github.com/alaorneto/skeleton/issues/1162)). Em `examples/notes`, a página inicial desenha `{% deferred_region "example_notes:summary" organization_id=organization_id %}` e a rota `summary/` conta as anotações:

```python
from skeleton.web.fragments import render_fragment
from skeleton.web.views import tenant_page


@tenant_page()
def summary(request, organization_id):
    count = NoteService().note_count(actor=request.user)
    return render_fragment(
        request,
        "example_notes/summary.html",
        {"count": count, "organization_id": organization_id},
        title=gettext("Resumo das anotações"),
        back_url=reverse("example_notes:home", kwargs={"organization_id": organization_id}),
    )
```

A rota passa pela mesma guarda das rotas da app (login, organização, app ativa, MFA administrativo) e autoriza pela API de serviços como a página; o template da região é só o pedaço que entra no lugar do espaço reservado.

A regra é a do [orçamento de tempo das páginas](ui-design.md#orçamento-de-tempo-das-páginas) (`SKELETON_REQUEST_BUDGET_MS`, 300 ms; [#1170](https://github.com/alaorneto/skeleton/issues/1170)). `skeleton_startapp` já gera a página inicial assim: o contador sai numa região adiada (`summary/`), com um comentário da regra em `views.py`. `skeleton.W062` aponta a view da app que chama o agente ou `outbound_http` enquanto desenha uma página, mesmo por uma função auxiliar ou por um módulo da própria app. Uma operação que a pessoa inicia vira um `POST` que dispara um job e uma [operação demorada](ui-design.md#operações-demoradas); o que ninguém espera vira um [job](jobs.md). Em produção, as páginas da app acima do orçamento aparecem no log `http.slow_request` e na métrica `skeleton_http_slow_requests_total`.

## Fluxo API de ponta a ponta

Use os cookies e o token CSRF de uma sessão real do allauth, como explicado em [api](api.md). Mantenha `BASE`, `ORG`, `SESSION` e `CSRF` exclusivamente em variáveis locais privadas:

```sh
URL="$BASE/api/v1/o/$ORG/tables/example_notes.note/records"
curl -i -b "sessionid=$SESSION; csrftoken=$CSRF" "$URL/"
curl -i -X POST -b "sessionid=$SESSION; csrftoken=$CSRF" \
  -H "X-CSRFToken: $CSRF" -H "Referer: $BASE/" -H 'Content-Type: application/json' \
  --data '{"code":"tutorial","title":"Exemplo","body":"Não vai para audit"}' "$URL/"
# NOTE é sysid devolvido; ETAG é o header atual incluindo aspas.
curl -i -b "sessionid=$SESSION; csrftoken=$CSRF" "$URL/$NOTE/"
curl -i -X PATCH -b "sessionid=$SESSION; csrftoken=$CSRF" \
  -H "X-CSRFToken: $CSRF" -H "Referer: $BASE/" -H "If-Match: $ETAG" \
  -H 'Content-Type: application/json' --data '{"title":"Editado"}' "$URL/$NOTE/"
# Releia ETAG antes de cada mutação seguinte.
curl -i -X DELETE -b "sessionid=$SESSION; csrftoken=$CSRF" \
  -H "X-CSRFToken: $CSRF" -H "Referer: $BASE/" -H "If-Match: $ETAG" "$URL/$NOTE/"
# DELETE não devolve corpo; soft delete incrementa revision. Se ETAG antes era
# "4", restore precisa "5", não o ETag stale do registro vivo.
curl -i -X POST -b "sessionid=$SESSION; csrftoken=$CSRF" \
  -H "X-CSRFToken: $CSRF" -H "Referer: $BASE/" -H 'If-Match: "5"' "$URL/$NOTE/restore/"
```

O valor `"5"` acima ilustra apenas a transição `4 → 5`, não uma revisão fixa. Como alterações de acesso ou concessões também podem avançar a revisão, nunca adivinhe revisões em fluxos concorrentes e releia o registro após o `restore`. Tentar alterar organização ou `owner` no `PATCH` comum gera erro, e nomes físicos SQL ou `table_key` desconhecidos nunca abrem tabelas.

## Novas operações de negócio

Implemente toda regra de negócio nos serviços da própria app, nunca dentro de `skeleton`. Cada serviço roda dentro de um contexto já aberto (organização e ator confiáveis), parte de `authorized_queryset` para a ação pretendida, valida as regras de domínio e persiste com `save`/CAS. Em views, o contexto vem da camada tenant; em jobs, o próprio job abre `tenant_context` (uma transação independente por organização) e materializa os resultados antes de sair. Nunca recorra a `all_objects` nem a SQL direto como atalho em endpoints. Sempre que uma operação precisar ser consumida por outra app, exponha-a na [API de serviços](#api-de-serviços-da-app) em vez de expor o módulo interno.

Toda referência a outro registro organizacional deve apontar para um registro vivo da mesma organização e legível pelo ator. Combine validação no serviço, seletor autorizado de FK e constraints/guards no banco — comparar UUIDs isoladamente não basta. Relações entre registros de negócio devem usar `PROTECT` (evitando remoção com referências vivas), e associações muitos-para-muitos devem ser modeladas como tabelas explícitas com UUID, nunca M2M implícito. Declare todos os campos sensíveis no `TableSpec` e na especificação congelada da migration antes de gravar dados auditáveis.

Siga o checklist em [AGENTS](../AGENTS.md) e [testing](testing.md), mantendo testes reais de API pública, isolamento A/B, default deny, auditoria redigida, concorrência, referências e schema checks — inspeção textual de código-fonte não comprova esses contratos.

## Texto traduzível e outros idiomas

O núcleo é distribuído apenas em `pt-BR`, e as *msgids* do gettext correspondem ao próprio texto em português ([#171](https://github.com/alaorneto/skeleton/issues/171), [#172](https://github.com/alaorneto/skeleton/issues/172)). Adote as mesmas convenções nas apps:

- **Python:** use `gettext("…")` dentro de funções e `gettext_lazy("…")` em constantes de módulo ou classe (rótulos de campos, `TextChoices`, `TableSpec`, tipos de notificação, `verbose_name` e registros em `ready()`). Para interpolação, use `gettext("Use %(campo)s.") % {"campo": valor}`, nunca f-strings dentro do gettext.
- **Templates:** carregue `{% load i18n %}` e use `{% translate "…" %}` (ou `_("…")` em argumentos de tags).
- **O que fica fora do gettext:**
  - descrições e resumos do schema OpenAPI (`openapi = {...}`, `Operation(...)`), que formam contrato estável para integradores independentemente do idioma do usuário;
  - literais verificados estruturalmente pelo código, como cabeçalhos de documentação (`## Serviços`) e seções de docstring da API de serviços (`Autorização:`);
  - códigos de erro (`code`) e chaves JSON;
  - logs e eventos de segurança;
  - diagnósticos técnicos em inglês (system checks, manifestos, pacotes e `PermissionDenied` internos já convertidos em 403/404 neutros nas fronteiras).
- **JSON:** textos *lazy* não são serializados por `json.dumps`; converta com `str()` sempre que serializar fora de `JsonResponse` e do DRF.
- **Validação:** `python tools/i18n_check.py` (requer GNU gettext) extrai o catálogo e valida via `msgfmt --check-format`; `tests/integration/test_i18n_coverage.py` detecta textos sem tradução nas páginas principais por pseudolocalização.

Para oferecer idiomas adicionais, o projeto derivado deve:

1. incluir o idioma em `LANGUAGES`;
2. gerar o catálogo em `LOCALE_PATHS` com `manage.py makemessages -l <idioma>`, traduzindo a partir das msgids em `pt-BR`;
3. compilar com `compilemessages`;
4. caso queira formatos de data personalizados, criar `formats/<idioma>/formats.py` e posicioná-lo **antes** do núcleo em `FORMAT_MODULE_PATH` (`["config.formats", "skeleton.conf.formats"]`), pois o núcleo define apenas `pt-BR` (`DD/MM/AAAA HH:mm`) — omitir `skeleton.conf.formats` reverte ao formato longo padrão do Django.

E-mails aceitam ainda templates específicos por idioma (`body.<idioma>.html`), que têm precedência sobre o gettext.
