# API de serviços entre apps

**Estado: contrato entregue (epic [#112](https://github.com/alaorneto/skeleton/issues/112), presente em todo núcleo publicado): base em `skeleton.service_api`, `runtime.service_api` no manifesto, checks E018/E019, kit de testes `skeleton.testing.service_api` e adoção no exemplo Notes e no gerador. Serviços do núcleo entregues (epic [#113](https://github.com/alaorneto/skeleton/issues/113), métodos `since="0.1.0"` ou posteriores): veja o [catálogo do núcleo](#catálogo-do-núcleo).**

Este documento estabelece o contrato normativo para apps que oferecem operações a outras apps ou consomem serviços do núcleo. O passo a passo prático está no skill `service-api` (`.claude/skills/service-api/`). As regras que a análise estática não consegue provar (veja [Limites da verificação](#limites-da-verificação)) continuam obrigatórias por revisão de código.

## Por que existe

Uma app de calendário precisa notificar participantes; uma app de chamados precisa exibir o nome de quem abriu o registro; uma app de faturamento precisa criar uma tarefa na app de tarefas. Sem um contrato explícito, cada app importaria modelos, managers e funções internas das demais — módulos que mudam sem aviso, expõem instâncias de modelo com campos sensíveis e facilitam contornar a autorização.

A **API de serviços** resolve isso como o contrato em processo entre apps: classes Python com métodos tipados chamadas diretamente por outras apps. Ela cumpre papel distinto da [API REST](api.md):

| | API de serviços | API REST (`/api/v1/`) |
|---|---|---|
| Quem chama | Código de outra app, no mesmo processo | Navegador ou cliente HTTP |
| Transporte | Chamada de método Python | HTTP + JSON |
| Transação | A do chamador (mesmo commit ou rollback) | Uma por requisição |
| Contexto | O `request_context`/`tenant_context` já aberto | Aberto pelo middleware a partir da URL |
| Autorização | Revalidada dentro do serviço | Revalidada pela view, que deve chamar o serviço |

Tanto a API REST quanto as páginas HTML devem atuar como camadas finas sobre a API de serviços da própria app, garantindo um único ponto de aplicação das regras de negócio.

## Termos

- **Provedor:** a app (ou subsistema do núcleo) que publica uma API de serviços.
- **Consumidor:** a app que consome a API de outro provedor.
- **Serviço:** classe derivada de `ServiceAPI`, publicada no módulo `service_api` do provedor.
- **Método público:** método de serviço decorado com `@service_method`; é a única porta de entrada para outras apps.
- **DTO:** objeto imutável de transferência (`@dataclass(frozen=True, slots=True)`) contendo apenas os campos garantidos pelo contrato.

## Obrigações de toda app

1. **Publicar uma API de serviços.** Toda app possui `service_api.py` com pelo menos uma classe de serviço (mesmo que ofereça apenas consultas) e a declara em `runtime.service_api` no manifesto (verificado por `skeleton.E018`; `package build` e `package doctor` recusam releases sem a declaração).
2. **Publicar somente por ela.** Outras apps só podem importar o módulo `service_api` do provedor. Modelos, managers, `services.py` internos, formulários e views não são contrato (verificação estática por `skeleton.E019` e `package doctor`).
3. **Declarar a dependência.** Consumir a API de outra app exige declará-la em `dependencies` no manifesto com faixa de versão, assim como ocorre com migrations e FKs (E014/E015).
4. **Autorizar dentro do serviço.** Cada método aplica `authorized_queryset`, `require_record_action`, capacidades e verificação de ativação da app. Ser chamado por código Python não concede permissão.
5. **Não vazar internos.** Métodos devolvem DTOs, páginas de DTOs ou tipos primitivos — nunca modelos, querysets nem campos de `sensitive_fields`.
6. **Documentar e testar.** Toda app mantém `docs/service-api.md` em seu `documentation_root` e testes de contrato (seções abaixo).
7. **Versionar.** Alterações incompatíveis em métodos públicos exigem incremento *major* da versão da app (veja [Versionamento e depreciação](#versionamento-e-depreciação)).

## Estrutura de arquivos

```text
applications/tasks/
├── service_api.py        # classes de serviço públicas e DTOs (contrato)
├── services.py           # regras internas, usadas pelo service_api e pelas views
├── models.py
├── views.py, api_urls.py # superfícies: chamam o service_api da própria app
├── manifest.json         # runtime.service_api declara módulo e classes
├── docs/
│   ├── spec.md, adr.md   # já exigidos pelo check E012
│   └── service-api.md    # referência da API de serviços
└── tests/test_service_api.py
```

Apps maiores podem transformar `service_api.py` em pacote (`service_api/__init__.py` reexportando as classes), mantendo o mesmo nome de módulo declarado como ponto de importação.

Declaração no manifesto (`manifest_version` 2):

```json
"runtime": {
  "service_api": {
    "module": "applications.tasks.service_api",
    "classes": ["TaskService"]
  }
}
```

- `module` deve permanecer dentro do pacote da app (`applications.<package_name>.…`); caminhos externos são recusados pelo validador.
- `classes` lista nomes simples e únicos (de 1 a 32), definidos no módulo declarado ou em submódulo dele.
- Declarar o campo exige `compatibility.skeleton` com piso mínimo `SERVICE_API_CORE_MINIMUM` (como todo núcleo publicado a partir de 0.1.0 entende o campo, o piso é `0.0.0`, mantendo o mecanismo pronto para releases futuras). `package build` grava esse piso no artefato.
- Manifestos históricos sem o campo continuam carregando com o aviso `skeleton.W018` até a versão do core que o torne obrigatório; `package build` e `package doctor` já exigem o campo, o módulo e `docs/service-api.md`.
- `skeleton.service_api.registry.service_registry()` devolve o mapa `app_id → classes` resolvidas para introspecção e documentação; `/platform/apps/<app_label>/documentation/` exibe o `service-api.md` da app.
- `skeleton.service_api.inspection.app_slots()` devolve o mapa `app_label → AppSlots` com os [encaixes de interface](extending.md#encaixes-de-interface) que cada app declara e as contribuições que registra; `manage.py skeleton_slots` mostra o mesmo na linha de comando.

## Forma de um serviço e de seus métodos

- A classe herda de `ServiceAPI` (`skeleton.service_api.base`, entregue em [#97](https://github.com/alaorneto/skeleton/issues/97)) e não mantém estado entre chamadas. Consumidores instanciam sem argumentos: `TaskService()`.
- Todo método público:
  - é decorado com `@service_method`;
  - aceita apenas parâmetros **keyword-only** (`def m(self, *, actor, ...)`);
  - recebe o ator explícito em `actor`;
  - traz anotações de tipo completas e docstring contendo as seções **Autorização**, **Erros** e **Efeitos**.
- Nomes refletem o vocabulário de negócio: verbos no imperativo para comandos (`create_task`, `close_task`) e substantivos para consultas (`task`, `tasks`, `open_count`).
- Comandos que alteram registros existentes exigem `expected_revision`; comandos de criação sujeitos a reexecução por jobs aceitam `idempotency_key`.
- Métodos iniciados por `_` são internos, mesmo dentro de `service_api.py`.

```python
@service_method(read_only=True, since="1.0")
def task(self, *, actor: User, task_id: UUID) -> TaskInfo:
    """Devolve uma tarefa legível pelo ator.

    Autorização: TablePermission read em tasks.task e acesso ao registro.
    Erros: NotFound se não existir, estiver em outra organização ou não for legível.
    Efeitos: nenhum.
    """
```

## Contexto e ator

Um serviço **nunca abre** contexto próprio: ele sempre executa dentro do contexto já aberto pelo chamador:

| Chamador | Contexto já aberto | `actor` |
|---|---|---|
| View ou endpoint tenant | `tenant_context` aberto pelo middleware a partir da URL | `request.user` |
| Job `run_as="actor"` ([#77](https://github.com/alaorneto/skeleton/issues/77)) | `tenant_context` aberto pelo worker | ator do job |
| Job `run_as="system"` | `system_context(reason=...)` da organização | `None`, só em métodos `@service_method(allow_system=True)` |
| View do portal | `external_context` da pessoa externa | `request.user`, só em métodos `@service_method(allow_external=True)` |

Em contexto externo, qualquer método sem `allow_external=True` responde `Forbidden(code="external_not_allowed")`. Essa marca aparece em `ServiceMethodSpec.allow_external`, e métodos marcados devem autorizar pela ligação da própria app com a pessoa externa — nunca via `authorized_queryset` ([acesso externo](access-control.md#acesso-externo-portal)).

Dentro de um método `allow_external`, a app pode numerar com sua própria sequência, publicar seu próprio tipo de evento e escrever seu próprio evento gerenciado no calendário: essas superfícies identificam a app chamadora pela cadeia de execução de `service_method` (`skeleton.service_api.base.portal_caller_app`), nunca por argumento, e recusam chamadas diretas vindas de views com `external_not_allowed` ([portal](portal.md#superfícies-do-núcleo-para-os-recursos-da-própria-app-741)).

O decorador valida que `actor` coincide com `current_context().actor` (`skeleton/tenancy/context.py`) e que existe organização quando o método exige tenant. Uma app não consegue atuar em nome de outra pessoa passando outro `actor`, nunca deve chamar `system_context` para elevar privilégios e nunca troca de organização durante a chamada.

## Autorização

- Consultas partem de `authorized_queryset(model, user=actor, action=...)`, filtrando antes de contar ou paginar.
- Comandos sobre um registro executam `require_record_action(record, user=actor, action=...)` após localizar o alvo em um queryset autorizado.
- Operações administrativas verificam capacidades (`require_capability`, de [#17](https://github.com/alaorneto/skeleton/issues/17)) ou delegam a `skeleton.access.services`, nunca inspecionando papéis manualmente.
- Campos de acesso (`owner`, `visibility`, `owning_group` e concessões) só mudam pela gestão de acesso autorizada, igualmente via serviço.
- Registro inexistente, pertencente a outra organização ou ilegível responde sempre `NotFound`, evitando revelar a existência de dados.
- Antes de executar qualquer lógica, o serviço do provedor confirma que sua app está disponível e ativa na organização, respondendo `Unavailable` quando a integração está desligada.
- Com a [cobrança](billing.md#ganchos-de-direito) ativada, a situação de pagamento da organização também é aplicada: em `restricted`, comandos respondem `Unavailable` com código `organization_restricted` (leituras seguem liberadas); em `suspended`, todos os métodos de serviços de apps e os comandos do núcleo respondem `Unavailable` com `organization_suspended`. Chamadas em `system_context` e serviços com `access_exempt = True` (como cobrança) não sofrem esse bloqueio.

## Retorno: DTOs e páginas

- DTOs são `@dataclass(frozen=True, slots=True)` declarados em `service_api.py` (ou `service_api/dto.py`) e documentados como parte do contrato.
- Tipos permitidos em campos: `UUID`, `str`, `int`, `bool`, `Decimal`, `date`, `datetime` com fuso horário, enums de texto, tuplas e outros DTOs. Datas e horas saem em UTC com `tzinfo`; a conversão para o fuso do usuário compete à superfície.
- Apenas campos listados em `read_fields` do `TableSpec` e ausentes de `sensitive_fields` podem integrar um DTO (salvo exceção documentada na seção **Autorização** do método).
- Um serviço de app pode retornar DTOs de uma [tabela derivada](access-control.md#tabelas-derivadas): aplicam-se as mesmas regras de campos, autorizando o filho por `authorized_queryset`/`require_record_action` (e `require_parent_action` na criação), que decidem pela âncora. Valide com [`assert_derived_access_contract`](testing.md#kit-de-tabelas-derivadas).
- Listagens retornam `Page[T]` (`items`, `next_cursor`, `page_size`, máximo de 100 itens), nunca listas ilimitadas. Cursores ou páginas com deslocamento superior a `MAX_OFFSET` (1 000 000 de linhas) respondem `InvalidInput` — consultas profundas devem usar filtros. Exceção: coleções naturalmente pequenas e documentadas no método podem retornar tupla (organizações do ator, grupos do ator, apps instaladas).
- `paginate(rows, convert=..., page_size=..., cursor=..., key=(...))` utiliza paginação por chave (*keyset*) ao receber `key` — tupla com os campos de ordenação (`-` para decrescente), último campo único e nenhum anulável, como `("code", "sysid")` ou `("-created_at", "-record_revision", "sysid")`. Cada página parte após a última linha lida, evitando pulos ou duplicações em mudanças concorrentes e mantendo custo constante em qualquer profundidade. Utilize apenas sobre colunas imutáveis (colunas mutáveis, como `updated_at` da caixa de entrada, seguem no modo por deslocamento). O cursor continua opaco, não concede acesso e mantém compatibilidade com cursores antigos por deslocamento. `OrganizationService.members`/`groups`, `AuditService.history` e `FileService.list` usam paginação por chave.
- Retornar instância de modelo, `QuerySet` ou `dict` mutável viola o contrato: `@service_method` rejeita em tempo de execução e `assert_service_contract` reprova a anotação. A validação em runtime usa a lista fechada do contrato (`None`, `bool`, `int`, `str`, `bytes`, `Decimal`, `date`, `datetime`, `UUID`, enum de texto, tupla e dataclass congelada, incluindo `Page`), recursivamente. `bytes` entra desde 0.30.0 ([#1356](https://github.com/alaorneto/skeleton/issues/1356)): imutável e já lido, como `str`. Geradores, iteradores, `float`, `bytearray`, `memoryview`, `frozenset`, objetos comuns, dataclasses mutáveis e enums não textuais levantam `TypeError`.

## Erros

Os erros públicos residem em `skeleton.service_api.errors` ([#97](https://github.com/alaorneto/skeleton/issues/97)); exceções internas nunca atravessam a fronteira:

| Erro | Quando | HTTP correspondente |
|---|---|---|
| `NotFound` | Alvo inexistente, de outra organização ou não legível | 404 |
| `Forbidden` | Ator legível, mas sem permissão para a ação; ator divergente do contexto ou ausente, com código `actor_mismatch` | 403 |
| `InvalidInput(errors)` | Falha de validação de campos; `errors` mapeia campo → mensagens | 400 |
| `Conflict(code)` | Revisão desatualizada (`code="stale_revision"`), unicidade (`integrity_conflict`), vínculos ativos (`live_references`), último admin (`last_administrator`, `last_platform_administrator`) ou cota | 409 |
| `Unavailable` | App provedora desativada, indisponível ou não instalada na organização; ou acesso limitado pela cobrança (`organization_restricted`, `organization_suspended`) | 404 |
| `ContextRequired` | Chamada sem o contexto exigido | 500 (erro de programação) |

Consumidores devem tratar `Unavailable` como "integração desligada", ocultando o recurso opcional sem interromper o fluxo principal.

A classificação de exceções internas (revisão, vínculos, último administrador, validação, integridade e contexto) é centralizada em `skeleton.service_api.internal_errors.classify`, compartilhada por API de serviços, REST e formulários HTML, preservando a apresentação própria de cada superfície (status, `code` e mensagem).

## Transações, efeitos e idempotência

- Todo comando (`read_only=False`) roda dentro de um savepoint da transação do chamador: se levantar erro público, todas as alterações do comando são revertidas e a transação do chamador permanece utilizável.
- O serviço participa da transação do chamador e nunca executa `commit`. Pode usar `transaction.atomic()` para isolar etapas internas em savepoints.
- Efeitos externos (e-mail, HTTP, push) nunca ocorrem dentro do método: são delegados a jobs ou eventos ([#77](https://github.com/alaorneto/skeleton/issues/77), [#78](https://github.com/alaorneto/skeleton/issues/78)) ou agendados em `on_commit` com dados já materializados, garantindo que nenhum efeito saia em caso de rollback.
- Um método chamado por uma página responde dentro do [orçamento de tempo das páginas](ui-design.md#orçamento-de-tempo-das-páginas) (`SKELETON_REQUEST_BUDGET_MS`, 300 ms; [#1170](https://github.com/alaorneto/skeleton/issues/1170)). Uma leitura que pode demorar (uma agregação grande, uma consulta a outra app lenta) é chamada pela rota de uma região adiada, não pela página. Documente na docstring do método, em **Efeitos**, quando ele pode passar do orçamento.
- Reações a mudanças em outra app devem usar eventos de domínio, nunca chamadas de serviço acionadas por signals.
- Uma `idempotency_key` repetida devolve o resultado original sem duplicar registros.

## Concorrência

Comandos de alteração recebem `expected_revision` e utilizam o mecanismo CAS das bases (`revision`). Revisões desatualizadas levantam `Conflict(code="stale_revision")`. O serviço nunca tenta novamente em silêncio (o que sobrescreveria edições de terceiros): cabe ao chamador reler e decidir como proceder.

## Versionamento e depreciação

- O contrato da API de serviços acompanha a versão da app (`version` no manifesto).
- Remover método, remover ou alterar o tipo de campo de um DTO, ou alterar a semântica de parâmetros ou erros é mudança incompatível (*major*).
- Adicionar método, parâmetro keyword opcional ou campo novo em DTO é mudança compatível (*minor*).
- Antes de remover qualquer item, marque-o com `@deprecated(since=..., removal=...)` e mantenha-o por pelo menos uma versão *minor* antes da *major* de remoção.
- Consumidores declaram a faixa compatível em `dependencies`, por exemplo `{"com.example.tasks": ">=1.2,<2.0"}`.
- O nome, o tipo e o sujeito de um [encaixe de interface](extending.md#declarar-um-encaixe) declarado pela app seguem as mesmas regras: renomear ou mudar é *major*, precedida de depreciação, porque as contribuições de outras apps ficam inertes em silêncio.

## Consumir a API de outra app

```python
# applications/billing/services.py
from applications.tasks.service_api import TaskService  # único import permitido da app tasks
from skeleton.service_api.errors import Unavailable


def open_followup_task(invoice, *, actor):
    try:
        return TaskService().create_task(
            actor=actor,
            title=f"Cobrar fatura {invoice.code}",
            idempotency_key=f"invoice-followup:{invoice.pk}",
        )
    except Unavailable:
        return None  # app de tarefas desligada nesta organização
```

O manifesto de `billing` declara `com.example.tasks` em `dependencies`. Não existem dependências opcionais: toda integração que exige o código de outra app precisa declará-la no manifesto e tratar a desativação por organização capturando `Unavailable`. Para apenas aparecer nas telas de outra app (um destaque, um aviso, uma aba), sem chamar o código dela, contribua num [encaixe de interface](extending.md#contribuir-para-uma-app-que-pode-não-estar-instalada) só pelo nome: não há import nem dependência, e a contribuição fica inerte onde a outra app não estiver instalada ou ativa.

Apps da mesma [suíte](concepts.md#suíte-de-apps) seguem exatamente essas regras: estar no mesmo repositório não libera nenhum import além do `service_api`, e a dependência é declarada como qualquer outra. Como as apps da suíte sobem de versão juntas, a faixa costuma cobrir a linha *major* da suíte (`">=1.4.0,<2.0.0"`); uma quebra de contrato em qualquer app é *major* da suíte inteira, e `package suite-version` recusa uma versão que alguma dessas faixas deixaria de aceitar ([criar uma suíte](extending.md#criar-uma-suíte-de-apps)).

Apps first-party, como o calendário, são declaradas da mesma maneira — pelo `app_id` com a faixa correspondente à versão do core: `"dependencies": {"org.skeleton.calendar": ">=0.44.0,<0.45.0"}`. Como o calendário e o livro contábil são bibliotecas first-party, a dependência é sempre satisfeita (a biblioteca é instalada junto com a app) e fica automaticamente efetiva nas organizações em que a app está ativa, sem exigir ativação própria — tanto em apps do projeto quanto em pacotes `.skapp` ([extensão](extending.md#apps-first-party-do-núcleo-skeletoncontrib)).

## Superfícies públicas do núcleo para apps

Uma app só pode importar do núcleo os nomes listados abaixo. A coluna "Uso" representa a lista fechada verificada pelo check (`PUBLIC_CORE_NAMES` em `skeleton/system/import_boundary.py`); onde ela menciona "construtores" (OpenAPI e fluxos), qualquer nome público do módulo é aceito. Nomes iniciados por `_` nunca fazem parte do contrato, nem mesmo dentro de `skeleton.service_api`.

| Módulo | Uso |
|---|---|
| `skeleton.service_api` e submódulos | Base, erros, DTOs e serviços do núcleo |
| `skeleton.service_api.insights` | `register_instance_metric`: métricas da app somadas aos números de gestão da instância; recusa prefixos do núcleo (`organizations`, `members`, `storage`, `apps`, `billing`), exige códigos `^[a-z0-9_.]{1,120}$` e isola falhas por coletor ([API de gestão](platform-api.md#resumo-e-métricas-skeletoninsights)) |
| `skeleton.service_api.outbound`, `skeleton.service_api.app_secrets`, `skeleton.service_api.inbound_webhooks`, `skeleton.service_api.public_links`, `skeleton.service_api.mail` | Integrações externas (desde 0.22.0, [#1200](https://github.com/alaorneto/skeleton/issues/1200)): só os serviços, os DTOs e os registros em `ready()` — `OutboundService`, `OutboundResponse` e, desde 0.36.0, `ClientCertificate` ([#1450](https://github.com/alaorneto/skeleton/issues/1450)); `AppSecretService`, `SealedSecret` e, desde 0.29.0, `AppSecretField` ([#1341](https://github.com/alaorneto/skeleton/issues/1341)); `InboundWebhookService`, `InboundDeliveryData`, `InboundRequest`, `InboundEvent`, `InboundRejected`, `register_inbound_webhook`; `PublicLinkService`, `IssuedLink`, `PublicLinkVisit`, `PublicLinkPage`, `register_public_link` e, desde 0.33.0, `PublicLinkDocument` ([#1404](https://github.com/alaorneto/skeleton/issues/1404)); `MailService`, `MailReceipt`. O transporte da saída nunca é contrato: os testes o trocam por `skeleton.testing.outbound` ([integrações externas](extending.md#integrações-externas-das-apps)) |
| `skeleton.service_api.memo` | `request_memo`, também importável de `skeleton.service_api`: guarda o resultado de uma leitura pelo tempo de uma requisição ([memo de leitura por requisição](#memo-de-leitura-por-requisição), desde 0.24.0, [#1222](https://github.com/alaorneto/skeleton/issues/1222)), e o piso `REQUEST_MEMO_CORE_MINIMUM` |
| `skeleton.common.models` | Bases `SystemRecord`, `OrganizationRecord`, `SecuredRecord` e o `SealableMixin` dos registros selados |
| `skeleton.common.money` | Dinheiro em inteiros da menor unidade: `parse`, `format_amount`, `scale`, `percent`, `exponent`, `validate_currency` e a tabela `CURRENCY_EXPONENTS` |
| `skeleton.common.markdown` | Texto formatado em Markdown ([texto formatado](ui-design.md#texto-formatado-markdown)): `render_html` (HTML já escapado; com `anchors=True`, os títulos ganham `id` derivado do próprio texto), `headings` e `Heading` (nível, texto e âncora de cada título, para o sumário, desde 0.25.0), `to_plain_text` (texto sem marcadores), `validate_features`, a lista `FEATURES` (o recurso opcional `image` fica fora dela e em `ALL_FEATURES`; `organization_images` e `context_images` decidem as imagens de `render_html(..., image_src=...)`, desde 0.33.0), o limite `MAX_SOURCE_LENGTH` e os erros `MarkdownError` e `MarkdownTooLong`; nos templates, os filtros `markdown` e `markdown_plain` de `{% load skeleton_markdown %}` |
| `skeleton.common.timezones` | Os fusos horários IANA lidos uma vez por processo ([listas de escolha](ui-design.md#listas-de-escolha), desde 0.21.0): `time_zones` (tupla ordenada), `time_zone_choices` (pares para um `ChoiceField`) e `is_time_zone` (validação de um valor gravado) |
| `skeleton.common.sealing` | `canonical_bytes` e `digest`: o resumo SHA-256 das partes da app que entram no selo (`extra_digest`) |
| `skeleton.records.sealing` | `seal_record`, `seal_payload` e `verify_seal`: selar e verificar os modelos da própria app em processo ([modelo de dados](data-model.md#registros-selados-526)) |
| `skeleton.service_api.text_search` | `TEXT_SEARCH_CORE_MINIMUM`, `Match`, `TextQuery`, `fold`, `match_text`, `parse_query`, `search_queryset`, `stem` e `trigrams` para [busca textual](#busca-textual) |
| `skeleton.common.migration_operations` | `InstallRecordInfrastructure`, `InstallSearchIndex`, `InstallSearchFragmentIndex` e `UpgradeRecordGuards`, só em migrations |
| `skeleton.system.app_registry` | `AppManifest`, `register_app` em `ready()` |
| `skeleton.system.registry` | `TableSpec`, `register` em `ready()`, e as políticas `AttachmentPolicy`, `CommentPolicy`, `DocumentPolicy`, `GlobalSearchPolicy` e `SealPolicy` |
| `skeleton.system.record_operations` | `RecordOperations`, `register_record_operations` |
| `skeleton.system.administration` | `register_admin_handler` em `ready()`: o handler de uma tela `custom` da app, inclusive as da plataforma (desde 0.25.0, [#1285](https://github.com/alaorneto/skeleton/issues/1285)); `register_admin_requirement` em `ready()`: a condição que uma tela `custom` de organização exige em `require`; com motivo, a tela abre só para leitura e recusa gravações ([telas de configuração](application-admin-ui-plan.md#condição-da-tela-require)) |
| `skeleton.system.dashboard_widgets` | `DashboardWidget`, `register_dashboard_widget` ([quadros do painel da organização](extending.md#quadros-do-painel-da-organização)) e, desde 0.42.0, `HomeHeading` e `register_home_heading` ([regiões do Início](extending.md#regiões-do-início)) |
| `skeleton.system.help` | Artigos de ajuda e central de Ajuda (desde 0.25.0, [#1278](https://github.com/alaorneto/skeleton/issues/1278)): `HelpCategory`, `HelpArticle` e `HelpCatalog`, o catálogo imutável lido de `runtime.help`; `help_catalog` (todas as apps instaladas), `effective_help_catalog` (só as efetivas na organização e as audiências pedidas) e `person_help_catalog` (desde 0.28.0, [#1328](https://github.com/alaorneto/skeleton/issues/1328): o da pessoa em todas as suas organizações e na plataforma, o que a Ajuda mostra em qualquer tela); `HelpCenter` (com `account_urls`, montado em `/help/`) e `register_help_center` para a única app que desenha a central ([artigos de ajuda e central de Ajuda](extending.md#artigos-de-ajuda-e-central-de-ajuda)) |
| `skeleton.system.search_providers` | `SearchProvider`, `ProviderHit`, `ProviderResults`, `register_search_provider` ([provedores de busca](extending.md#provedores-de-busca), desde 0.24.0, [#1245](https://github.com/alaorneto/skeleton/issues/1245)); `HitBadge`, `Signal`, `SearchSignal`, `register_search_signal` ([sinais de contexto](extending.md#sinais-de-contexto), desde 0.33.0, [#1382](https://github.com/alaorneto/skeleton/issues/1382)) |
| `skeleton.system.navigation_visibility` | `register_navigation_visibility` em `ready()` (desde 0.16.0): o predicado que esconde as entradas da app no menu e na página inicial de quem não tem nada a usar nela ([visibilidade no menu](extending.md#visibilidade-da-app-no-menu)) |
| `skeleton.system.navigation_counts` | `register_navigation_count` em `ready()` (desde 0.42.0): o número de pendências ao lado de uma entrada do menu ([número de pendências](extending.md#número-de-pendências-no-menu)) |
| `skeleton.system.slots` | Encaixes de interface (desde 0.15.0, [#1051](https://github.com/alaorneto/skeleton/issues/1051)): `Slot` e `declare_slot` para reservar um lugar nas telas da própria app; `SlotContribution` (incluindo `icon` e `icon_svg`, desde 0.25.0, [#1289](https://github.com/alaorneto/skeleton/issues/1289)) e `contribute` para preencher o encaixe de outra app ou os encaixes de atalho do núcleo (`skeleton.header`, `skeleton.user_menu`) só pelo nome, sem importá-la nem declará-la em `dependencies`; `Highlight`, `Notice` e `SlotItem`, o que o `context` da contribuição devolve e o que a tela recebe ([encaixes de interface](extending.md#encaixes-de-interface)) |
| `skeleton.system.setup_wizard` | Assistente de configuração da organização (desde 0.18.0, [#1106](https://github.com/alaorneto/skeleton/issues/1106)): `SetupStep` e `register_setup_step` em `ready()` ([assistente de configuração da organização](extending.md#assistente-de-configuração-da-organização)) |
| `skeleton.access.policies` | `authorized_queryset`, `require_record_action`, `require_parent_action` (criar filho de tabela derivada) e o predicado de leitura `has_table_permission`, sobre modelos da própria app |
| `skeleton.access.derivation` | `is_authorizable` e `is_derived`: se uma tabela é autorizada direto ou pelo `access_parent` ([tabelas derivadas](access-control.md#tabelas-derivadas)) |
| `skeleton.tenancy.context` | `current_context` (leitura) e `command_context`, só em `management/commands/` da app: abre o contexto de sistema sem organização de um comando do operador, o único em que uma [tabela global da app](table-catalog.md#tabelas-globais-de-apps) aceita escrita, e é recusado dentro de qualquer contexto já aberto (requisição, tenant, sistema, job, consumidor). `system_context`, `tenant_context` e `request_context` não são permitidos: o contexto é aberto pelo middleware, pelo worker ou pelo kit de testes, nunca pela app |
| `skeleton.web.views` | `tenant_page` e `portal_page` (página de portal da app, [portal](portal.md#superfície-533)) |
| `skeleton.web.markdown_widget` | `MarkdownTextarea`: o widget de formulário do texto formatado, com o editor Markdown ([editor](ui-design.md#editor-markdown)); `images=` recebe o `InlineImageUpload` de `FileService.inline_image_upload` (desde 0.33.0) |
| `skeleton.web.form_widgets` | Os controles de formulário da interface ([formulários](ui-design.md#formulários)): `ChoiceCards` (radio cards de 2 a 5 opções), `SecretInput` (segredo com mostrar/ocultar), `SearchSelect` e `SearchSelectMultiple` (marca de lista longa para a largura, desenhada em Python desde 0.21.0; todo `select` já tem busca no próprio campo, ver [listas de escolha](ui-design.md#listas-de-escolha)), `show_when` (campo condicional), `MissingPrerequisite` e `require_prerequisite` (aviso de pré-requisito ausente no lugar de um campo de escolha vazio, desde 0.18.0), `MoneyField` e `MoneyInput` (valor com vírgula, em inteiros da menor unidade), e desde 0.29.0 `LiveChoiceField`, `LiveMultipleChoiceField`, `LiveSearch` e `LiveSearchMultiple` (escolha buscada no servidor enquanto se digita, revalidada por `resolve`; [busca no servidor](ui-design.md#busca-no-servidor), [#1348](https://github.com/alaorneto/skeleton/issues/1348)) |
| `skeleton.web.live_search` | `live_search_response`, `LiveOption` e `TERM_MAX_LENGTH` (desde 0.29.0): a resposta da rota da busca no servidor, só `POST`, sem o termo na URL nem no log ([busca no servidor](ui-design.md#busca-no-servidor)) |
| `skeleton.web.vocabulary` | `register_status` e `register_marker` em `ready()`: os estados e marcadores da app, com rótulo e tom, lidos por `status_badge` e `marker` ([vocabulário visual](ui-design.md#estados-e-marcadores-de-apps)) |
| `skeleton.web.confirm` | `Confirmation`, `confirmation_step`: a página de confirmação de uma ação irreversível, com a mesma autorização do POST ([interface](ui-design.md#ações-pela-intenção)) |
| `skeleton.web.undo` | `undo_message`: o aviso com "Desfazer" depois de uma ação reversível, um `POST` para um caminho local que a view de destino autoriza de novo ([interface](ui-design.md#ações-pela-intenção)) |
| `skeleton.web.day_timeline` | `day_timeline`, `Resource` e `Block` (desde 0.27.0, [#1314](https://github.com/alaorneto/skeleton/issues/1314); o módulo existe desde 0.26.0): a view da app monta a linha do dia (um recurso por linha, o dia em quartos de hora) que `components/day-timeline.html` desenha. Só apresentação: a app já autorizou o que mostra e decide os rótulos ([linha do dia](ui-design.md#categoria-horário-e-linha-do-dia)) |
| `skeleton.web.qr` | `qr_svg` (desde 0.34.0, [#1410](https://github.com/alaorneto/skeleton/issues/1410)): `qr_svg(data, *, label)` desenha o QR code de um link como SVG embutido, acessível e sem recurso externo; nos templates, `{% load skeleton_qr %}{% qr_code url label="..." %}` ([interface](ui-design.md#qr-code-de-um-link)) |
| `skeleton.web.slots` | `resolve_slot` e `render_slot_html` (desde 0.15.0, [#1052](https://github.com/alaorneto/skeleton/issues/1052)): as contribuições visíveis de um encaixe da própria app, já executadas e com os links resolvidos, ou o encaixe desenhado, para uma view que precise deles em Python; nos templates, `{% load skeleton_slots %}` com `render_slot` e `slot_items` ([encaixes de interface](extending.md#encaixes-de-interface)). Desde 0.21.0 ([#1166](https://github.com/alaorneto/skeleton/issues/1166)), um painel adiado chega sem rodar o `context` (`SlotItem.deferred_url`, `{% slot_panel_region item %}`); a rota do núcleo que o carrega roda o `context` no contexto de tenant da requisição, e ele continua autorizando pela API de serviços da app ([painéis adiados](extending.md#painéis-adiados)) |
| `skeleton.web.fragments` | `render_fragment`, `is_fragment_request` e `deferred_region_html` (desde 0.21.0, [#1162](https://github.com/alaorneto/skeleton/issues/1162), [#1166](https://github.com/alaorneto/skeleton/issues/1166)): a resposta da rota de uma região adiada, só a região para o `site.js` ou a região dentro do shell sem JavaScript; nos templates, `{% load skeleton_deferred %}` com `deferred_region` ([regiões adiadas](ui-design.md#regiões-adiadas)). `operation_status_response` (desde 0.21.0, [#1163](https://github.com/alaorneto/skeleton/issues/1163)): a resposta fechada `{state, message, next_url}` da rota de status de uma operação demorada, acompanhada na página por `{% operation_status %}` ([operações demoradas](ui-design.md#operações-demoradas)) |
| `skeleton.web.setup_wizard` | `setup_step_context` (desde 0.18.0, [#1106](https://github.com/alaorneto/skeleton/issues/1106)): monta a trilha, o passo atual e o redirecionamento de passos ainda bloqueados na view de um passo do assistente ([assistente de configuração da organização](extending.md#assistente-de-configuração-da-organização)) |
| `skeleton.api.views` | `TenantAPI`, `PortalAPI` (API de portal da app) e `request_fields` (o objeto de campos do corpo) |
| `skeleton.api.openapi` | `Operation` e construtores de schema para o atributo `openapi` das views de API da app ([OpenAPI](api.md#schema-openapi)) |
| `skeleton.jobs.registry`, `skeleton.jobs.periodic` | `JobType` (com `label`, o nome em palavras, desde 0.42.0), `register_job_type`, `register_periodic` em `ready()`; enfileirar é pelo `JobService` |
| `skeleton.events.registry` | `EventType`, `register_event_type`, `register_consumer` em `ready()`; publicar é pelo `EventService` |
| `skeleton.notifications.registry` | `NotificationType`, `NotificationField`, `register_notification_type` em `ready()`; notificar é pelo `NotificationService` ([texto do aviso](notifications.md#texto-do-aviso)) |
| `skeleton.sequences.registry` | `SequenceSpec`, `register_sequence` em `ready()`; numerar é pelo `SequenceService` |
| `skeleton.flows.registry` | `FlowSpec` e os construtores de etapas, transições, formulários e condições; `register_flow`, `register_flow_handler`, `register_flow_condition`, `register_flow_assignment` em `ready()`; iniciar e operar é pelo `FlowService` ([fluxos](flows.md)) |
| `skeleton.integrations.tokens.scopes` | `register_token_scope` em `ready()` (escopos nomeados, como o feed do calendário) |
| `skeleton.tenancy.aggregate` | `aggregate_route`, `for_each_organization` (leitura de várias organizações) e `user_context` (contexto global da pessoa na parte sem organização de uma rota agregada; recusa aninhar) |
| `skeleton.system.applications` | `application_state` e `require_application_enabled`, transitórios até o `ApplicationService` substituí-los |
| `skeleton.testing` | Kit de contrato e cenários, só em testes; `skeleton.testing.outbound` (desde 0.22.0) traz o dublê da saída HTTP (`outbound_double`, `block_network`); `skeleton.testing.documents` traz o dublê do motor de PDF (`pdf_engine_double`, `minimal_pdf`) |

Para ler a própria configuração ou verificar se outra app está ativa, use o `ApplicationService` ([#105](https://github.com/alaorneto/skeleton/issues/105)); `skeleton.system.applications.application_state` segue permitido temporariamente nesta versão. Importar outros módulos do núcleo gera o aviso `skeleton.W019` nesta versão e passará a erro numa próxima. A restrição abrange também `from skeleton.common import models` e imports sob `TYPE_CHECKING`; para tipar o parâmetro `actor` sem importar o modelo do núcleo, use `django.contrib.auth.base_user.AbstractBaseUser`.

### Fronteira verificada

O check `skeleton.E019` inspeciona via `ast` — sem importar código — todos os arquivos `.py` de cada app registrada:

- importar de outra app registrada qualquer módulo diferente do `service_api` declarado (ou submódulo dele) é erro, incluindo imports relativos (`from ..tasks.models import Task`) e `from applications.tasks import models`;
- importar o `service_api` de outra app sem declará-la em `dependencies` é erro (análogo a E014/E015 para migrations e FKs);
- `applications.<pacote>` não registrada só permite importar `applications.<pacote>.service_api`;
- módulos fora das superfícies públicas do núcleo geram `skeleton.W019`;
- nomes fora da lista fechada de um módulo público (`from skeleton.tenancy.context import system_context`, `from skeleton.common.models import OperationalRecord`), acessos por atributo sobre aliases de módulo (`from skeleton.tenancy import context; context.system_context(...)` ou `import skeleton.tenancy.context as ctx; ctx.system_context(...)`) e nomes privados (`_x`) de qualquer módulo `skeleton.*` geram `skeleton.W019`;
- `from skeleton.* import *` gera erro `wildcard_import` (E019);
- importar `skeleton.testing` fora de código de teste (`tests/`, `testing/`, `testing.py` ou `test_*.py`) gera erro `testing_import` (E019);
- importar `command_context` (inclusive via atributo sobre alias) fora da raiz `management/commands/` da app gera erro `command_only_import` (E019), pois somente comandos de operador podem abrir o contexto de sistema da app; `system_context` permanece fora da lista fechada (W019);
- chamadas a `apps.get_model("sk_...", ...)`, `apps.get_model(app_label="sk_...", ...)` ou `apps.get_app_config("sk_...")` com label literal do núcleo fora da raiz `migrations/` geram `skeleton.W019` (em `migrations/` na raiz da app, o modelo histórico via `apps.get_model` é obrigatório e permitido);
- links simbólicos `.py` ou diretórios em symlink dentro do pacote da app geram erro `symlink_source` (E019) em vez de serem pulados;
- todos os diretórios importáveis são analisados, incluindo `build/`, `dist/` e `node_modules/`; apenas `__pycache__` e diretórios iniciados por `.` são ignorados;
- apps first-party (`skeleton.contrib.<pacote>`) obedecem às mesmas regras: seu `service_api` exige dependência declarada (`org.skeleton.calendar`) e seus módulos internos geram `internal_import` (E019). Quando desconhecidas pelo inventário do `package doctor`, aceitam apenas `service_api`.

`package doctor` repete essa análise antes do build usando o inventário alvo (`--inventory`): violações aparecem como `internal_import`, `undeclared_dependency`, `command_only_import` e `unreadable_source`, enquanto módulos internos do núcleo aparecem como `core_import` com `"severity": "warning"` (sem reprovar o doctor).

## Catálogo do núcleo

O núcleo expõe sua própria API de serviços em submódulos de `skeleton.service_api` (epic [#113](https://github.com/alaorneto/skeleton/issues/113)). Serviços do núcleo não têm `app_label` (não dependem de ativação de app) e obedecem integralmente às regras deste contrato (parâmetros keyword-only, `actor` coerente com o contexto, DTOs imutáveis e erros públicos).

| Serviço | Módulo | Métodos | Issue |
|---|---|---|---|
| `IdentityService` | `skeleton.service_api.identity` | `me`, `display_timezone`, `get_person`, `people`, `update_my_preferences`, `update_my_profile` | [#102](https://github.com/alaorneto/skeleton/issues/102), [#475](https://github.com/alaorneto/skeleton/issues/475), [#1079](https://github.com/alaorneto/skeleton/issues/1079) |
| `OrganizationService` | `skeleton.service_api.organizations` | `current`, `my_organizations`, `members`, `groups`, `is_member`, `member_refs`, `administrators`, `settings`, `update_settings`, `limits` | [#103](https://github.com/alaorneto/skeleton/issues/103), [#167](https://github.com/alaorneto/skeleton/issues/167), [#698](https://github.com/alaorneto/skeleton/issues/698) |
| `ExternalAccessService` | `skeleton.service_api.external` | `invite`, `revoke_invitation`, `resend_invitation`, `accesses`, `invitations`, `access_for`, `revoke`, `me`, `signup_policy`, `configure_signup`, `portal_url` | [#532](https://github.com/alaorneto/skeleton/issues/532), [#1422](https://github.com/alaorneto/skeleton/issues/1422), [#1423](https://github.com/alaorneto/skeleton/issues/1423), [#1448](https://github.com/alaorneto/skeleton/issues/1448) |
| `AccessService` | `skeleton.service_api.access` | `can`, `require`, `capabilities`, `granted_record_ids`, `my_groups`, `profile_group`, `grant_member_table_access`, `member_table_access`, `group_members`, `add_group_member`, `remove_group_member`, `grant_record_access`, `revoke_record_access`, `record_grants` | [#104](https://github.com/alaorneto/skeleton/issues/104), [#1059](https://github.com/alaorneto/skeleton/issues/1059), [#1106](https://github.com/alaorneto/skeleton/issues/1106) |
| `ApplicationService`, `ApplicationAdministrationService` | `skeleton.service_api.applications` | `is_enabled`, `require_enabled`, `my_configuration`; administração: `applications`, `application`, `configure` | [#105](https://github.com/alaorneto/skeleton/issues/105) |
| `SuiteService`, `SuiteAdministrationService` | `skeleton.service_api.suites` | `suites`, `suite`, `suite_of`, `configuration`; administração: `suites`, `suite`, `configure`, `settings`, `configure_settings` | [#1149](https://github.com/alaorneto/skeleton/issues/1149) |
| `SetupWizardService` | `skeleton.service_api.setup_wizard` | `progress` | [#1106](https://github.com/alaorneto/skeleton/issues/1106) |
| `AuditService`, `AuditLogService` | `skeleton.service_api.audit` | `history`; log das superfícies do núcleo: `events`, `event`, `related_domain_events` | [#106](https://github.com/alaorneto/skeleton/issues/106), [#110](https://github.com/alaorneto/skeleton/issues/110) |
| `NotificationService` | `skeleton.service_api.notifications` | `notify`, `settings`, `unread_count`, `inbox`, `mark_read`, `archive` | [#107](https://github.com/alaorneto/skeleton/issues/107) |
| `JobService`, `EventService` | `skeleton.service_api.jobs`, `skeleton.service_api.events` | `enqueue`, `publish` | [#108](https://github.com/alaorneto/skeleton/issues/108) |
| `FileService` | `skeleton.service_api.files` | `attach`, `list`, `content`, `download_url`, `external_download_url`, `remove`, `inline_image_upload`, `upload_inline_image`, `bind_inline_images` | [#109](https://github.com/alaorneto/skeleton/issues/109) |
| `DocumentService` | `skeleton.service_api.documents` | `list_templates`, `issue`, `get`, `list_for_record`, `download_url`, `external_documents`, `external_download_url`, `content`, `derive` | [#1187](https://github.com/alaorneto/skeleton/issues/1187), [#1356](https://github.com/alaorneto/skeleton/issues/1356), [#1394](https://github.com/alaorneto/skeleton/issues/1394), [#1445](https://github.com/alaorneto/skeleton/issues/1445) |
| `CommentService` | `skeleton.service_api.comments` | `comments`, `add_comment`, `edit_comment`, `delete_comment`, `restore_comment` | [#187](https://github.com/alaorneto/skeleton/issues/187) |
| `SearchService` | `skeleton.service_api.search` | `search`, `record_recent_access` | [#583](https://github.com/alaorneto/skeleton/issues/583), [#1384](https://github.com/alaorneto/skeleton/issues/1384) |
| `SequenceService` | `skeleton.service_api.sequences` | `next_number` | [#155](https://github.com/alaorneto/skeleton/issues/155) |
| `RecordSealService` | `skeleton.service_api.records` | `seal`, `status`, `verify` | [#527](https://github.com/alaorneto/skeleton/issues/527) |
| `FeedTokenService` | `skeleton.service_api.tokens` | `issue`, `issue_for_record` | [#76](https://github.com/alaorneto/skeleton/issues/76) |
| `RemoteInstanceService` | `skeleton.service_api.remote_instances` | `connections`, `instance`, `organizations`, `organization`, `invoices`, `payments`, `metrics` (só em jobs da organização liberada; [API de gestão](platform-api.md#instância-central-conexões-remotas)) | [#712](https://github.com/alaorneto/skeleton/issues/712) |
| `BillingService` | `skeleton.service_api.billing` | `access_state`, `entitlement`, `storage_allowance`, `check_quota`, `record_usage`, `void_usage`, `check_usage`, `usage`, `subscription`, `list_invoices`, `overdue_invoice`, `packages`, `current_packages`, `change_base_package`, `add_addon`, `remove_addon`, `next_invoice`, `consumption`, `set_contracted_allowance`, `set_overage_cap`, `cancel`, `resume`, `redeem_voucher`, `update_account`, `checkout` | [#404](https://github.com/alaorneto/skeleton/issues/404), [#1040](https://github.com/alaorneto/skeleton/issues/1040), [#1087](https://github.com/alaorneto/skeleton/issues/1087) |
| `FlowService` | `skeleton.service_api.flows` | `start`, `signal`, `instance`, `instances`, `history`, `steps`, `subject_processes`, `tasks`, `open_task_count`, `task`, `claim_task`, `release_task`, `reassign_task`, `complete_task`, `decide_task`, `cancel`, `suspend`, `resume`, `retry` | [#205](https://github.com/alaorneto/skeleton/issues/205) |
| `OutboundService` | `skeleton.service_api.outbound` | `request` | [#1201](https://github.com/alaorneto/skeleton/issues/1201) |
| `AppSecretService` | `skeleton.service_api.app_secrets` | `get` | [#1202](https://github.com/alaorneto/skeleton/issues/1202) |
| `InboundWebhookService` | `skeleton.service_api.inbound_webhooks` | `delivery` | [#1203](https://github.com/alaorneto/skeleton/issues/1203) |
| `PlatformSupportService` | `skeleton.service_api.platform_support` | `publish`, `queue`, `queue_totals`, `queue_entry` (só a app canal de suporte; [canal de suporte da plataforma](extending.md#canal-de-suporte-da-plataforma)) | [#1283](https://github.com/alaorneto/skeleton/issues/1283) |
| `PublicLinkService` | `skeleton.service_api.public_links` | `issue`, `revoke`, `attach_document` (desde 0.33.0) | [#1204](https://github.com/alaorneto/skeleton/issues/1204), [#1404](https://github.com/alaorneto/skeleton/issues/1404) |
| `MailService` | `skeleton.service_api.mail` | `send` | [#1205](https://github.com/alaorneto/skeleton/issues/1205) |

### IdentityService

```python
from skeleton.service_api.identity import IdentityService

me = IdentityService().me(actor=request.user)  # UserProfileInfo
zone = IdentityService().display_timezone(actor=request.user)  # DisplayTimezone (desde 0.16.0)
person = IdentityService().get_person(actor=request.user, user_id=assignee_id)  # PersonSummary
names = IdentityService().people(
    actor=request.user, user_ids=(author_id, assignee_id)
)  # tuple[PersonSummary, ...]: só os membros ativos da organização atual, até 200 ids, uma consulta (desde 0.1.0)
IdentityService().update_my_preferences(actor=request.user, expected_revision=me.revision, timezone="America/Sao_Paulo")
```

| Método | Autorização | Erros |
|---|---|---|
| `me(*, actor) -> UserProfileInfo` | o próprio ator; funciona com ou sem organização no contexto | `Forbidden` (ator divergente) |
| `display_timezone(*, actor) -> DisplayTimezone` (desde 0.16.0) | o próprio ator; funciona com ou sem organização no contexto. Fuso em que a interface mostra horários: o do perfil, o padrão da organização do contexto (só quando houver uma) e o da instância (`SKELETON_DEFAULT_TIMEZONE`, ou UTC); um valor gravado inválido passa ao próximo, sem erro | `Forbidden` (ator divergente) |
| `get_person(*, actor, user_id) -> PersonSummary` | vínculo ativo do ator; `email` só com a capacidade `members.view` | `NotFound` se a pessoa não tiver vínculo ativo na organização atual, mesmo que exista |
| `people(*, actor, user_ids) -> tuple[PersonSummary, ...]` | vínculo ativo do ator; `email` só com `members.view`; quem não tem vínculo ativo na organização atual é omitido | `InvalidInput` (mais de 200 IDs ou ID inválido) |
| `update_my_preferences(*, actor, expected_revision, language=None, timezone=None, color_scheme=None) -> UserProfileInfo` | somente o próprio ator; `color_scheme` (desde 0.4.0) aceita `""` (seguir o sistema), `light` ou `dark` | `InvalidInput` (idioma, fuso ou tema inválido; nada a alterar); `Conflict("stale_revision")` |
| `update_my_profile(*, actor, expected_user_revision, expected_revision, changes) -> UserProfileInfo` | somente o próprio ator; `changes` aceita `first_name`, `last_name`, `display_name`, `timezone`, `language` e `color_scheme` (desde 0.4.0) | `InvalidInput` (campo não permitido ou valor inválido); `Conflict("stale_revision")` em qualquer das duas revisões |

`UserProfileInfo` expõe `sysid`, `email`, `display_name`, `language`, `timezone`, `kind`, `revision` (do perfil, para CAS), `first_name`, `last_name`, `user_revision`, `profile_sysid`, `profile_display_name` (valor gravado, sem fallback), `effective_language`, `effective_timezone` (valor efetivo no contexto: perfil → organização → instância) e `color_scheme` (desde 0.4.0: `""`, `light` ou `dark`). `DisplayTimezone` expõe `name` (nome IANA, sempre válido) e `label` (nome legível para a interface, como "Horário de Brasília" para `America/Sao_Paulo`; fusos sem nome próprio mostram o nome IANA com espaços). Use-o para mostrar horários e o nome do fuso, nunca para gravar: eventos e datas gravados mantêm o próprio fuso. `PersonSummary` expõe `sysid`, `display_name`, `email` (ou `None`) e `kind` (`person` ou `service` para contas de serviço). Nenhum DTO expõe senha, MFA, flags de plataforma ou `auth_version`.

### OrganizationService

| Método | Autorização | Erros |
|---|---|---|
| `current(*, actor) -> OrganizationInfo` | vínculo ativo | `ContextRequired` sem organização |
| `my_organizations(*, actor) -> tuple[OrganizationInfo, ...]` | próprio ator, por autodescoberta; apenas organizações ativas com vínculo ativo; funciona sem organização; no endereço próprio de uma organização (`<slug>.<domínio base>`) devolve apenas a organização do host | `Forbidden` (ator divergente) |
| `members(*, actor, query=None, group_id=None, cursor=None, page_size=25) -> Page[PersonSummary]` | vínculo ativo; `email` só com `members.view` | `NotFound` (grupo de outra organização); `InvalidInput` (busca acima de 100 caracteres, cursor inválido ou `page_size` acima de 100) |
| `groups(*, actor, cursor=None, page_size=25) -> Page[GroupSummary]` | vínculo ativo | `InvalidInput` |
| `is_member(*, actor, user_id) -> bool` | vínculo ativo | `InvalidInput` |
| `member_refs(*, actor, user_ids, include_service_accounts=False) -> tuple[MemberRef, ...]` | vínculos ativos da organização entre `user_ids` (`user_id`, `membership_id`, ordenados por `user_id`), apenas pessoas por padrão e sem nome nem e-mail; vínculo ativo do ator, ou `actor=None` em `system_context` (jobs) | `InvalidInput` (identificador inválido ou mais de 500) |
| `administrators(*, actor, limit=10) -> tuple[PersonSummary, ...]` (desde 0.42.0) | vínculo ativo; pessoas que administram a organização, por nome; `email` só com `members.view`; sem contas de serviço | `InvalidInput` (limite fora de 1 a 50) |
| `settings(*, actor) -> OrganizationSettingsInfo` | vínculo ativo | `ContextRequired` sem organização |
| `update_settings(*, actor, display_name, default_language, default_timezone, brand_color, expected_revision) -> OrganizationSettingsInfo` | administrador da organização | `Forbidden`; `InvalidInput` (idioma fora de `LANGUAGES`, fuso inválido, cor fora de `#RRGGBB`, nome acima de 200 caracteres); `Conflict("stale_revision")` |
| `limits(*, actor) -> tuple[LimitInfo, ...]` (desde 0.6.0) | vínculo ativo com `members.view` ou `members.manage` | `Forbidden` sem a capacidade |

`LimitInfo` traz `metric`, `used`, `limit`, `reserved` (convites pendentes, somente em `members`) e `over_limit`; apenas métricas com limite aparecem ([limites da organização](organization-limits.md)).

`OrganizationSettingsInfo.locked_fields` (desde 0.6.0) lista os campos travados pela plataforma, e `update_settings` responde `Conflict("setting_locked")` a qualquer tentativa de alterá-los. Da mesma forma, `ApplicationState.locked_fields` lista a ativação e os campos de app travados ou geridos pela plataforma (respondendo `Conflict("setting_locked")` em `ApplicationAdministrationService.configure`), enquanto `ApplicationService.my_configuration` já devolve inclusive os campos geridos pela plataforma ([configurações geridas pela plataforma](managed-settings.md)).

As configurações começam em branco com `revision=0` e passam a existir na primeira gravação; valores vazios herdam o padrão da instância, e `has_logo` indica a presença de logo sem revelar a chave de armazenamento. O diretório de membros retorna apenas vínculos ativos de identidades ativas da organização atual, busca por nome de exibição ou nome e omite contas de serviço. A administração de vínculos continua nos serviços de acesso.

### AccessService

| Método | Comportamento | Erros |
|---|---|---|
| `can(*, actor, action, table_key, record_id=None) -> bool` | Equivale a `authorized_queryset(model, user=actor, action=action)` (filtrado pelo registro quando informado); em [tabela derivada](access-control.md#tabelas-derivadas), decide pela âncora com a ação mapeada, e `manage_access` é sempre `False`; tabela desconhecida ou não autorizável, registro inexistente ou de outra organização retornam `False` | `InvalidInput` (ação ou UUID inválidos) |
| `require(*, actor, action, table_key, record_id=None) -> None` | Mesmo comportamento de `can`, mas levantando erro | `NotFound` se ilegível (inclusive de outra organização); `Forbidden` se legível mas sem a ação |
| `capabilities(*, actor) -> tuple[str, ...]` | Capacidades dos papéis internos do ator, ordenadas em tupla (`frozenset` não é admitido pelo contrato) | — |
| `granted_record_ids(*, actor, table_key, record_ids, action="read") -> tuple[UUID, ...]` | Quais de `record_ids` têm concessão de registro viva para o vínculo do ator, um grupo dele ou papel efetivo na organização atual; não dispensa `TablePermission` nem confirma existência (inexistentes e de outra organização são omitidos). Em tabela derivada, retorna as linhas cuja âncora tem a concessão, entre as acessíveis ao ator | `InvalidInput` (tabela não exposta, ação fora de `read`/`update`/`delete`, ID inválido ou mais de 500) |
| `my_groups(*, actor) -> tuple[GroupSummary, ...]` | Grupos vivos do ator na organização | `Forbidden` sem vínculo |
| `profile_group(*, actor, profile_id) -> GroupSummary \| None` | Desde 0.15.0: o grupo gerido que o [perfil de acesso](access-control.md#perfis-de-acesso-das-apps) `profile_id` (`<app>.<perfil>`) mantém na organização, para o setup da app sugeri-lo ao conceder acesso a registros; `None` antes da primeira ativação da app dona | `Forbidden` sem vínculo; `InvalidInput` (identificador inválido) |
| `grant_member_table_access(*, actor, table_key, actions) -> tuple[str, ...]` | Concede ao papel interno `member` as ações informadas em uma tabela exposta, pelo serviço de concessão da gestão de acesso (lock e auditoria); retorna apenas as ações efetivamente acrescentadas (idempotente). Usado pela ação "acesso básico" do calendário | `Forbidden` sem `access.manage`; `InvalidInput` (tabela não exposta, ação inválida, catálogo ou papel indisponível) |
| `member_table_access(*, actor, table_key) -> tuple[str, ...]` | Desde 0.42.0: as ações que o papel interno `member` já tem na tabela exposta, em ordem, para uma tela de configuração dizer se a equipe já tem acesso antes de oferecer `grant_member_table_access` | `Forbidden` sem `apps.manage` nem `access.manage`; `InvalidInput` (tabela não exposta) |
| `group_members(*, actor, group_id) -> tuple[GroupMemberInfo, ...]` | Desde 0.18.0: membros vivos de um grupo de acesso da organização atual (até 500, do mais antigo ao mais recente) | `Forbidden` sem `access.manage`; `NotFound` (grupo inexistente ou de outra organização); `InvalidInput` |
| `add_group_member(*, actor, group_id, user_id) -> GroupMemberInfo` | Desde 0.18.0: inclui um membro ativo da organização em um grupo de acesso pelo serviço da gestão de acesso (lock e auditoria); idempotente quando já pertence ao grupo | `Forbidden` sem `access.manage`; `NotFound` (grupo inexistente ou de outra organização); `InvalidInput` (pessoa sem vínculo ativo ou conta de serviço em grupo privilegiado) |
| `remove_group_member(*, actor, group_id, user_id, expected_revision) -> None` | Desde 0.18.0: remove um membro de um grupo de acesso com CAS (`expected_revision`), lock, auditoria e proteção do último administrador | `Forbidden` sem `access.manage`; `NotFound` (grupo ou vínculo inexistente ou de outra organização); `Conflict("stale_revision")`; `Conflict("last_administrator")`; `InvalidInput` |
| `grant_record_access(*, actor, table_key, record_id, action, group_id=None, role_id=None, membership_user_id=None) -> RecordGrantInfo` | Concede `read`, `update` ou `delete` em um registro a exatamente um grupo, papel ou pessoa (pelo `user_id` do vínculo ativo), via gestão de acesso (lock e auditoria); uma concessão viva idêntica é devolvida sem nova gravação | `NotFound` (registro inexistente, ilegível ou de outra organização); `Forbidden` sem `access.manage`; `InvalidInput` (tabela não exposta ou derivada — cujo acesso é gerido na âncora; ação inválida; nenhum ou mais de um destinatário; destinatário inativo ou de outra organização) |
| `revoke_record_access(*, actor, table_key, record_id, action, group_id=None, role_id=None, membership_user_id=None) -> None` | Revoga a concessão daquele destinatário e ação; sem concessão ativa, nada muda | Os mesmos de `grant_record_access` |
| `record_grants(*, actor, table_key, record_id) -> tuple[RecordGrantInfo, ...]` | Concessões vivas de um registro (até 500, da mais antiga à mais nova), para telas de compartilhamento; exige leitura do registro e `access.manage` | `NotFound` (registro inexistente, ilegível ou de outra organização); `Forbidden` sem `access.manage`; `InvalidInput` (tabela não exposta ou derivada) |

`RecordGrantInfo` contém `sysid`, `table_key`, `record_id`, `action`, `group_id`, `role_id` e `membership_user_id`. `GroupMemberInfo` contém `sysid`, `group_id`, `membership_id`, `user_id` e `revision`. Não existe cache entre chamadas: qualquer revogação surte efeito imediato. A administração completa de ACL permanece nos serviços de gestão de acesso.

### SetupWizardService

| Método | Comportamento | Erros |
|---|---|---|
| `progress(*, actor) -> SetupProgressInfo` | Desde 0.18.0 ([#1106](https://github.com/alaorneto/skeleton/issues/1106)): avalia os [passos do assistente de configuração](extending.md#assistente-de-configuração-da-organização) registrados pelas apps efetivas na organização atual, ordenados por `(order, code)`, indicando quais estão concluídos (`done`), qual é o atual (`current`) e quais estão desbloqueados (`unlocked`), além de `total`, `completed`, `current_number`, `current_code` e `ready` (`completed == total`). Cada predicado `is_done(actor)` roda isolado em savepoint no contexto da requisição e falha fechado (`False`) | `Forbidden` sem vínculo ativo; `ContextRequired` sem organização |

`SetupStepInfo` contém `code`, `label`, `description`, `order`, `number`, `url_name`, `owner_app`, `done`, `current` e `unlocked`. `SetupProgressInfo` contém `steps`, `total`, `completed`, `current_number`, `current_code` e `ready`.

### ApplicationService

| Método | Comportamento | Erros |
|---|---|---|
| `is_enabled(*, actor, app_id) -> bool` | Aceita `app_id` ou `app_label`; retorna `True` se a app estiver instalada, disponibilizada pela plataforma e ativa na organização com suas dependências; app desconhecida retorna `False` | `InvalidInput` (vazio) |
| `require_enabled(*, actor, app_id) -> None` | Mesmo critério de `is_enabled`, mas levanta o erro padronizado | `Unavailable` |
| `my_configuration(*, actor, app_label) -> AppConfiguration` | Configuração da organização para a **própria** app, com todos os campos declarados resolvidos (`AppConfiguration.get(nome)`) | `Forbidden` se o módulo chamador não pertencer a `app_label`; `Unavailable` se a app estiver desativada ou indisponível |

A app chamadora é identificada pelo primeiro frame da pilha fora da API de serviços, do kit de testes e do Django (`apps.get_containing_app_config`), impedindo que uma app leia a configuração de outra. Esse mecanismo assume código de apps confiável no mesmo processo e previne enganos acidentais, não ataques de falsificação de frames. Ativar e configurar apps permanece restrito ao administrador.

### SuiteService

Desde 0.21.0 ([#1149](https://github.com/alaorneto/skeleton/issues/1149)): as [suítes](concepts.md#suíte-de-apps) instaladas como unidade, lidas do registro do núcleo (`SuiteManifest`, carregado do inventário do agente uma vez por processo).

| Método | Comportamento | Erros |
|---|---|---|
| `suites(*, actor) -> tuple[SuiteInfo, ...]` | Todas as suítes instaladas, por `suite_id` | `Forbidden` sem vínculo ativo; `ContextRequired` sem organização |
| `suite(*, actor, suite_id) -> SuiteInfo` | Uma suíte instalada | `InvalidInput` (vazio); `NotFound` para suíte não instalada |
| `suite_of(*, actor, app_id) -> SuiteInfo \| None` | A suíte de uma app (aceita `app_id` ou `app_label`); `None` para app avulsa ou desconhecida | `InvalidInput` (vazio) |
| `configuration(*, actor, suite_id) -> SuiteSettings` | A configuração da suíte na organização ([#1141](https://github.com/alaorneto/skeleton/issues/1141)), com todos os campos declarados resolvidos (valor gravado ou padrão); só uma app membro da própria suíte, ativa, lê | `InvalidInput` (vazio); `NotFound` para suíte não instalada; `Forbidden` se a app chamadora não for membro; `Unavailable` se ela estiver desativada |

`SuiteInfo` contém `suite_id`, `name`, `description`, `version`, `members` (na ordem do manifesto da suíte, obrigatórios primeiro) e `active`: verdadeiro quando todos os membros obrigatórios estão ativos na organização do contexto, com suas dependências. `SuiteMember` contém `app_id`, `app_label` (vazio para um membro que não está registrado), `name`, `version`, `optional` e `enabled` (o mesmo critério de `ApplicationService.is_enabled`). Os DTOs nunca trazem caminhos, digests nem o publicador.

`SuiteAdministrationService` (desde 0.21.0, [#1150](https://github.com/alaorneto/skeleton/issues/1150)) atende a página de apps da organização: a suíte é ativada e desativada inteira e cada membro opcional é ligado e desligado com `ApplicationAdministrationService.configure`, só com a suíte ligada.

| Método | Comportamento | Erros |
|---|---|---|
| `suites(*, actor) -> tuple[SuiteActivation, ...]` | As suítes que a organização pode escolher (disponíveis, ou ligadas que a plataforma retirou), com o estado de cada membro | `NotFound` sem `apps.manage` |
| `suite(*, actor, suite_id) -> SuiteActivation` | Uma suíte | `NotFound` para suíte não instalada, oculta ou sem `apps.manage` |
| `settings(*, actor, suite_id) -> SuiteSettings` | A configuração da suíte, com `revision` e `locked_fields` ([#1141](https://github.com/alaorneto/skeleton/issues/1141)) | `NotFound` para suíte não instalada, oculta ou sem `apps.manage` |
| `configure_settings(*, actor, suite_id, configuration, expected_revision) -> SuiteSettings` | Grava a configuração da suíte (pares `(campo, valor)` mesclados sobre os gravados e validados pelos campos declarados); CAS por `SuiteSettings.revision` (0 antes da primeira gravação) | `NotFound`; `InvalidInput` (campo desconhecido, valor inválido); `Conflict("stale_revision")`; `Conflict("setting_locked")` para campo travado pela plataforma ou gerido por ela |
| `configure(*, actor, suite_id, enabled, expected_revision) -> SuiteActivation` | Liga todos os membros obrigatórios (na ordem das dependências) ou desliga todos os membros (opcionais primeiro), preservando a configuração; CAS por `SuiteActivation.revision` | `InvalidInput` (indisponível, `suite_incomplete`, dependência fora da suíte desligada, app de fora que depende de um membro); `Conflict("stale_revision")`; `Conflict("setting_locked")` |

A configuração da suíte (`SuiteSettings`, com `get(name)` como `AppConfiguration`) é separada da configuração de cada membro: são os campos declarados em `configuration` do manifesto da suíte, comuns a todas as apps dela, gravados na tabela `SuiteConfiguration` da organização. Os campos `managed_by: "platform"` não mudam pela organização; a plataforma os define, como os demais, por trava `suite.<suite_id>.<campo>` ([configurações geridas](managed-settings.md)).

`SuiteActivation` contém `suite_id`, `name`, `description`, `version`, `available`, `contract_required`, `enabled` (todos os obrigatórios ativos), `revision` (a soma das revisões de `AppInstallation` dos membros), `members` (`ApplicationState` de cada membro, obrigatórios primeiro), `optional` e `complete`. `ApplicationState.suite_id` (desde 0.21.0) diz a suíte de uma app. Pelo `ApplicationAdministrationService.configure`, ligar ou desligar um membro obrigatório sozinho é recusado com `InvalidInput` (`suite_member`) e ligar um opcional com a suíte desligada, com `suite_inactive`; a configuração do membro continua editável.

### AuditService

`history(*, actor, table_key, record_id, cursor=None, page_size=25) -> Page[AuditEntry]` devolve o histórico de um registro (do mais recente ao mais antigo), seguindo `authorized_audit_queryset`: administrador da organização ou `TablePermission audit` combinada à leitura do registro (ou restauração autorizada, se excluído). Em [tabelas derivadas](access-control.md#tabelas-derivadas), exige `audit` na tabela âncora e leitura do registro âncora. A filtragem ocorre antes da paginação; falta de permissão, tabela desconhecida ou registro de outra organização retornam `NotFound`.

`AuditEntry` contém `sysid`, `occurred_at` (UTC), `operation`, `record_revision`, `actor_id`, `request_id`, `source` e `changes` — tupla de `FieldChange(name, old, new, redacted)` restrita aos `read_fields` da tabela, com campos sensíveis substituídos por `[REDACTED]` e valores não escalares serializados como texto JSON. A auditoria global da plataforma não passa por este serviço.

`AuditLogService` atende as telas e endpoints de auditoria do núcleo (`/o/<org>/audit/`, `/api/v1/o/<org>/audit/` e `/platform/audit/`):

- `events(*, actor, model_label=None, record_id=None, since=None, until=None, actor_id=None, operation=None, request_id=None, page=1, page_size=25) -> AuditLogPage` devolve página numerada (`items`, `count`, `page`, `page_size`) filtrada via `authorized_audit_queryset` antes da contagem. Filtros de período (`since` inclusivo, `until` exclusivo), ator, operação e requisição apenas restringem o que já é autorizado ([#184](https://github.com/alaorneto/skeleton/issues/184)).
- `event(*, actor, event_id) -> AuditLogEvent` devolve um único evento ou `NotFound`. `AuditLogEvent` inclui os campos publicados na REST (`table_name`, `db_principal` e `changes_json` com as colunas visíveis); `table_name` e `db_principal` (metadados de infraestrutura) vêm vazios para quem não administra a organização nem a plataforma. Sem organização no contexto, `events` e `event` leem a auditoria global e exigem administrador da plataforma (`Forbidden` para demais).
- `related_domain_events(*, actor, request_id) -> tuple[DomainEventSummary, ...]` devolve (somente ao administrador da organização) os eventos de domínio ainda retidos da mesma requisição (tipo, tabela, registro, revisão e momento, nunca `data`).

Em apps, prefira sempre `AuditService.history`, que já valida o acesso ao registro específico.

### NotificationService

```python
from skeleton.service_api.notifications import NotificationService, Recipients

NotificationService().notify(
    actor=request.user,
    type_code="tasks.assigned",
    recipients=Recipients(users=(assignee_id,)),
    payload=(("message", "Nova tarefa"),),
    target_table_key="tasks.task",
    target_id=task_id,
)
```

| Método | Autorização | Erros |
|---|---|---|
| `notify(*, actor, type_code, recipients, payload=(), target_table_key=None, target_id=None, dedupe_key=None) -> NotificationReceipt` | a app chamadora precisa ser dona do tipo (`owner_app`); o ator precisa ler o alvo (em tabela derivada, pela âncora); cada destinatário é reautorizado no fan-out; `actor=None` só em `system_context` (consumidores de eventos) | `Forbidden` (tipo de outra app), `NotFound` (alvo ilegível ou de outra organização), `InvalidInput` |
| `settings(*, actor) -> tuple[NotificationSetting, ...]` (desde 0.7.0) | vínculo ativo; retorna apenas os tipos da app chamadora com `enabled`, `reason` (`mandatory`, `instance_disabled`, `organization_disabled` ou vazio) e `text_source` (`organization`, `instance`, `type`), [#785](https://github.com/alaorneto/skeleton/issues/785) | — |
| `unread_count(*, actor) -> int` | linhas do ator em organizações com vínculo ativo | — |
| `inbox(*, actor, cursor=None, include_archived=False, page_size=25) -> Page[NotificationItem]` | linhas do ator na organização atual (ou em todas as organizações ativas sem tenant); cada item traz `title` e `body` renderizados no idioma do ator no momento do envio (linhas antigas exibem o rótulo) | `InvalidInput` |
| `mark_read(*, actor, ids, read=True) -> int`, `archive(*, actor, ids) -> int` | linhas do ator no tenant atual; idempotentes | `NotFound` (linha de outra pessoa), `InvalidInput` |

`Recipients(users, groups, roles, organization)` é o DTO público de destinatários. Cada app registra seus tipos em `ready()` ([notificações](notifications.md)). Um rollback do chamador não deixa notificações nem jobs pendentes; canais e preferências permanecem internos ao subsistema.

### JobService e EventService

| Método | Autorização | Erros |
|---|---|---|
| `JobService.enqueue(*, actor, job_type, payload=(), idempotency_key=None, run_after=None) -> JobReceipt` | o tipo pertence à app chamadora (`JobType.owner_app`); roda na organização do contexto; `actor=None` permitido em `system_context` | `Forbidden` (tipo de outra app), `InvalidInput` (tipo desconhecido, payload inválido ou `run_after` sem fuso) |
| `EventService.publish(*, actor, event_type, record_id, data=()) -> EventReceipt` | o tipo pertence à app chamadora (`EventType.owner_app`); o ator lê o registro (em tabela derivada, pela âncora); no portal (desde 0.6.0), permitido apenas a partir de um método `allow_external` da app dona, bastando que o registro exista na organização | `Forbidden` (tipo alheio; no portal fora de método `allow_external` de app, `external_not_allowed`), `NotFound` (registro ilegível ou de outra organização), `InvalidInput` |

Tipos registrados sem `owner_app` não podem ser acionados via serviço e respondem `Forbidden` a qualquer chamador — regra que também vale para `NotificationService.notify` e `SequenceService.next_number`.

`JobReceipt` traz `sysid`, `job_type`, `state`, `run_after` e `created` (`False` quando a chave de idempotência já existia); `EventReceipt` traz `sysid`, `event_type`, `record_id` e `occurred_at`. Nenhum recibo devolve o payload. Ambos gravam na transação do chamador (rollback cancela job e evento). Tipos e consumidores são registrados em `ready()` ([jobs](jobs.md), [eventos](events.md)). A `idempotency_key` tem escopo por tipo de job e organização: repetida na mesma organização devolve o job existente; usada por outra organização é recusada sem expor o job alheio ([jobs](jobs.md#enfileirar)).

### FeedTokenService

| Método | Autorização | Erros |
|---|---|---|
| `FeedTokenService.issue(*, actor, name, scope, expires_at) -> IssuedFeedToken` | a própria pessoa (exclui contas de serviço) respeitando a política de MFA; `scope` deve ser escopo de feed registrado (`register_token_scope(..., feed=True)`) | `InvalidInput` (escopo não de feed, nome ou validade inválidos), `Forbidden` |
| `FeedTokenService.issue_for_record(*, actor, name, scope, expires_at, table_key, record_id) -> IssuedFeedToken` | mesmas regras de `issue`, dentro de uma organização, para um registro legível pelo ator (`AccessService.can`); vincula o token ao registro e à sua organização | `NotFound` (registro inexistente, ilegível ou de outra organização), `InvalidInput`, `Forbidden` |

`IssuedFeedToken` traz `sysid`, `prefix`, `scope`, `expires_at` e `text` (exibido apenas nesta resposta). Na view de feed, `skeleton.service_api.tokens.authenticate_feed(request, text, scope=...)` retorna o usuário de um token de feed vivo com aquele escopo ou `None` (incluindo excesso de taxa), cabendo à view responder 404. Tokens de feed nunca autenticam `/api/v1/` ([#76](https://github.com/alaorneto/skeleton/issues/76)). Note que `authenticate_feed(request, text, *, scope)` é função auxiliar para views de feed, não um método `@service_method`.

Tokens emitidos por `issue_for_record` abrem exclusivamente o feed daquele registro ([#669](https://github.com/alaorneto/skeleton/issues/669)): `authenticate_feed` os recusa, e `authenticate_record_feed(request, text, *, scope, table_key)` devolve `RecordFeed(user, organization_id, table_key, record_id)` ou `None`, sob as mesmas recusas e limites. Como o token não carrega permissão própria, a view abre somente a organização do registro (`for_each_organization(..., organization_id=...)`), revalida a autorização a cada pedido e responde 404 caso o ator perca leitura, sem revogar o token.

### FileService

| Método | Autorização | Erros |
|---|---|---|
| `content(*, actor, attachment_id) -> bytes` | desde 0.40.0 ([#1469](https://github.com/alaorneto/skeleton/issues/1469)): leitura do registro alvo; `actor=None` em `system_context` de uma organização, só a app chamadora dona da tabela (o arquivo que um job manda ao provedor); só anexo `available`, conferido pelo tamanho e pelo SHA-256, até 16 MiB | `NotFound` (inexistente, de outra organização, ilegível, pendente, em quarentena ou com bytes que não conferem); `Forbidden` (`caller_not_owner`); `ContextRequired`; `InvalidInput` (acima de 16 MiB) |
| `attach(*, actor, table_key, record_id, filename, stream, content_type=None) -> AttachmentInfo` | `update` no registro alvo; o tipo real é validado pelo conteúdo (`content_type` é apenas indicativo). Desde 0.40.0 ([#1463](https://github.com/alaorneto/skeleton/issues/1463)), `actor=None` em `system_context` de uma organização: a app chamadora anexa a um registro de tabela dela (o arquivo que um job baixou), com as mesmas regras de tipo, tamanho, cota, selo e antivírus | `NotFound` (tabela sem opt-in, alvo inexistente, de outra organização ou ilegível); `Forbidden` (lê sem `update`; `caller_not_owner` sem ator e tabela de outra app; `actor_mismatch` sem ator fora de `system_context`); `ContextRequired` (sem ator e sem organização); `InvalidInput` (tipo, nome ou tamanho); `Conflict("quota_exceeded")` |
| `list(*, actor, table_key, record_id, cursor=None, page_size=25) -> Page[AttachmentInfo]` | leitura do alvo | `NotFound`, `InvalidInput` |
| `download_url(*, actor, attachment_id) -> str` | leitura do alvo e anexo `available`; devolve URL interna cuja view reautoriza a cada requisição | `NotFound` (inclusive pendente ou em quarentena) |
| `external_download_url(*, actor, attachment_id) -> str` | apenas no portal (`allow_external=True`): o `external_reader` de `AttachmentPolicy` decide pelo registro alvo vivo | `NotFound`; `Forbidden` fora do portal |
| `remove(*, actor, attachment_id, expected_revision) -> None` | `update` no alvo; desde 0.40.0 ([#1463](https://github.com/alaorneto/skeleton/issues/1463)), `actor=None` em `system_context` de uma organização para um registro de tabela da app chamadora, com `expected_revision=None` para a revisão atual ([#1465](https://github.com/alaorneto/skeleton/issues/1465)) | `NotFound`, `Forbidden`, `Conflict("stale_revision")` |
| `inline_image_upload(*, actor, table_key, field, record_id=None, draft=None) -> InlineImageUpload` | `update` no registro ou, sem registro, `create` na tabela; o campo em `AttachmentPolicy.image_fields`. Sem registro, assina um rascunho (ou confere o `draft` que o formulário devolveu) e devolve o `draft_record_id` que o registro novo deve receber | `NotFound` (tabela ou campo sem imagens, registro ilegível); `Forbidden`; `InvalidInput` (rascunho vencido ou alheio) |
| `upload_inline_image(*, actor, table_key, field, filename, stream, record_id=None, draft=None) -> InlineImageInfo` | `update` no registro, ou `create` com o rascunho da própria pessoa; idempotente pelo conteúdo (a mesma imagem da mesma pessoa para o mesmo registro devolve a já guardada) | `NotFound`, `Forbidden`, `InvalidInput` (tipo, SVG, imagem truncada, pixels ou bytes acima do limite, rascunho vencido ou alheio), `Conflict("quota_exceeded")`, `Conflict("storage_changed")`, `Conflict("record_sealed")` |
| `bind_inline_images(*, actor, table_key, record_id, texts, expected_revision) -> None` | `update` no registro; `texts` mapeia cada campo de `image_fields` ao Markdown salvo | `NotFound`, `Forbidden`, `Conflict("stale_revision")`, `InvalidInput` (campo sem imagens; citação de imagem de outro registro, pessoa ou organização) |

Os três métodos de [imagens do texto formatado](files.md#imagens-do-texto-formatado) têm `since="0.33.0"` ([#1373](https://github.com/alaorneto/skeleton/issues/1373)). O gateway de registros já liga as imagens em toda criação e edição; uma app que grava o registro pelo próprio serviço monta o editor com `MarkdownTextarea(features=(..., "image"), images=FileService().inline_image_upload(...))`, guarda o `draft` num campo oculto do formulário (e o devolve a `inline_image_upload` no envio), cria o registro novo com o `draft_record_id` e chama `bind_inline_images` na mesma transação, depois de salvar, com a revisão gravada. Sem isso, as imagens de um registro novo continuam provisórias e vencem.

Apps nunca acessam o storage diretamente. O alvo pode ser uma tabela exposta ou [derivada](access-control.md#tabelas-derivadas): em filhos, listar e baixar exigem leitura na âncora, enquanto anexar e remover exigem `update` na âncora. A URL gerada por `download_url` também funciona para filhos (reautorizando a cada pedido), mas a tela genérica de registro e as rotas genéricas de upload continuam restritas a tabelas expostas.

### DocumentService

Emite [documentos para impressão](documents.md#emissão) em PDF a partir de registros de tabelas que declaram `DocumentPolicy`, autorizados pelo registro alvo como no `FileService`. A renderização roda sempre no job `documents.render`: `issue` só valida e enfileira, e o documento volta `pending`. Os métodos têm `since="0.22.0"`, menos `content`, de 0.30.0, `derive`, de 0.31.0, e `external_documents` e `external_download_url`, de 0.35.0. O `DocumentInfo` traz `derived_from` e `derivation_label` desde 0.31.0 (vazios num documento renderizado).

```python
from skeleton.service_api.documents import DocumentService

documents = DocumentService()
templates = documents.list_templates(actor=request.user, table_key="acme_contracts.contract")
info = documents.issue(
    actor=request.user,
    table_key="acme_contracts.contract",
    record_id=contract.sysid,
    template="contrato",  # ou "<app_id>.<slug>", um modelo trazido por uma app
    title="Contrato de prestação de serviços",
    number=numero.formatted,  # por exemplo, do SequenceService
    values={"valor": "R$ 1.200,00"},  # só campos declarados em DocumentPolicy.fields
    idempotency_key=f"contrato:{contract.sysid}",
)
# info.state == "pending"; download_url só responde quando o documento está "available".
```

| Método | Autorização | Erros |
|---|---|---|
| `list_templates(*, actor, table_key) -> tuple[DocumentTemplateInfo, ...]` | membro da organização; a tabela precisa ter política | `NotFound` (tabela sem política) |
| `issue(*, actor, table_key, record_id, template, title, body_markdown=None, values=None, number="", idempotency_key=None) -> DocumentInfo` | leitura e a `issue_action` da política no alvo | `NotFound` (tabela sem política, alvo inexistente, de outra organização, excluído ou ilegível); `Forbidden` (sem a `issue_action`); `InvalidInput` (template, título, número, corpo, marcador ou valor); `Conflict("idempotency_conflict")` (chave usada em outro registro) |
| `get(*, actor, document_id) -> DocumentInfo` | leitura do alvo, conferida a cada chamada | `NotFound` |
| `list_for_record(*, actor, table_key, record_id, cursor=None, page_size=25) -> Page[DocumentInfo]` | leitura do alvo; mais novos primeiro | `NotFound`, `InvalidInput` |
| `download_url(*, actor, document_id) -> str` | leitura do alvo e documento `available`; a view reautoriza a cada pedido | `NotFound` (inclusive pendente, em geração ou com falha) |
| `external_documents(*, actor, table_key, record_id) -> tuple[DocumentInfo, ...]` | apenas no portal (`allow_external=True`): os documentos `available` do registro, mais novos primeiro, até 20, quando o `external_reader` de `DocumentPolicy` aceita o registro vivo e a app da tabela está ativa ([#1445](documents.md#download-pelo-portal-1445)) | `NotFound` (inclusive tabela sem política ou sem leitor, registro excluído ou recusado); `Forbidden("external_only")` fora do portal |
| `external_download_url(*, actor, document_id) -> str` | apenas no portal (`allow_external=True`): o `external_reader` de `DocumentPolicy` decide pelo registro alvo vivo, a app da tabela ativa e o documento `available`; a view do portal reautoriza a cada pedido ([#1445](documents.md#download-pelo-portal-1445)) | `NotFound` (inclusive tabela sem leitor, leitor que nega, pendente ou com falha); `Forbidden("external_only")` fora do portal |
| `content(*, actor, document_id) -> bytes` | leitura do alvo e documento `available`, como em `download_url`; chame num job, porque lê o armazenamento | `NotFound` (como em `download_url`); `Conflict("document_changed")` (o arquivo sumiu do armazenamento ou difere do tamanho ou do SHA-256 gravados ao selar) |
| `derive(*, actor, document_id, content, label, idempotency_key) -> DocumentInfo` | leitura do alvo e documento de origem `available`, como em `content`; chame num job, porque grava no armazenamento | `NotFound` (como em `content`); `InvalidInput` (conteúdo que não é `bytes`, não começa com o original, só o repete, cresce mais de 2 MiB ou não termina em `%%EOF`; etiqueta vazia ou com mais de 80 caracteres; chave inválida); `Conflict("document_changed")`, `Conflict("quota_exceeded")` e `Conflict("idempotency_conflict")` (a chave já usada com outra origem ou outro conteúdo) |

`DocumentTemplateInfo` traz `code`, `name`, `source` (`organization` ou `app`) e `is_default`. `DocumentInfo` traz `sysid`, `table_key`, `record_id`, `template_code`, `title`, `number`, `state`, `error_code`, `page_count`, `size`, `sha256`, `sealed`, `revision`, `created_at` e `rendered_at`; o corpo, os valores e a chave do armazenamento nunca saem do núcleo. `content` devolve os bytes do PDF exatamente como foram selados, para a app que trabalha sobre o arquivo, como uma assinatura digital ([#1356](https://github.com/alaorneto/skeleton/issues/1356)); ele nunca entrega um arquivo trocado ou cortado no armazenamento. Quem emitiu recebe a notificação `documents.ready` quando a geração termina.

### CommentService

Gerencia [comentários](comments.md) em registros de tabelas que declaram `CommentPolicy`, autorizados pelo registro alvo assim como no `FileService` — incluindo [tabelas derivadas](access-control.md#tabelas-derivadas). Todos os métodos têm `since="0.1.0"`:

- `comments(*, actor, table_key, record_id, cursor=None, page_size=25) -> Page[CommentInfo]` lista comentários vivos do mais antigo ao mais novo;
- `add_comment(*, actor, table_key, record_id, body)` exige leitura do alvo;
- `edit_comment(..., comment_id, body, expected_revision)` é restrito ao autor;
- `delete_comment` e `restore_comment(..., comment_id, expected_revision)` aceitam autor ou administrador da organização.

`CommentInfo` devolve o corpo em texto simples, que deve ser renderizado escapado (`skeleton.comments.text.linkify` aplica escape e gera links). Erros possíveis: `NotFound` (tabela sem política ou alvo inexistente, de outra organização ou ilegível), `Forbidden` (sem direito de editar ou excluir), `Conflict("stale_revision")` e `InvalidInput` (corpo vazio, acima de 5 000 caracteres, com caracteres de controle ou menção a quem não é membro ou não lê o registro; veja [menções](comments.md#menções)).

### SearchService

Expõe a [busca global](extending.md#busca-global) sobre tabelas marcadas com `GlobalSearchPolicy` e, desde 0.24.0, sobre os [provedores de busca](extending.md#provedores-de-busca) das apps, para apps que queiram integrá-la às próprias telas (a API REST e a página web chamam o mesmo gateway). Método com `since="0.2.0"`.

```python
from skeleton.service_api.search import SearchService

results = SearchService().search(actor=request.user, query="contr", limit=5)  # SearchResults
for group in results.groups:  # Um SearchGroup por tabela ou provedor com resultado.
    print(group.key, group.label, [(hit.label, hit.detail, hit.url) for hit in group.hits], group.has_more)
```

| Método | Autorização | Erros |
|---|---|---|
| `search(*, actor, query, limit=5) -> SearchResults` | leitura de cada tabela (`TablePermission`, escopos do token e app ativa) e de cada registro (`authorized_queryset`); cada provedor só roda com a app dona efetiva e a porta dele satisfeita, e autoriza pela API de serviços da própria app; tabelas ilegíveis e provedores recusados não geram grupo, assim como grupos sem resultados | `InvalidInput` (`query` fora de 2 a 200 caracteres ou não textual, `limit` fora de 1 a 20 ou não inteiro); `Forbidden` (ator divergente ou pessoa externa); `ContextRequired` (sem organização no contexto). A falha de um provedor nunca é erro da busca: o grupo dele fica de fora |
| `record_recent_access(*, actor, concept, ref) -> None` (desde 0.33.0, [#1384](https://github.com/alaorneto/skeleton/issues/1384)) | apenas o próprio membro no contexto de tenant da organização; requisições de API/token são ignoradas sem gravar; pessoa externa recusada | `InvalidInput` (`concept` fora de `<app>.<slug>` ou `ref` não UUID); `Forbidden` (ator divergente ou pessoa externa); `ContextRequired` (sem organização no contexto) |

`SearchResults` traz `query` (termo normalizado com espaços colapsados) e `groups`, na ordem declarada (tabelas e provedores juntos). Cada `SearchGroup` traz `table_key`, `label` (rótulo do grupo), `hits` e `has_more` (indica haver mais resultados além de `limit`); cada `SearchHit` traz `sysid` e `label` (o campo de título do registro, nunca `__str__`, ou o título dado pelo provedor). A operação é puramente de leitura, sem efeitos, commit ou contexto próprio.

Campos acrescentados em 0.24.0 ([#1245](https://github.com/alaorneto/skeleton/issues/1245)), todos com valor padrão, sem mudar os anteriores:

| Campo | Grupo de tabela | Grupo de provedor |
|---|---|---|
| `SearchGroup.key` | a chave da tabela (igual a `table_key`) | o nome do provedor (`<app>.<slug>`) |
| `SearchGroup.table_key` (já existia) | a chave da tabela | `""` |
| `SearchHit.sysid` (já existia; agora `UUID \| None`) | o `sysid` do registro | `None` |
| `SearchHit.url` | o caminho da página do registro na mesma origem | o caminho da tela da própria app |
| `SearchHit.detail` | `""` | a segunda linha dada pelo provedor (um código, um estado) |
| `SearchHit.badges` (desde 0.33.0, [#1382](https://github.com/alaorneto/skeleton/issues/1382)) | até duas `HitBadge(text, tone)` de sinais de contexto | até duas `HitBadge(text, tone)` de sinais de contexto |

O peso usado para priorizar resultados dentro do grupo é detalhe interno de ordenação e não é exposto em `SearchHit` nem na resposta REST.

Uma app que consome a busca e monta links a partir de `table_key` e `sysid` deve passar a usar `url`, que vale para os dois tipos de grupo. O termo é dado da pessoa: não o grave em log nem o ponha numa URL ([privacidade](privacy.md#termo-da-busca-global)).

### SequenceService

| Método | Autorização | Erros |
|---|---|---|
| `next_number(*, actor, key, at=None) -> SequenceNumber` | a app chamadora é dona da sequência (`owner_app`); numera na organização do contexto; `actor=None` só em `system_context` com organização (consumidores e jobs, desde 0.2.0); no portal (desde 0.6.0), só a partir de método `allow_external` da app dona, com a pessoa externa como ator | `Forbidden` (sequência de outra app, `actor=None` fora de `system_context` ou, no portal fora de método `allow_external` de app, `external_not_allowed`); `ContextRequired` (sem organização); `InvalidInput` (sequência não declarada ou data sem fuso) |

`SequenceNumber` contém `key`, `period`, `number` e `formatted`. O incremento ocorre dentro da transação do chamador: em caso de rollback o número é devolvido, evitando lacunas ([sequências](sequences.md)).

### RecordSealService

| Método | Autorização | Erros |
|---|---|---|
| `seal(*, actor, table_key, record_id, expected_revision, extra_digest="") -> SealInfo` | `update` no registro (tabela exposta ou derivada, pela âncora) | `NotFound` (inexistente, de outra organização ou ilegível); `Forbidden` (lê sem `update`); `Conflict("record_sealed")`; `Conflict("stale_revision")`; `InvalidInput` (tabela sem `TableSpec.seal`, revisão ou `extra_digest` inválidos) |
| `status(*, actor, table_key, record_id) -> SealInfo` | leitura do registro | `NotFound`; `InvalidInput` |
| `verify(*, actor, table_key, record_id, extra_digest="") -> SealVerification` | leitura do registro | `NotFound`; `InvalidInput` |

`SealInfo` contém `sysid`, `sealed`, `sealed_at`, `sealed_by`, `digest` e `revision`; `SealVerification` contém `sysid`, `valid`, `digest` (gravado) e `computed` (recalculado). Selar é sempre ato explícito de negócio da app, sem endpoint genérico. O resumo cobre tabela, registro, organização, colunas de `seal_fields`, anexos vivos (quando congelados pela política) e `extra_digest` (SHA-256 calculado pela app sobre suas partes complementares com `skeleton.common.sealing.digest`, que deve ser repassado em `verify`). O núcleo não assina documentos: entrega o resumo para apps de assinatura digital. Para selar os próprios modelos em processo, a app usa `skeleton.records.sealing.seal_record` ([modelo de dados](data-model.md#registros-selados-526)).

### BillingService

Gerencia a [cobrança](billing.md) da organização. Apps consultam situação de acesso, direitos e cotas, enquanto as telas e a API do núcleo usam os métodos de contratação e faturamento. O serviço possui `access_exempt = True`, permanecendo acessível sob restrição de pagamento para permitir a regularização da conta. Métodos com `since="0.1.0"`, menos os de pacotes e a estimativa da próxima fatura, com `since="0.14.0"` ([#1040](https://github.com/alaorneto/skeleton/issues/1040)).

| Método | Autorização | Erros |
|---|---|---|
| `access_state(*, actor) -> AccessState` | qualquer membro, ou `system_context` | — |
| `entitlement(*, actor, app_label) -> bool` | qualquer membro, ou `system_context`; apps sem preço têm direito garantido | — |
| `storage_allowance(*, actor) -> StorageAllowance` | qualquer membro, ou `system_context` | — |
| `check_quota(*, actor, metric, increment=1) -> None` | qualquer membro, ou `system_context` | `Conflict("quota_exceeded")` acima do limite; `InvalidInput` para métrica não registrada |
| `record_usage(*, actor, meter, idempotency_key, quantity=1, occurred_at=None) -> UsageReceipt` | qualquer membro, ou `system_context`; a app do prefixo do medidor precisa estar ativa | `Conflict("quota_exceeded")`; `Conflict("usage_voided")`; `Unavailable`; `InvalidInput` |
| `void_usage(*, actor, meter, idempotency_key) -> UsageReceipt` | idem | `NotFound` (chave desconhecida); `Conflict("usage_period_closed")`; `Unavailable`; `InvalidInput` |
| `check_usage(*, actor, meter, quantity=1) -> UsageStatus` | idem; não grava | `Conflict("quota_exceeded")`; `Unavailable`; `InvalidInput` |
| `usage(*, actor) -> tuple[UsageStatus, ...]` | qualquer membro, ou `system_context`; medidores das apps ativas | — |
| `subscription(*, actor) -> SubscriptionSummary \| None` | `billing.view` | `NotFound` sem a capacidade |
| `list_invoices(*, actor, page_size=20, cursor=None) -> Page[InvoiceSummary]` | `billing.view` | `NotFound` sem a capacidade |
| `overdue_invoice(*, actor) -> OverdueInvoice \| None` (desde 0.42.0) | `billing.view`; a fatura vencida mais antiga, com `amount_due` (menor unidade), `read_only_at` (o dia em que a organização passa a só leitura; `None` quando já passou ou há pagamento a compensar) e `payment_pending` | `NotFound` sem a capacidade |
| `packages(*, actor) -> tuple[PackageOffer, ...]` | `billing.view`; os pacotes ativos oferecidos (`signup_visible`) e os que a organização tem, pacotes base primeiro, com o preço atual na moeda da conta (o que ela paga, para os dela) | `NotFound` sem a capacidade |
| `current_packages(*, actor) -> OrganizationPackages` | `billing.view`; pacote base, add-ons, troca agendada e saídas agendadas | `NotFound` sem a capacidade |
| `change_base_package(*, actor, code, terms_version="") -> OrganizationPackages` | `billing.manage`; preço maior ou igual vale na hora (a próxima fatura cobra o proporcional e credita o pacote anterior), mais barato no fim do período; o pacote atual de novo desfaz a troca agendada | `NotFound` (código inexistente, inativo, não oferecido ou de add-on); `InvalidInput` (`no_price`, `subscription_not_active`); `Conflict("organization_restricted")` sob restrição |
| `add_addon(*, actor, code, terms_version="") -> OrganizationPackages` | `billing.manage`; vale na hora, com o proporcional na próxima fatura; desfaz uma saída agendada do mesmo add-on | `NotFound`; `InvalidInput` (`already_contracted`, `no_price`, `subscription_not_active`); `Conflict("organization_restricted")` |
| `remove_addon(*, actor, code) -> OrganizationPackages` | `billing.manage`; sai no fim do período já pago, sem reembolso (na hora durante a gratuidade) | `NotFound`; `InvalidInput` (`not_contracted`); `Conflict("organization_restricted")` |
| `next_invoice(*, actor) -> InvoicePreview \| None` | `billing.view`; a fatura que a renovação emitiria se nada mudasse, sem gravar nada; `None` sem assinatura, com a primeira fatura em aberto ou com cancelamento agendado | `NotFound` sem a capacidade |
| `consumption(*, actor) -> Consumption` (desde 0.17.0) | `billing.view`; pacotes, total fixo mensal e, para usuários e espaço, um `ConsumptionMeter` (franquia do pacote base, dos add-ons e contratada, uso, pico, excedente e valor estimado, teto, preços); com a cobrança desligada, só a franquia dos pacotes e o uso, sem preços | `NotFound` sem a capacidade |
| `set_contracted_allowance(*, actor, metric, quantity, expected_quantity) -> Consumption` (desde 0.17.0) | `billing.manage`; `metric` `members` ou `storage` (GB); mais vale na hora (proporcional na próxima fatura), menos ou 0 no fim do período; `expected_quantity` é a quantidade vista (em vigor ou já agendada) | `InvalidInput` (`no_extra_price`, fora de 0 a 100.000, cobrança desligada); `Conflict("stale_revision")`; `Conflict("organization_restricted")` |
| `set_overage_cap(*, actor, members, storage_mb, expected_revision) -> Consumption` (desde 0.17.0) | `billing.manage`; teto do excedente cobrado (`None`: sem teto), com a revisão da assinatura | `InvalidInput`; `Conflict("stale_revision")`; `Conflict("organization_restricted")` |
| `cancel(*, actor, at_period_end=True)`, `resume(*, actor)` | `billing.manage` | `InvalidInput` |
| `redeem_voucher(*, actor, code)` | `billing.manage` | `InvalidInput` com o motivo (`invalid_voucher`, `already_redeemed`, `not_trialing`, `too_many_attempts`) |
| `update_account(*, actor, legal_name, billing_email, tax_id, country) -> None` | `billing.manage` | `InvalidInput` |
| `checkout(*, actor, invoice_id, return_url) -> CheckoutLink` | `billing.manage` | `NotFound` (fatura de outra organização); `InvalidInput` (fatura não aberta ou sem provedor) |

**Medidores de uso.** O módulo exporta `register_usage_meter(code, *, label, unit_label)` para apps declararem consumo por período em `ready()` (`<app_label>.<nome>`), além de `registered_usage_meters()`. `UsageReceipt` traz `meter`, `metered` (`False` sem cobrança ou assinatura ativa), `created` (`False` em chave repetida ou anulação), `used`, `included`, `limit` (`None` para ilimitado) e `overage` (`block`, `bill` ou `unlimited`). `UsageStatus` traz `meter`, `label`, `unit_label`, `used`, `included`, `limit`, `overage`, `period_start` e `period_end`. Consulte os termos de preço em [cobrança](billing.md#medidores-de-uso).

`AccessState` traz `level` e `since`; `StorageAllowance` traz `quota_bytes` (`None` quando ilimitada), `used_bytes` e `overage` (`block` ou `bill`). Para declarar métricas de estado limitáveis por preço sem importar `skeleton.billing`, a app chama `skeleton.service_api.billing.register_quota_metric("<app_label>.<nome>", contador, label=...)` em `ready()` (o livro contábil registra `skeleton_ledger.books` com o nome "Livros contábeis"; `label` desde 0.16.0). Os DTOs de assinatura, item, fatura e pacote trazem apenas identificadores, valores na menor unidade monetária e datas — nunca dados de contato da conta.

**Pacotes e próxima fatura ([#1040](https://github.com/alaorneto/skeleton/issues/1040)).** `PackageOffer` traz `code`, `kind` (`base` ou `addon`), `name`, `description`, `apps` (rótulos, inclusive os membros que as suítes citadas trazem), `suites` (os `suite_id` citados, desde 0.21.0, [#1142](https://github.com/alaorneto/skeleton/issues/1142)), `included_members` e `included_storage_bytes` (a franquia; `None` no pacote base: sem limite de usuários ou o armazenamento padrão), `currency`, `unit_amount`, `extra_member_amount` e `extra_storage_mb_micros` (milionésimos da menor unidade por MB; `None`: o uso para na franquia) e `effective_at` (quando a troca para esse pacote base, a contratação ou, num add-on da organização, a remoção valeria; `None`: agora). `OrganizationPackages` traz `base`, `addons`, `scheduled_base`, `scheduled_for` e `addon_ends` (pares de código e instante). `InvoicePreview` traz `issue_at`, `currency`, `lines` (`InvoicePreviewLine`: `kind`, `description`, `amount`), `subtotal`, `discount` (positivo), `tax`, `total` e `estimated` (sempre `True`: usuários, MB e uso acima da franquia ainda mudam até o fechamento). Até 0.13 o serviço tinha `offers`, `contract`, `remove_item` e `PriceOffer`, removidos em 0.14: troque `contract(price_id=...)` por `change_base_package(code=...)` ou `add_addon(code=...)`, `remove_item(item_id=...)` por `remove_addon(code=...)` e `offers()` por `packages()`.

### FlowService

Desde `0.34.0`, duas consultas complementam o histórico e a caixa de tarefas.

- `subject_processes(*, actor, table_key, sysid) -> tuple[SubjectProcess, ...]` lista as instâncias visíveis do registro, inclusive as encerradas. Cada `ProcessStep` informa etapa, nomes das pessoas ou filas, ausência de responsável e identificador para reatribuição apenas para gestores. Passe o retorno como `processes` ao incluir `skeleton/flows/subject_panel.html` com `organization_id`.
- `steps(*, actor, instance_id, cursor=None, page_size=25) -> Page[StepEntry]` exige leitura da instância. Cada ativação contém decisões (`DecisionEntry`), envios (`SubmissionEntry`), saídas e datas. Valores sensíveis exigem uma tarefa acionável. A retenção é indicada por `purged_at`. Os erros seguem `history`.

Opera os [fluxos de processo](flows.md) registrados por apps via `skeleton.flows.registry`. Embora seja serviço do núcleo (sem `app_label`), toda operação exige que a **app dona do fluxo** esteja ativa na organização (respondendo `Unavailable` caso contrário), e listagens omitem fluxos de apps desativadas. Em `instance`, `history` e `task`, a visibilidade é verificada antes da disponibilidade da app, garantindo que atores sem acesso recebam `NotFound` mesmo quando a app está desativada (de modo semelhante, em `ExternalAccessService`, `revoke_invitation`, `resend_invitation` e `revoke` autorizam o chamador antes de buscar o alvo, respondendo igualmente para alvos inexistentes ou de outra app). Métodos com `since="0.1.0"`.

```python
from skeleton.service_api.flows import FlowService

receipt = FlowService().start(
    actor=request.user,
    flow_key="project_purchases.approval",
    subject_id=purchase.pk,
    data=(("amount", "1200.00"),),
    idempotency_key=f"purchase:{purchase.pk}",
)
inbox = FlowService().tasks(actor=request.user, scope="mine")
FlowService().decide_task(actor=request.user, task_id=task.sysid, expected_revision=task.revision, decision="approved")
```

| Método | Autorização | Erros |
|---|---|---|
| `start(*, actor, flow_key, subject_id, data=(), idempotency_key=None) -> StartReceipt` | a app chamadora é dona do fluxo; o ator lê o registro de negócio e possui a ação de início (`update` por padrão); `actor=None` em `system_context` | `Forbidden` (fluxo de outra app ou sem a ação), `NotFound` (registro inexistente, de outra organização ou ilegível), `InvalidInput`, `Conflict("already_running" \| "definition_changed" \| "idempotency_mismatch" \| "flow_failed")` |
| `signal(*, actor, instance_id, name, data=()) -> SignalReceipt` | a app chamadora é dona; o ator lê a instância; `actor=None` em `system_context` | `Forbidden`, `NotFound`, `InvalidInput`, `Conflict("instance_suspended")` |
| `instance(*, actor, instance_id) -> InstanceInfo`, `history(*, actor, instance_id, cursor=None, page_size=25) -> Page[ActivityEntry]` | quem lê o registro de negócio, quem iniciou, participantes das tarefas ou administrador da organização | `NotFound` |
| `instances(*, actor, flow_key=None, subject_id=None, status=None, cursor=None, page_size=25) -> Page[InstanceInfo]` | mesma regra, filtrada antes de paginar | `InvalidInput` |
| `tasks(*, actor, scope="mine", status=None, approvals_only=False, cursor=None, page_size=25, order="recent") -> Page[TaskSummary]`, `open_task_count(*, actor) -> int` | `mine` e `available` (filas): apenas o que o ator pode executar agora; `all`: tudo o que ele pode ler. `order` (desde 0.42.0, [#1484](https://github.com/alaorneto/skeleton/issues/1484)): `recent`, as mais novas primeiro, ou `due`, o prazo mais antigo primeiro | `InvalidInput` |
| `task(*, actor, task_id) -> TaskDetail` | responsável, candidatos da fila, participantes anteriores ou administrador; campos sensíveis do formulário saem apenas para quem pode agir (`can_act`) | `NotFound` |
| `claim_task`, `release_task`, `reassign_task(…, to_user_id, comment="")`, `complete_task(…, action=None, data=(), comment="")`, `decide_task(…, decision, data=(), comment="")`, todos com `task_id` e `expected_revision`, devolvem `TaskSummary` | responsável ou candidato da fila; reatribuir exige responsável de etapa delegável ou administrador | `NotFound`, `Forbidden`, `InvalidInput`, `Conflict("stale_revision")`, `Conflict` de estado (`instance_suspended`, `instance_closed`, `task_closed`, `not_a_queue_task`, `not_claimed`, `not_a_task`, `not_an_approval`, `flow_failed`) |
| `cancel(…, reason="")`, `suspend(…, reason="")`, `resume`, `retry`, todos com `instance_id` e `expected_revision`, devolvem `InstanceInfo` | administrador da organização; `cancel` também por quem iniciou, se o fluxo permitir | `NotFound`, `Forbidden`, `Conflict("stale_revision" \| "instance_closed" \| "not_running" \| "not_suspended" \| "not_failed")` |

- A ordem de verificação é fixa: visibilidade (`NotFound`) → permissão para agir (`Forbidden`) → revisão (`Conflict("stale_revision")`) → estado da tarefa e da instância. Quem perde a disputa em uma tarefa de fila recebe conflito (não `NotFound`), pois a tarefa encerrada permanece legível à fila.
- Dados de formulário entram como tupla de pares `(campo, valor)`, aceitando somente campos declarados na etapa e na transição selecionada.
- `InstanceInfo.data` e `ActivityEntry` nunca incluem campos sensíveis. Comentários de etapas aparecem no histórico para quem lê a instância e são redigidos apenas na auditoria.
- Todas as operações rodam na transação do chamador: em rollback, nenhuma instância, tarefa, job, evento ou notificação persiste.

### Integrações externas: OutboundService, AppSecretService, InboundWebhookService, PublicLinkService e MailService

Desde 0.22.0 ([#1200](https://github.com/alaorneto/skeleton/issues/1200)). Os cinco serviços servem só à app chamadora (`calling_app_label()`), ativa na organização do contexto, e aceitam `actor=None` em `system_context`. O manifesto declara o que a app usa; o guia está em [integrações externas das apps](extending.md#integrações-externas-das-apps).

| Método | Autorização | Erros |
|---|---|---|
| `OutboundService.request(*, actor, method, url, headers=(), body=None, max_response_bytes=65536, client_certificate=None, timeout_seconds=20) -> OutboundResponse` | app chamadora, só hosts e portas de `runtime.outbound_hosts`; fora de uma requisição HTTP (job, consumidor, comando). `client_certificate` (desde 0.36.0, [#1450](https://github.com/alaorneto/skeleton/issues/1450)) apresenta no handshake TLS a cadeia e a chave PEM (sem senha) de um `ClientCertificate`, para o host que pede TLS mútuo; a chave vai a um arquivo temporário do dono só para o `ssl` carregá-la e é apagada antes da conexão. `timeout_seconds` (desde 0.40.0, [#1480](https://github.com/alaorneto/skeleton/issues/1480)) é o prazo da troca inteira, de 1 a 240 segundos, para o provedor que só responde depois de um trabalho longo; acima do padrão, o banco mantém a transação do job aberta até a resposta | `Forbidden` (`refused:host_not_declared` antes do DNS; `refused:scheme`, `refused:port`, `refused:blocked_address`, `refused:unresolvable`, `refused:invalid_url` do cliente de saída; `outbound_in_request`; `caller_not_app`), `InvalidInput` (método fora de GET, HEAD, POST, PUT, PATCH e DELETE; cabeçalho com quebra de linha; corpo acima de 16 MiB (1 MiB antes de 0.40.0, [#1469](https://github.com/alaorneto/skeleton/issues/1469)); limite de resposta fora de 1 byte a 16 MiB (1 MiB antes de 0.40.0, [#1463](https://github.com/alaorneto/skeleton/issues/1463)); prazo fora de 1 a 240 segundos; `client_certificate` que não é um `ClientCertificate` com PEMs válidos ou par que o `ssl` recusa, sem o conteúdo), `Unavailable` (app desativada; `network_error`, com nova tentativa do job) |
| `AppSecretService.get(*, actor, name) -> SealedSecret \| None` | só a app que declarou o segredo em `runtime.secret_fields`, em `system_context` de uma organização; um segredo de `"scope": "instance"` (desde 0.23.0, [#1208](https://github.com/alaorneto/skeleton/issues/1208)) é o valor único gravado pela plataforma, o mesmo em todas as organizações | `ContextRequired`, `Forbidden` (`caller_not_app`), `InvalidInput` (segredo não declarado), `Unavailable` |
| `InboundWebhookService.delivery(*, actor, delivery_id) -> InboundDeliveryData` | só a app dona do webhook, em `system_context` da organização da entrega | `ContextRequired`, `Forbidden` (`caller_not_app`), `InvalidInput`, `NotFound` (outra organização, outra app ou inexistente) |
| `PublicLinkService.issue(*, actor, scope, table_key, record_id, expires_at, max_uses=1) -> IssuedLink` | app chamadora com o escopo declarado e o handler registrado, numa tabela dela; com `actor`, a pessoa lê o registro. Num escopo `"permanent": true`, `expires_at=None` e o link não vence (desde 0.33.0, [#1404](https://github.com/alaorneto/skeleton/issues/1404)); com `"accepts_post": true` também, ele aceita POST sem gastar uso, até `failure_limit` respostas 4xx na hora (desde 0.37.0, [#1453](https://github.com/alaorneto/skeleton/issues/1453)) | `ContextRequired`, `Forbidden` (`caller_not_app`, `foreign_table`), `InvalidInput` (escopo, validade futura de até 90 dias, ou `None` só no escopo permanente, 1 a 100 usos), `NotFound`, `Unavailable` |
| `PublicLinkService.attach_document(*, actor, link_id, document_id) -> bool` | só a app que emitiu o link; `actor` lê o documento, `available`. Uma vez: o mesmo documento de novo devolve `False`. O handler responde `PublicLinkDocument()` e o núcleo entrega o PDF (desde 0.33.0, [#1404](https://github.com/alaorneto/skeleton/issues/1404)) | `Forbidden` (`caller_not_app`), `InvalidInput`, `NotFound` (link inexistente, revogado ou de outra app; documento ilegível, de outra organização ou indisponível), `Conflict("document_attached")` |
| `PublicLinkService.revoke(*, actor, link_id) -> bool` | só a app que emitiu o link; `False` se já estava revogado | `Forbidden`, `InvalidInput`, `NotFound` |
| `MailService.send(*, actor, to, subject, text, html=None, idempotency_key) -> MailReceipt` | app chamadora, numa organização | `ContextRequired`, `Forbidden` (`caller_not_app`), `InvalidInput` (endereço, quebra de linha no endereço ou assunto, tamanhos, chave), `Conflict("idempotency_mismatch")`, `Unavailable` |

`OutboundResponse` traz `status`, `headers` (pares com nomes em minúsculas), `body_base64` e `truncated`, com `header(name)`, `content()`, `text()` e `json()`; redirecionamentos voltam como 3xx. `SealedSecret` traz o texto cifrado e o keyring, nunca mostra o valor em `repr`/`str` e decifra em `reveal()`. `AppSecretField` (desde 0.29.0, [#1341](https://github.com/alaorneto/skeleton/issues/1341)) é a coluna de um modelo da própria app para a credencial de um registro (o token de cada conta ligada, a chave de cada certificado enviado), cifrada sempre com `APP_SECRET_ENCRYPTION_KEYS`: a app grava o texto no serviço dela e lê um `SealedSecret`; o texto vazio fica vazio, sem keyring ([segredos de app](extending.md#integrações-externas-das-apps)). `InboundDeliveryData` traz `sysid`, `code`, `event_id`, `event_type`, `content_type`, `received_at`, `body_base64` (vazio depois da retenção curta) e `body_purged`, com `content()`, `text()` e `json()`. `IssuedLink` traz `sysid`, `scope`, `path`, `url` (vazio sem endereço público), `expires_at`, `max_uses` e `token`, que só existe nesta resposta. `MailReceipt` traz `sysid`, `state` e `duplicate`.

`register_inbound_webhook("<app>.<código>", verifier, job, max_body_bytes=262144)` (o limite do corpo desde 0.41.0, [#1495](https://github.com/alaorneto/skeleton/issues/1495), até 10 MiB) e `register_public_link("<app>.<escopo>", handler)` são funções de registro em `ready()`, não métodos de serviço; os contratos do verificador e do handler estão em [webhooks recebidos por apps](webhooks.md#webhooks-recebidos-por-apps) e [links públicos de apps](access-control.md#links-públicos-de-apps). O email está em [notificações](notifications.md#email-enviado-por-apps).

### Memo de leitura por requisição

`request_memo(namespace, key, loader)` guarda o resultado de uma leitura até a requisição terminar ([#1222](https://github.com/alaorneto/skeleton/issues/1222), desde 0.24.0). É uma função de `skeleton.service_api`, não um método de serviço.

Cada método de serviço é autossuficiente: autoriza e lê o que precisa. Uma página que chama oito métodos sobre o mesmo registro lê e autoriza esse registro oito vezes. Com o memo, a leitura acontece na primeira chamada e as outras recebem o mesmo valor:

```python
from skeleton.service_api import ServiceAPI, request_memo, service_method


class TaskService(ServiceAPI):
    app_label = "tasks"

    @service_method(read_only=True, since="1.4")
    def project(self, *, actor: User, project_id: UUID) -> ProjectInfo:
        """Devolve um projeto legível pelo ator."""
        return self._project(actor, project_id)

    @service_method(read_only=True, since="1.4")
    def open_tasks(self, *, actor: User, project_id: UUID) -> Page[TaskInfo]:
        """Lista as tarefas abertas de um projeto legível pelo ator."""
        project = self._project(actor, project_id)  # Não lê de novo na mesma requisição.
        ...

    def _project(self, actor: User, project_id: UUID) -> ProjectInfo:
        return request_memo("tasks.project", project_id, lambda: self._read_project(actor, project_id))

    def _read_project(self, actor: User, project_id: UUID) -> ProjectInfo:
        project = authorized_queryset(Project, user=actor, action="read").get(pk=project_id)
        return ProjectInfo(sysid=project.pk, name=project.name, revision=project.revision)
```

| Parte | Regra |
|---|---|
| `namespace` | `"<app_label>.<nome>"`, em minúsculas: diz o que está guardado. Outro formato levanta `ValueError` |
| `key` | Qualquer valor hashable que distingue uma leitura da outra: os identificadores e os filtros de que ela depende. O ator, a organização e o tipo de contexto não precisam entrar: o núcleo já os põe na chave |
| `loader` | Função sem argumentos que faz a leitura já autorizada. Uma exceção dela sobe para quem chamou e não fica guardada: `NotFound` é decidido de novo na chamada seguinte |
| Valor | DTO imutável, tupla, `frozenset` ou tipo primitivo, os mesmos tipos que um método de serviço devolve. Modelo, queryset, lista, dicionário, gerador e `float` são recusados com `TypeError` |

Como o valor é isolado e quando deixa de valer:

- **Só nesta requisição.** O valor vive no memo da requisição ou, num job, na unidade de trabalho de uma organização. Nunca fica no processo nem passa para outra requisição. Fora de uma requisição ou de um contexto de organização, o `loader` roda a cada chamada.
- **Só neste contexto.** A chave junta banco, organização, ator e tipo de contexto (membro, portal, sistema, plataforma, escopos de token). O que foi lido para um ator ou para o portal nunca responde a outro.
- **Só até a primeira gravação.** Qualquer gravação de registro na requisição encerra o memo: criar, editar, excluir, restaurar, `update()` e `delete()` de queryset, `bulk_create` e gravações em tabelas operacionais do núcleo. O que estava guardado é descartado e o `loader` passa a rodar a cada chamada até a requisição terminar. A requisição é uma transação só; um valor lido depois da gravação poderia ser o de um savepoint desfeito mais adiante. Uma página que só lê não grava nada, e o memo dura a página inteira.
- **Não concede acesso.** O memo guarda o que o serviço já autorizou para aquele ator naquele contexto. Guarde o resultado depois da autorização, nunca um dado bruto que outro método entregaria sem conferir.

Quando não usar:

- Leitura que uma gravação por SQL direto pode mudar durante a requisição (por exemplo, o próximo número de uma sequência). Esse tipo de gravação não passa pelos modelos de registro e o memo não fica sabendo.
- Valor que precisa refletir o instante da chamada: relógio, fila de jobs, resposta de serviço externo.
- Cache entre requisições. O memo não substitui o cache por processo do núcleo nem um índice no banco.

Uma app que usa `request_memo` declara `compatibility.skeleton` com piso `REQUEST_MEMO_CORE_MINIMUM` (0.24.0). Nos testes, cada teste abre o próprio contexto, então o memo nunca passa de um teste para outro.

### Superfícies do núcleo sobre os serviços

A REST e as páginas HTML do núcleo atuam como camadas finas sobre estes serviços ([#110](https://github.com/alaorneto/skeleton/issues/110)), preservando exatamente o comportamento observável:

- `GET/PATCH /api/v1/me/` e a página de perfil usam `IdentityService`;
- `GET /api/v1/organizations/`, a página inicial e o painel da organização usam `OrganizationService`;
- `GET/PUT /api/v1/o/<org>/apps/...` e `/o/<org>/apps/...` usam `ApplicationAdministrationService`, exibindo no formulário a mensagem específica do serviço (dependência, disponibilidade ou valor) e respeitando `ApplicationState.configuration_valid` (padrão `True`, indicando se a configuração gravada ainda cabe no manifesto);
- `/o/<org>/audit/`, `/api/v1/o/<org>/audit/` (incluindo filtro por registro) e `/platform/audit/` usam `AuditLogService`, mantendo a paginação numerada e os campos publicados.

Todos os erros de serviço passam por um único mapeamento HTTP (`skeleton.api.errors.service_error_response`), e recursos com `If-Match` usam `if_match_precondition()` para manter 412 `revision_conflict` em revisão desatualizada. Os recursos administrativos de acesso (papéis, grupos, concessões, convites e vínculos) e o gateway genérico de tabelas seguem diretamente sobre `skeleton.access.services` e as policies; o núcleo não expõe página própria de diretório de membros (atendendo apps via `OrganizationService.members`). A cota de armazenamento por organização vem de `StorageQuota` definida pela plataforma ou de `SKELETON_FILES_ORG_QUOTA_BYTES` (desligada por padrão), com reserva sob lock ([#61](https://github.com/alaorneto/skeleton/issues/61)); veja [arquivos e anexos](files.md).

A biblioteca de calendário é a implementação de referência de app first-party com `CalendarService` ([#111](https://github.com/alaorneto/skeleton/issues/111)).

## Testes obrigatórios

Para cada método público, comprove nos testes:

- **Caminho autorizado:** retorno válido em DTO, sem campos sensíveis.
- **Default deny:** ator sem `TablePermission` ou sem acesso ao registro recebe `NotFound` (leitura) ou `Forbidden` (ação).
- **Organizações A/B:** nenhum dado de B aparece em retorno, contagem ou mensagem de erro quando o contexto é A.
- **App desativada ou indisponível:** levanta `Unavailable`.
- **Ator divergente do contexto:** levanta `Forbidden`.
- **Comandos:**
  - CAS com duas chamadas na mesma revisão: uma vence e a outra recebe `Conflict`;
  - `idempotency_key` repetida não duplica;
  - rollback do chamador não deixa efeitos colaterais nem eventos.
- **Contrato:** `assert_service_contract(ServiceClass)` do kit.

Execute os testes em PostgreSQL com a role runtime, conforme o [AGENTS.md](../AGENTS.md), e registre na [evidência de testes](testing-evidence.md) somente o que foi realmente executado.

### Kit de testes de contrato

O módulo `skeleton.testing.service_api` é distribuído no wheel do core, levanta `AssertionError` e funciona com `pytest` ou `unittest`:

| Helper | Prova |
|---|---|
| `assert_service_contract(Service)` | Estrutura do E018 somada a anotações de retorno restritas a DTO congelado, `Page[T]`, tupla, enum de texto ou primitivo (nunca modelo, `QuerySet`, `dict`, `list`, `Any` ou `float`), parâmetros anotados (exceto `actor`) e docstring com `Autorização:`, `Erros:` e `Efeitos:` |
| `build_service_scenario(Model)` | Cria organizações A/B, `member` com `TablePermission` completa em ambas, `denied` em A sem permissão, `outsider` sem vínculo e app ativa nas duas. Identidades, organizações, papéis e vínculos usam os serviços públicos via `skeleton.testing.people` ([testes](testing.md#pessoas-organizações-e-grupos-em-fixtures)); permissões, ativação e registros são preparados em `system_context`. `scenario.password` fornece a senha aleatória por processo para testes com login |
| `scenario.caller(fn, user=..., organization=...)` | Executa `fn(actor)` em contexto próprio (contextos não aninham nem trocam de ator) |
| `assert_tenant_isolated(call, foreign=[...], allowed_errors=(NotFound,), expected_count=None)` | Garante que nenhum UUID, código ou título de B apareça em retorno, página ou erro (`foreign` vazio levanta `TypeError`; erro fora de `allowed_errors` reprova; contagem só é verificada com `expected_count`) |
| `assert_denied_as_not_found(call, missing=...)` | Prova que acesso negado devolve `NotFound` idêntico ao de um alvo inexistente |
| `assert_unavailable_when_disabled(call, disabled=scenario.application_disabled)` | Comprova `Unavailable` com a app desativada após validar uma chamada de controle com a app ativa (outro erro de serviço é aceito no controle por provar passagem pela checagem de disponibilidade) |
| `assert_rejects_other_actor(call)` | Comprova `Forbidden(code="actor_mismatch")` para ator diferente do contexto (ou `None` fora de `system_context`); passe como "outro ator" uma pessoa plenamente autorizada |
| `assert_cas_conflict(first, second, reread=None)` | Comprova que, em duas escritas sobre a mesma revisão, uma vence e a outra recebe `Conflict("stale_revision")`; com `reread`, confirma que o estado final não foi alterado após o conflito |

Como o cenário grava linhas confirmadas, execute-o sempre na fixture de banco isolado — nunca em um banco compartilhado. Projetos derivados importam `from skeleton.testing.database import skeleton_db` em `conftest.py`: a fixture deixa o schema `skeleton` no template migrado a cada teste como `skeleton_owner` (lê o template do cache ou migra uma vez por processo, reaproveita o schema entre testes ou o recria a partir de um `pg_dump`, isolando cada worker do `pytest-xdist`; veja [testes](testing.md#fixture-distribuída-em-paralelo-e-com-template)), executa as asserções como `skeleton_runtime` e exige banco descartável (`TEST_DATABASE_URL`, `TEST_MIGRATION_DATABASE_URL`, nome terminado em `_skeleton_test`, diferente de `DATABASE_URL` e `SKELETON_TEST_ALLOW_SCHEMA_RESET=1`). Como apps nascem indisponíveis, use `skeleton.testing.applications.open_app(label)` antes do cenário para simular a liberação pela plataforma. Veja `tests/integration/test_notes_service_api.py` como referência completa; o gerador já cria `tests/conftest.py` e `tests/test_service_api.py` prontos com esses testes.

### Limites da verificação

- Imports dinâmicos (`importlib.import_module`, `__import__`, caminhos resolvidos em runtime) escapam da análise estática.
- Padrões indiretos como `import skeleton.tenancy.context as ctx` seguido de `ctx.system_context(...)` ou `from skeleton.tenancy.context import *` não são rastreados por análise de fluxo. `get_user_model()` e FKs declaradas por string (`"sk_tenancy.Membership"`) são cobertas por checks próprios.
- Os checks validam estrutura, não semântica: garantir que o método chama `authorized_queryset` e não vaza dados requer os testes do kit.
- Enquanto `W019` permanecer como aviso, evitar imports de módulos internos do núcleo depende também da revisão de código.

## Documentação por app

O arquivo `docs/service-api.md` de cada app deve conter:

1. **Visão geral:** por que e quando outras apps usariam esta API.
2. **Dependência:** `app_id` e faixa de versão recomendada para o manifesto consumidor.
3. **Serviços:** para cada classe e método, assinatura, descrição, seções Autorização, Erros e Efeitos e um exemplo de chamada.
4. **DTOs:** campos, tipos e significado.
5. **Eventos publicados** (se houver): tipos e payload.
6. **Encaixes de interface** (se houver): os [encaixes](extending.md#encaixes-de-interface) que a app declara (nome, tipo, sujeito e tela) e as contribuições que registra em encaixes de outras apps.
7. **Histórico de versões:** métodos e encaixes adicionados, depreciados e removidos.

O modelo pronto está no skill `service-api` (`references/templates.md`).

## O que a API de serviços não é

- Não é RPC remoto nem substitui a API REST para clientes externos.
- Não é atalho de privilégio: ser código Python não concede autorização, e `system_context` não é oferecido a consumidores.
- Não substitui eventos de domínio para reações assíncronas.
- Não compartilha transações entre organizações: toda chamada pertence exclusivamente à organização do contexto atual.

## Busca textual

Desde `TEXT_SEARCH_CORE_MINIMUM = "0.34.0"`, `skeleton.service_api` exporta estas funções. Declare `compatibility.skeleton` com esse piso para consumi-las. A app autoriza antes de pesquisar. O serviço devolve DTOs depois da paginação.

```python
from skeleton.access.policies import authorized_queryset
from skeleton.service_api import search_queryset, parse_query, match_text

rows = authorized_queryset(Note, user=actor, action="read")
found = search_queryset(rows, fields=("code", "title"), term=term)
result = match_text(parse_query(term), [title, summary])
```

`search_queryset` filtra e ordena sem conceder acesso. Use apenas campos textuais diretos de `read_fields` fora de `sensitive_fields`. A função rejeita outros campos e consultas inválidas com `ValidationError`. Prefira a tupla de `search_fields` para usar os índices da tabela. Para nomes e endereços, use `config="simple"`, sem radical, também em `parse_query`. `match_text` aceita uma sequência de textos em ordem de prioridade ou um mapa de texto para peso. Devolve `score` (zero sem correspondência) e `positions` com índice do campo, início e fim exclusivo. A avaliação não concede acesso a documentos em memória.

`OrganizationService.members` mantém o limite de 100 caracteres, o filtro de grupo e a exigência de vínculo ativo. A busca por nome e sobrenome ignora acentos e aceita palavras em qualquer ordem. Só quem tem `members.view` pesquisa por e-mail e recebe o endereço. A consulta usa paginação por relevância, sem consulta mantém o cursor por identificador.
