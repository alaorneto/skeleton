# Controle de acesso e contexto organizacional

Uma organização é a fronteira de isolamento de dados que o código chama de **tenant**. Autenticar responde "quem é a pessoa?"; autorizar responde "ela pode executar esta ação neste registro desta organização?". Alice pode ter acesso em Alfa e em Beta sem que uma permissão concedida em Alfa tenha efeito em Beta. Consulte [autorização e contexto](concepts.md#autorização-e-contexto) e [identidade e organizações](concepts.md#identidade-e-organizações) para a visão geral.

## Papel, grupo, permissão e concessão

O controle de acesso combina controle baseado em papéis (RBAC) com regras de visibilidade e concessões por registro. O acesso efetivo depende de todas as camadas em conjunto, nunca da simples existência de um papel ou de um UUID:

- **Papel (`Role`)**: conjunto de permissões organizacionais, como leitor ou administrador. A associação direta a uma pessoa é `MemberRole`.
- **Grupo (`AccessGroup`)**: reúne vínculos de pessoas (`GroupMember`), como a equipe Financeiro. Pode receber papéis via `GroupRole`; não tem relação com `auth.Group` do Django.
- **Permissão de tabela (`TablePermission`)**: autoriza uma ação — como `read` ou `update` — sobre um tipo de registro. Sem ela, a ação é negada inclusive ao proprietário.
- **Concessão de registro (`RecordGrant`, ou grant)**: compartilha uma ação sobre uma linha específica com um vínculo, grupo ou papel. Não dispensa a permissão de tabela, o vínculo ativo nem o isolamento organizacional. Apps consultam quais registros têm concessão para o ator via `AccessService.granted_record_ids`, nunca pelas funções internas de `skeleton.access.policies`, e concedem ou revogam via `AccessService.grant_record_access` e `revoke_record_access`, sob a mesma autorização das telas (`access.manage`), nunca gravando `RecordGrant` diretamente.
- **Visibilidade**: define quem pode ler uma linha — apenas o proprietário (`private`), os membros do grupo indicado (`group`) ou todos os membros da organização (`organization`). Visibilidade nunca concede permissão de edição.

## Entradas públicas

O código da aplicação deve sempre entrar pelos helpers públicos de contexto e autorização:

```python
from skeleton.access.policies import authorized_queryset, require_record_action
from skeleton.tenancy.context import tenant_context, system_context

with tenant_context(organization_id=org_uuid, actor=user, source="job:export"):
    rows = authorized_queryset(Note, user=user, action="read")
    # Avalie/materialize antes de sair do contexto.
    result = list(rows.values("sysid", "title"))
```

`authorized_queryset(model, *, user, action='read', include_deleted=False)` aplica o filtro de autorização antes de paginação ou contagem. `require_record_action(record, *, user, action)` revalida um registro específico. Nunca exponha resultados de `_base_manager`, `all_objects` ou relações reversas como alternativa.

Para decidir acesso de muitas pessoas a um único registro — como no fan-out de notificações —, use `users_who_can_read(record, user_ids)`. A função aplica as mesmas regras e a mesma ordem de `require_record_action` (vínculo ativo, papéis efetivos, `TablePermission`, administrador, proprietário, visibilidade e concessões) com um número fixo de consultas, validada por teste de equivalência pessoa a pessoa. Endpoints continuam usando `authorized_queryset`.

A listagem de tabelas legíveis no painel, no catálogo e no seletor (`skeleton.records.services.readable_specs`) avalia o acesso por tabela com uma única consulta de `table_permissions` e verifica a ativação de cada app uma vez por app, em vez de executar uma autorização completa por tabela. Sua equivalência com `authorized_queryset` é garantida por teste, e nada fica em cache entre chamadas.

## Algoritmo

As verificações ocorrem rigorosamente nesta ordem; falhar em uma camada nunca é compensado por outra:

1. Organização ativa, usuário ativo e não excluído, e `Membership` ativa e viva nessa organização.
2. Papéis efetivos: `MemberRole` vivos somados aos `GroupRole` vivos dos grupos em que há `GroupMember` vivo. O acesso é decidido **no início da requisição e vale até ela terminar** ([decisão por requisição](#decisão-por-requisição)): vínculo, papéis, capacidades e permissões de tabela são lidos uma vez e reutilizados pelas decisões seguintes da mesma requisição, e nunca entre requisições. Uma revogação vale na requisição seguinte, ou já na decisão seguinte quando a própria requisição grava numa tabela de acesso.
3. `TablePermission` obrigatória para a ação. Uma concessão de registro não a substitui. O padrão é negar (`default deny`); o papel `member` não recebe permissões automaticamente.
4. Leitura: o ator é o proprietário, **ou** `visibility=organization`, **ou** `visibility=group` e o ator integra o `owning_group`, **ou** existe `RecordGrant read` para seu vínculo, grupo ou papel efetivo.
5. Atualização e exclusão: o ator é o proprietário **ou** existe `RecordGrant` específico para a ação. Compartilhar leitura com a organização ou com um grupo nunca concede escrita. Cada concessão vale só para a sua ação: `RecordGrant update` ou `delete` não inclui a leitura, assim como `TablePermission update` não inclui `read`. Quem precisa ver o registro para alterá-lo pelas telas recebe também `RecordGrant read` (veja [Concessões de registro pelas telas](#concessões-de-registro-pelas-telas)).
6. Restauração: exige permissão `restore` e condição de proprietário ou administrador. Ler uma marca de exclusão (tombstone) também exige autorização de restauração: chamar `authorized_queryset(..., include_deleted=True)` ou `require_record_action` sobre um registro excluído com outra ação levanta `PermissionDenied`.
7. O papel interno `organization_admin` possui concessões reconciliadas para tabelas elegíveis e exceção explícita à visibilidade **apenas dentro da própria organização** — salvo em tabelas que declarem `TableSpec(admin_reads=False)`, onde o papel administrativo não lê sem concessão ([contêiner sem leitura administrativa](#contêiner-sem-leitura-administrativa)). A flag global `is_superuser` não dispensa vínculo nem papel nas rotas organizacionais.
8. Administrador da plataforma é definido exclusivamente por `is_platform_admin` (`skeleton/accounts/platform.py`): usuário autenticado, ativo, não excluído, com `is_staff` e `is_superuser` simultaneamente (apenas um dos dois não basta). Esse predicado liga `Context.platform_admin` e a GUC `skeleton.platform_admin`, libera a auditoria global (`authorized_audit_queryset`), responde `has_perm` e controla menus e selos nos templates (context processor `platform_admin` e filtros `platform_admin`).
   - Os serviços globais da plataforma (disponibilidade de apps, operações de release e telas de plataforma de apps) compartilham o guard único `require_platform_context(user, capability=None)`, que exige o predicado (ou um papel limitado portador da `capability`), MFA quando exigido pela política, `user` igual ao ator do contexto e contexto global sem organização.
   - `update_platform_user` e `deactivate_user` bloqueiam os administradores ativos em ordem de `sysid` (`FOR UPDATE`) antes da identidade alvo e recusam com `LastPlatformAdministrator` (409, sem escrita parcial) qualquer alteração que deixaria a plataforma sem administrador ativo; dois rebaixamentos concorrentes serializam e um deles recebe 409.

### Decisão por requisição

Desde [#1168](https://github.com/alaorneto/skeleton/issues/1168), o vínculo, os papéis efetivos, as capacidades, o papel de administrador e as permissões de tabela do ator são calculados uma vez por requisição. Antes, cada decisão os recalculava, e uma página chegava a ler o vínculo cinco vezes. A decisão de segurança que substitui a regra de #227 ("recalcular a cada decisão"):

- **Onde fica.** No memo da requisição (`skeleton.tenancy.context.request_cache`), criado por `request_context` e descartado ao fim dela. Num job ou comando, o `tenant_context` aberto sem requisição cria o próprio memo, que vive só aquela unidade de trabalho. Nada vai para módulo, cache por processo, Redis ou sessão: **não existe cache de autorização entre requisições**.
- **Chave.** Banco, organização, ator do contexto, contexto de sistema, auditor da plataforma, escopos do token e a pessoa avaliada. Nada passa de uma organização para outra nem de um contexto para outro.
- **O começo da requisição.** O `tenant_context` valida o vínculo lendo a linha (não só `exists()`) e a guarda; as policies partem dela. Um `tenant_context` aninhado da mesma requisição, organização e ator não lê o vínculo de novo.
- **O que roda em toda chamada.** Recusa no contexto externo (portal), exigência de organização e as verificações do ator em memória (autenticado, ativo, não excluído). O contexto externo continua negando todo poder de membro antes de qualquer memo.
- **Escritas que mudam o acesso.** Uma gravação pelo ORM (`save`, `delete`, `restore`, `update` e `bulk_create` dos registros) em `Membership`, `Organization`, `User`, `Role`, `MemberRole`, `AccessGroup`, `GroupMember`, `GroupRole`, `TablePermission` ou `TableDefinition` (atributo `invalidates_access_memo`) encerra o reuso pelo resto da requisição (`skeleton.common.context.access_changed`). Daí em diante, toda decisão lê o banco, inclusive depois de um savepoint desfeito: uma concessão revertida nunca fica guardada.
- **Permissões de tabela.** A primeira decisão de tabela da requisição lê, numa instrução, todas as permissões de tabela dos papéis do ator ([#1221](https://github.com/alaorneto/skeleton/issues/1221)). Essa leitura responde a qualquer tabela e ação pelo resto da requisição, e os menus leem dela. Antes era uma consulta por tabela, uma por tabela e ação e outra para os menus. A regra não mudou: a permissão só conta quando a tabela está disponível e não excluída no catálogo, e a ausência de permissão nega. Uma requisição que não decide tabela não faz a leitura.
- **Querysets autorizados.** Desde [#1343](https://github.com/alaorneto/skeleton/issues/1343), o queryset que `authorized_queryset` monta para um mesmo modelo, ação e `include_deleted` é montado uma vez por requisição e guardado junto com o vínculo e os papéis do ator. Numa tabela derivada, o queryset do contêiner vem desse mesmo memo, e as tabelas derivadas de um contêiner o compartilham, inclusive quando vêm de apps diferentes. Antes, cada chamada refazia os filtros, e uma página com várias apps chegava a 41 chamadas. Quem chama recebe sempre um clone: o `filter` dele nunca chega à chamada seguinte, e o guardado nunca é avaliado. As verificações (contexto externo, tabela registrada, app ativa, escopo do token, permissão de tabela) continuam em toda chamada. Uma escrita que muda o acesso descarta o memo junto com o resto, e uma concessão de registro gravada no meio da requisição aparece na chamada seguinte, porque é subconsulta.
- **O que não é guardado.** Concessões de registro (`RecordGrant`) e a visibilidade por grupo continuam subconsultas da própria consulta autorizada; `roles()` e `group_ids()` seguem como subconsultas.
- **Estado das apps.** Disponibilidade, contratação e ativação também são um portão de autorização: continuam no memo da requisição (`application_states`) e **não** vão para o cache por processo, pela mesma regra.

`tests/integration/test_request_access_memo.py` cobre uma leitura por requisição, revogação na requisição seguinte, escrita e rollback na mesma requisição, A/B, unidade de trabalho de job e o portal. `tests/integration/test_table_permission_load.py` compara cada decisão de tabela com a consulta por tabela e ação que havia antes, e cobre tabela indisponível, tabela excluída, mudança de permissão na mesma requisição e A/B. `tests/integration/test_authorized_queryset_memo.py` cobre a montagem única com um clone por chamada, o contêiner compartilhado pelas tabelas derivadas, a concessão e o papel gravados no meio da requisição, o `filter` de quem chama e o fim do memo com a requisição.

### Exemplo com Alfa e Beta

Suponha que Alice e Bob tenham vínculo ativo e `table.read` em Alfa. Alice cria uma nota privada: ela consegue lê-la, mas Bob não. Quando Alice muda a visibilidade para `organization`, Bob passa a ler a nota, mas ainda não pode editá-la. Mesmo um `RecordGrant update` para Bob não libera a edição se ele não tiver `table.update`.

Em Beta, Alice pode exercer outro papel e Bob pode nem ter vínculo. Nada concedido em Alfa abre a nota em Beta, e um grupo chamado Financeiro em cada organização são dois grupos distintos. Revogar `MemberRole`, `GroupMember` ou um `RecordGrant` surte efeito já na requisição seguinte.

Criar um registro exige `table.create`; o proprietário inicial é o ator e a visibilidade nasce `private`. Alterar `owner`, `visibility`, `owning_group` ou a lista de concessões (ACL) exige `manage_access` **e** ser proprietário ou administrador da organização. Esses campos nunca são aceitos pelo `PATCH` comum, e o servidor valida sempre que o proprietário está ativo e que o grupo está vivo na mesma organização.

## Tabelas derivadas

Quando uma app possui um contêiner editado pela equipe — como uma área de trabalho e seus itens, ou um documento e suas linhas —, as tabelas filhas não precisam de controle de acesso próprio. O filho é um `OrganizationRecord` não exposto que declara no `TableSpec` a chave estrangeira para o registro que decide o acesso:

```python
register(
    TableSpec(
        model=WorkItem,  # OrganizationRecord, não exposto
        description="Item de uma área de trabalho.",
        read_fields=("workspace", "title", "status"),
        write_fields=(),
        expose_api=False,
        access_parent="workspace",  # FK para a tabela que decide o acesso
    )
)
```

Uma tabela que declara `access_parent` é uma **tabela derivada**. A **âncora** é o `SecuredRecord` exposto no fim da cadeia de `access_parent`, a no máximo 3 chaves estrangeiras de distância (por exemplo, `WorkItemLine` com `access_parent="item"` chega à área de trabalho passando pelo item). A app usa `authorized_queryset` e `require_record_action` no filho normalmente, e a decisão é delegada à âncora com a ação mapeada:

| Ação pedida no filho | Ação exigida na âncora |
|---|---|
| `read` | `read` |
| `create`, `update`, `delete`, `restore` | `update` |
| `manage_access` | sempre negada: o acesso é gerido na âncora |
| `audit` | `audit` na tabela âncora e `read` no registro âncora; tombstones de filhos ou filhos sob elos intermediários excluídos exigem também `restore` na tabela âncora ([histórico](#auditoria-autorizada)) |

Regras estruturais (verificadas pelo check [`skeleton.E042`](checks.md)):

1. Apenas um `OrganizationRecord` que não seja `SecuredRecord` nem `OperationalRecord`, com `expose_api=False` e escopo de organização, pode declarar `access_parent`.
2. `access_parent` deve apontar para uma `ForeignKey` concreta do próprio modelo, com `null=False`, `on_delete=PROTECT` e listada em `immutable_fields`: um filho nunca troca de pai.
3. O destino pertence à mesma app e deve ser a âncora (um `SecuredRecord` com `expose_api=True`) ou outra tabela derivada, sem ciclos e com no máximo 3 saltos.
4. `TablePermission`, escopo de token e concessões são avaliados na **tabela âncora**, usando a ação mapeada. A tabela derivada não recebe `TablePermission` nem `RecordGrant`, sendo recusada pela gestão de acesso.
5. A app da tabela derivada precisa estar ativa na organização, como em qualquer outra tabela.
6. Se a âncora ou qualquer elo intermediário estiver excluído logicamente (tombstone), o filho fica invisível, inclusive para `restore`: restaure o pai primeiro.
7. A derivação ocorre exclusivamente em Python: nada muda no banco, na RLS, nos triggers ou na especificação congelada da infraestrutura. O isolamento entre organizações continua garantido pela RLS e pelo contexto.

Como criar um filho ainda não possui instância para revalidar, use `require_parent_action(WorkItem, workspace, user=..., action="create")` (de `skeleton.access.policies`), que confirma se `workspace` é o alvo de `access_parent` e se o ator pode alterá-lo (resolvendo até a âncora quando o pai também é derivado). `users_who_can_read(filho, ids)` espelha a âncora viva e devolve vazio se a âncora ou algum elo tiver tombstone. `skeleton.access.derivation.is_authorizable(model)` e `is_derived(model)` informam se uma tabela aceita autorização e se é derivada; todo serviço do núcleo que autoriza por tabela consulta essas funções.

Permanecem fechados para tabelas derivadas: o gateway genérico de registros, a API REST genérica e o OpenAPI, o seletor de referências, as operações de registro, o catálogo e a concessão de `TablePermission` e `RecordGrant`, a exportação e importação CSV, a interface declarativa e o sujeito de fluxo. Cabe à própria app expor os filhos em suas páginas e serviços.

### Contêiner sem leitura administrativa

Quando um contêiner guarda dados sigilosos (como um prontuário clínico) que nem o papel `organization_admin` deve ler sem concessão explícita, a app declara `admin_reads=False` no `TableSpec` da âncora (`SecuredRecord` exposto; `skeleton.E058` recusa a declaração fora desse caso):

- **Leitura restrita em todas as superfícies:** `authorized_queryset(..., action="read")`, `users_who_can_read`, a API REST genérica, as páginas genéricas, a busca global, a exportação CSV, os downloads e APIs de anexos, os comentários, as menções e o histórico de auditoria deixam de aplicar o atalho de `organization_admin` tanto no contêiner quanto em todas as tabelas derivadas dele. Sem ser proprietário, sem visibilidade aberta e sem `RecordGrant read`, o administrador recebe 404 (ou lista vazia).
- **Concessão libera normalmente:** ao receber um `RecordGrant read` no contêiner, o mesmo administrador passa a ler o contêiner e os derivados em todas as superfícies; revogar a concessão fecha a leitura imediatamente.
- **Gestão preservada:** `manage_access`, `RecordAccessView`, `create_record_grant` e `AccessService.grant_record_access`/`revoke_record_access`/`record_grants` continuam acessíveis a quem tem `access.manage` para conceder, revogar e administrar o contêiner pelo UUID, sem vazar os dados nem o nome de exibição antes de haver concessão de leitura.
- **Contrato em testes:** apps validam a declaração na role runtime do PostgreSQL com `assert_admin_read_restricted_contract` em `skeleton.testing.derived`.

## Capacidades e papéis internos

Uma **capacidade** é um direito administrativo da organização, como gerir pessoas ou apps. Capacidades provêm exclusivamente de **papéis internos** declarados em código (`skeleton/access/capabilities.py`, registro `BUILTIN_ROLES`). Um papel customizado nunca recebe capacidade, mesmo que reutilize o código de um papel interno — editar papéis jamais escala privilégios.

| Papel interno | Capacidades |
|---|---|
| `organization_admin` | todas: `members.view`, `members.manage`, `invitations.manage`, `admission.decide`, `admission.configure`, `apps.manage`, `access.manage`, `identity.configure`, `integrations.manage`, `flows.manage`, `notifications.manage` (os avisos da organização, [#785](https://github.com/alaorneto/skeleton/issues/785)), `documents.manage` (os templates de documento, [#1185](https://github.com/alaorneto/skeleton/issues/1185)) |
| `people_manager` (gestor de pessoas) | `members.view`, `members.manage`, `invitations.manage`, `admission.decide` |
| `app_manager` (gestor de apps) | `apps.manage` |
| `process_manager` (gestor de processos) | `flows.manage`: administra os [fluxos de processo](flows.md#autorização) como o administrador, e nada fora deles ([#407](https://github.com/alaorneto/skeleton/issues/407)) |
| `member` | nenhuma |

`has_capability(user, cap)` e `require_capability(user, cap)` consultam os papéis efetivos (diretos e via grupo) do tenant atual a cada chamada, sem cache: revogar `MemberRole` vale na requisição seguinte, e uma capacidade em Alfa não vale em Beta. `organization_admin` permanece como o único administrador pleno, sendo o único a ter exceção de visibilidade em `authorized_queryset`, proteção de último administrador e verificação na função SQL `skeleton.assert_user_deactivation`.

Cada recurso administrativo exige sua capacidade correspondente: vínculos exigem `members.view` para leitura e `members.manage` para alteração; convites exigem `invitations.manage`; papéis, grupos, associações, permissões de tabela e concessões exigem `access.manage`. A configuração de apps continua restrita ao administrador. Quem possui outra capacidade recebe **404** em recursos fora da sua delegação, como se não existissem; quem não possui capacidade alguma mantém o 403 histórico.

Qualquer capacidade exige MFA quando `SKELETON_REQUIRE_ADMIN_MFA` está ligado, inclusive nas rotas de apps, cujo guarda aplica a mesma barreira antes da view. A organização pode endurecer a exigência para seus administradores ou para todos os membros, mas nunca afrouxar a política da plataforma ([quem precisa cadastrar o MFA](authentication-sso.md#mfa-cifrado-e-obrigatório)). A [área de configuração da organização](ui-design.md#navegação) (`/o/<org>/admin/`) exibe apenas as seções correspondentes às capacidades do ator: o item "Configuração" no pé do menu lateral aparece somente para quem enxerga algum item, e o hub responde 404 a quem não vê nenhum. Reorganizar links na interface não altera autorização — cada tela continua revalidando no servidor.

**Regra contra escalada:** quem não tem `access.manage` só pode convidar usando papéis sem capacidade e não pode desativar nem remover pessoas que possuam papel com capacidade (403, sem escrita); o seletor de papéis do convite aplica a mesma restrição. A rotina `reconcile_builtin_roles` (também disponível em `manage.py reconcile_builtin_roles`) cria os papéis internos ausentes em cada organização ativa, em uma transação por organização, de forma idempotente; se houver um papel customizado colidindo com um código interno, o comando reporta o conflito para que o papel seja renomeado antes de repetir a execução.

### Contas de serviço

Uma **conta de serviço** é um membro não humano destinado a integrações (webhooks, ERPs e scripts). Ela é modelada como um `User` com `account_type=service` — reutilizando proprietário, políticas e ator de auditoria —, mas fica vinculada permanentemente a uma única organização (`service_organization`). A capacidade `integrations.manage` governa tanto as contas de serviço quanto os [webhooks](webhooks.md) da organização. `create_service_account(*, actor, name)` e `deactivate_service_account(*, actor, user)`, em `skeleton.accounts.services`, exigem `integrations.manage` sob `organization_lock`; apenas o administrador possui essa capacidade, e o gestor de pessoas não cria, desativa nem altera o vínculo de uma conta de serviço (403).

- A conta recebe email sintético `svc-<uuid>@service.invalid`, senha inutilizável e `local_password_allowed=False`. Um `CHECK` no banco proíbe `is_staff`, `is_superuser` ou senha local em contas de serviço, e o trigger de infraestrutura de `User` torna `account_type` e `service_organization` imutáveis.
- Possui exatamente um vínculo, pertencente à organização que a criou: `Membership.clean` recusa qualquer outra organização (400).
- Nunca recebe papel com capacidade, seja diretamente (`MemberRole`) ou por grupo (`GroupMember` em grupo com papel privilegiado, ou `GroupRole` privilegiado em grupo que a contenha), retornando `400 service_account_role`. Papéis sem capacidade, como `member`, são permitidos.
- Desativar a conta revoga seus papéis, grupos e concessões, desativa o vínculo e a identidade, incrementa `auth_version` e desativa na mesma transação os webhooks cujo principal é a conta (`principal_deactivated`). Tentar operar sobre conta de outra organização ou sobre uma pessoa humana responde como indisponível.
- Aparece identificada nas listas como `(conta de serviço)` no HTML e pelo campo `account_type` na API de vínculos. Fica de fora das listas e contagens da plataforma (`/platform/users/` e seletores de administrador), que respondem 404 para o detalhe.

## Administração de acesso

Os serviços em `skeleton.access.services` administram vínculos, papéis, grupos, associações, permissões de tabela e concessões de registro, sempre exigindo a capacidade correspondente. As páginas HTML e a API REST encaminham essas operações pelo mesmo despachante, `skeleton.access.resources` (`create_resource`, `update_resource` e `delete_resource`). A revogação de convites passa por `skeleton.tenancy.invitations.revoke_invitation`, que valida a capacidade e a organização do convite. `TablePermission` aceita apenas tabelas de negócio expostas e ações suportadas, nunca identidades globais nem tabelas técnicas. `RecordGrant` valida um alvo `SecuredRecord` vivo na mesma organização e um destinatário ativo — o UUID enviado pelo cliente não é suficiente.

Qualquer mudança capaz de remover o último administrador bloqueia `Organization` dentro de `atomic`, abrangendo desativação ou remoção de `Membership`, `MemberRole`, `GroupRole` e relações de grupo. Isso evita que requisições concorrentes aprovem duas remoções com base no mesmo estado anterior; em caso de conflito, nada é gravado. Remover uma `Membership` revoga `MemberRole`, `GroupMember` e `RecordGrant` do vínculo antes de marcar a exclusão. Papéis e grupos com referências vivas exigem revogação prévia explícita, e papéis internos são protegidos.

**Saída voluntária.** Qualquer pessoa pode sair de uma organização quando desejar por meio de `skeleton.access.services.leave_organization(user, *, expected_revision=None)`, na página `/o/<org>/leave/` (`GET` confirma sem alterar; `POST` exige CSRF e a revisão do vínculo) ou via `POST /api/v1/o/<org>/membership/leave/` (com `If-Match` trazendo a revisão do vínculo). Sair não exige capacidade: o serviço adquire `organization_lock()` sem ator, bloqueia apenas o vínculo do próprio ator (seguindo a ordem Organization → vínculo), revoga `MemberRole`, `GroupMember` e `RecordGrant`, desativa e exclui logicamente o vínculo e encerra com `ensure_last_admin()`.

O último administrador recebe 409 sem alterações e precisa designar outro administrador antes de sair. O ator deve ser o do contexto atual, e o acesso cai já na requisição seguinte (`/o/<org>/` passa a responder 404). Retornar à organização exige novo convite, aprovação ou designação: nem a confirmação de email do JIT de SSO nem os fluxos de domínio verificado ou de link de ingresso podem readmitir automaticamente quem saiu.

Um `POST` sobre `Membership` existente executa a mesma transição de desativação que um `PATCH`, revogando `MemberRole`, `GroupMember` e `RecordGrant` e preservando a proteção do último administrador; reativar não restaura essas associações. O `restore` persiste o valor de `is_active` escolhido pelo serviço no mesmo CAS de restauração. Um vínculo inativo, porém não excluído, segue o ciclo de vida normal de remoção, mantendo todas as validações de organização, ACL e último administrador.

Desativar ou excluir logicamente o `User` global verifica **todas** as organizações em que ele é membro ativo, não apenas a atual. No PostgreSQL, `skeleton.assert_user_deactivation(uuid)` é uma função `SECURITY DEFINER` restrita pertencente ao migrator (credencial de migrations): executa com os privilégios do proprietário apenas para manter bloqueios e verificar administradores nas organizações, sem escrever dados de negócio nem abrir contexto organizacional amplo.

O privilégio público `EXECUTE` dessa função é revogado. A conexão runtime exige o plano de plataforma autenticado, enquanto operações offline usam a credencial owner; chamar `system_context(reason=...)` numa conexão runtime comum não a transforma em owner. Violações de integridade tornam-se `LastAdministrator`, e a tela `/platform/users/<id>/` responde 409 com rollback, nunca erro SQL ou 500.

### Pessoas, convites e grupos pelas telas

As telas de **Pessoas**, **Grupos** e **Papéis e permissões** ([#1485](https://github.com/alaorneto/skeleton/issues/1485)) mostram e mudam o acesso como um conjunto, sem que a pessoa precise conhecer as tabelas de ligação:

- **Quem pode o quê e por onde.** `skeleton/access/overview.py` explica o acesso: papéis e grupos de cada vínculo, o que abrem em cada aplicativo, a origem de cada acesso e por que algo não aparece (nenhum papel dá acesso, aplicativo desligado). Quem decide continua sendo `skeleton.access.policies` (`table_permissions`, da própria pessoa); a tela só explica essa resposta e nunca abre `system_context`. Os nomes vêm de rótulos, nunca de chaves.
- **Mudar tudo numa operação.** `skeleton/access/assignments.py` grava o conjunto numa transação, sob `organization_lock()`, chamando os serviços de cada ligação: `set_member_access` (papéis e grupos de uma pessoa), `bring_back_member`, `save_group` (dados, papéis e pessoas), `save_role` (dados e grade de permissões), `add_group_members` e `revoke_record_grants`. A versão enviada pela tela resume todas as ligações exibidas: se qualquer uma mudou, a operação é recusada com `ConcurrentUpdate` (409) e nada é gravado. A proteção do último administrador e a revogação imediata são as mesmas dos serviços.
- **Página da pessoa** (`/o/<org>/access/memberships/<vínculo>/edit/`). Trocar papel ou grupo mostra antes o que a pessoa ganha e perde; só a segunda confirmação grava. Quem ainda não tem acesso vai direto à escolha do papel. O gestor de pessoas (`members.manage` sem `access.manage`) lê papéis e grupos pelo nome e não os muda. O menu "…" leva a **Copiar o acesso de outra pessoa**, que só preenche a tela, e a **Remover da organização**.
- **Convidar pessoa** (`/o/<org>/access/invitations/new/`, `invitations.manage`) é o único caminho para pôr alguém na organização; `/o/<org>/access/memberships/new/` redireciona para ele. O convite leva o papel e, para quem tem `access.manage`, os grupos (`InvitationGroup`), aplicados no aceite. Se o endereço é de quem já fez parte **desta** organização, a mesma tela oferece trazer a pessoa de volta, com papel e grupos escolhidos de novo; em qualquer outro caso, a resposta é a mesma, exista ou não uma conta com o endereço. O endereço nunca vai para uma URL. Sem vagas, a tela diz as duas saídas. O link do convite só segue por e-mail.
- **Convites.** Os vencidos vêm primeiro. **Reenviar** troca o segredo e a validade, com a revisão exibida; **Convidar com outro papel** substitui o convite. Quem não tem `access.manage` não reenvia nem substitui um convite com grupos ou com papel administrativo.
- **Remover pessoa.** A tela diz o que se perde, oferece passar as tarefas abertas dos fluxos para outra pessoa (só a quem administra fluxos, [passar as tarefas de uma pessoa](flows.md#passar-as-tarefas-de-uma-pessoa)) e mostra o que cada aplicativo informa pelo [encaixe `skeleton.member_leaving`](extending.md#encaixes-de-interface). Tarefas e saída vão na mesma transação.
- **Grupos e papéis.** Um grupo nasce com nome, papéis e pessoas numa tela, e um papel, com a grade de permissões; o código interno é gerado do nome. Grupos e papéis em uso não têm botão de excluir: a tela diz o que tirar antes. Os geridos por um aplicativo ([perfis](#perfis-de-acesso-das-apps)) só aceitam pôr e tirar pessoas do grupo.

As telas genéricas de papéis de membros, membros e papéis de grupos e permissões de tabelas continuam respondendo nos endereços antigos, e a API REST não mudou: `POST /api/v1/o/<org>/memberships/` ainda usa `skeleton.access.services.member_by_email`, que não revela se um endereço tem conta na instância. Pôr de novo no grupo quem já está nele responde "Esta pessoa já está no grupo X." (código `unique`: na API, 409 `integrity_conflict`), nunca o nome da restrição do banco.

### Concessões de registro pelas telas

Em **Papéis e permissões › Acessos a um registro**, o registro é escolhido pelo nome de exibição: o mesmo campo de título que as listas e os seletores de referência usam (`ModelUISpec.list.title_field`, senão `title`, `name` ou `code` entre os `read_fields`). Digitar parte do nome na tabela escolhida acha o registro (prefixo, fragmento a partir de três caracteres e aproximação, como no seletor de referências); com vários registros do mesmo nome, o campo vira a lista deles para escolher um. O UUID continua aceito, e uma tabela sem nome de exibição só aceita o UUID. A busca (`skeleton.access.record_targets.find_grant_records`) passa por `authorized_queryset` da tabela na organização corrente e só aceita tabelas elegíveis para concessão, então nunca lista registros de outra organização, de tabela que o ator não lê ou que ele não vê. A lista junta as ações dadas à mesma pessoa, grupo ou papel no mesmo registro e mostra o registro pelo nome; um registro excluído ou fora da leitura do ator aparece como "Registro que você não vê", sem o identificador. **Retirar** revoga juntas as ações da linha, com a revisão de cada uma.

Cada ação concede só a si mesma (passo 5 do [algoritmo](#algoritmo)). O núcleo **não** faz `update` nem `delete` incluírem a leitura na avaliação da política: a escrita nunca implica leitura em nenhuma camada (permissão de tabela, visibilidade ou concessão), e mudar isso ampliaria o acesso de concessões já gravadas. Em vez disso, para **Editar** e **Excluir**, a tela oferece **Também deixar ver o registro**, marcado: a tela cria as duas concessões pelo mesmo serviço, na mesma transação, e não repete a leitura que o destinatário já tem. A API continua criando uma concessão por chamada.

Uma concessão vale só para o registro escolhido. Quando o registro aponta para registros de outras tabelas de negócio (como um calendário gerido por outra app), a tela avisa, depois de criar a concessão, quais tabelas são essas (`linked_tables`, pelas chaves estrangeiras preenchidas do modelo, sem ler os registros ligados): o acesso a eles é concedido à parte.

### Perfis de acesso das apps

Uma app pode oferecer perfis de trabalho prontos (#1059) em vez de pedir ao administrador que monte papéis e grupos à mão. No manifesto, `runtime.access_profiles` declara cada perfil (`id` `<app_label>.<nome>`, `label`, `description` opcional e `table_permissions` sobre tabelas **da própria app**), e `runtime.access_profile_contributions` acrescenta permissões sobre tabelas da própria app a um perfil de outra app, pelo `id` ([manifesto](extending.md#manifest-ativação-e-superfícies-próprias)). Um perfil dá apenas permissões de tabela: nenhum campo de capacidade existe, e só papéis internos dão capacidades, então pôr alguém no grupo de um perfil nunca dá poder administrativo nem muda a [proteção do último administrador](#administração-de-acesso).

Em cada organização, `skeleton.access.profiles.reconcile_app_profiles(*, organization_id)` mantém, para cada perfil de app **efetiva**, um `Role` gerido (código derivado do `id`, como `orders-clerk`, e nome igual ao `label`) com as permissões do perfil somadas às contribuições de apps efetivas, um `AccessGroup` gerido com o mesmo nome e o `GroupRole` entre os dois. A reconciliação roda sob `organization_lock()`, na transação da mudança, sempre que uma app muda de estado efetivo na organização (`configure_application`, ativação pela cobrança ou pela plataforma, `assign_app`, `unassign_app`), após cada `migrate` (sincronização do catálogo, que cobre a atualização de uma app) e pelo comando idempotente `python manage.py reconcile_app_profiles [--organization <slug>]`; fora do contexto da própria organização, abre o contexto de sistema daquela organização apenas. Ela grava pelos modelos, com auditoria pelos triggers:

- permissões que faltam são concedidas e as que sobram são revogadas (exclusão lógica), inclusive as de uma app contribuinte desativada, na mesma transação;
- o papel de um perfil cuja app deixou de ser efetiva fica sem permissões, mas o grupo e seus membros permanecem para a reativação;
- uma contribuição para perfil que nenhuma app instalada oferece fica inerte;
- um grupo da organização com o mesmo nome nunca é tomado: o grupo gerido recebe o sufixo " (app)" e a reconciliação reporta o caso (o comando escreve o aviso).

Papéis e grupos geridos trazem `managed_by_app` (a app) e `profile_id`, colunas imutáveis no guard do banco e `NULL` nos registros da própria organização. Os serviços de acesso recusam com `ManagedRecord` (409 `managed_by_app` na API e na tela, sem gravar) editar ou excluir papel ou grupo gerido, conceder ou revogar permissão de tabela de papel gerido e atribuir ou revogar papel de grupo gerido (`skeleton.access.services.require_unmanaged`). O administrador continua pondo e tirando pessoas do grupo, pode atribuir o papel gerido a uma pessoa ou a outro grupo e concede acesso a registros ao grupo normalmente; a app encontra o grupo do perfil por `AccessService.profile_group` ([API de serviços](service-api.md#accessservice)). As listas de papéis, grupos, permissões de tabela e papéis de grupos marcam esses registros com "Oferecido por <app>" e não oferecem ações sobre eles; a página da app na plataforma lista os perfis que ela oferece e para quais contribui. Perfis inválidos são recusados no `package build` e no `package doctor` e reportados por `skeleton.E057`.

**Quem usa, na página da app** (desde 0.42.0, [#1486](https://github.com/alaorneto/skeleton/issues/1486)). `/o/<org>/apps/<app_label>/admin/` mostra as pessoas de cada perfil e os outros papéis que abrem a app (`skeleton.access.app_users`), só para quem tem `members.view` ou `access.manage`; quem só administra a organização não conta como quem usa. `/o/<org>/apps/<app_label>/admin/people/` põe até 50 pessoas no grupo de um perfil **daquela app**, pelo mesmo `assignments.add_group_members` da página do grupo: exige `apps.manage` e `access.manage`, responde 404 para biblioteca, app que não está efetiva ou app sem perfis, e recusa o grupo de outra app ou da organização.

### Designação de administrador pela plataforma

Ao criar uma organização em `/platform/organizations/new/`, o administrador inicial é indicado pelo email de uma identidade humana ativa; o formulário não lista as identidades da instalação. Emails desconhecidos, de identidades inativas ou de contas de serviço são recusados no próprio campo.

Se o administrador de uma organização sair ou ficar indisponível, o administrador da plataforma pode designar outro em `/platform/organizations/<id>/` (card "Administradores") pelo serviço `skeleton.access.administration.designate_organization_admin(*, actor, organization, user, replace=None, expected_version=None)`:

- executa em `system_context(reason="organization:designate-admin", organization_id=...)`, restrito àquela organização, e adquire `organization_lock()` antes de qualquer vínculo (preservando a ordem das travas);
- cria ou reativa o vínculo com o papel `organization_admin` via `provision_membership`. Quando `replace` é informado, remove apenas o papel `organization_admin` **direto** da pessoa substituída, mantendo o vínculo dela e sem tocar em papéis atribuídos via grupo;
- valida `ensure_last_admin()` ao final: qualquer alteração que deixaria a organização sem administrador ativo responde 409 sem escrita parcial;
- compara `expected_version` (a versão do conjunto de administradores exibido no formulário) após o lock, retornando `409 ConcurrentUpdate` em caso de divergência;
- recusa designar o próprio administrador da plataforma (403) e substituir alguém por si mesmo (400). Para entrar em uma organização, o administrador da plataforma precisa de convite ou do comando `bootstrap_identity` no CLI.

A auditoria é gravada pelos triggers na mesma transação: os eventos de `Membership` e `MemberRole` registram `source` igual a `system:organization:designate-admin` e o administrador da plataforma como ator. O formulário exige autenticação recente (redirecionando para reautenticação quando ausente), CSRF e `POST`.

**Decisão: leitura restrita da plataforma.** *Contexto:* para designar um administrador, a plataforma precisa saber quem administra a organização, mas ser administrador da plataforma não concede acesso ao tenant. *Decisão:* a única leitura tenant disponível à plataforma é `organization_overview(*, actor, organization)`, executada em `system_context(reason="platform:organization-inspect")`, que retorna um DTO imutável contendo a contagem de vínculos ativos, os emails dos administradores ativos (sinalizando os que o são apenas via grupo) e a versão desse conjunto. Um wrapper de execução bloqueia qualquer comando que não seja `SELECT` sem `FOR UPDATE` nem `FOR SHARE` enquanto o contexto está ativo. *Consequências:* a plataforma não acessa listas de membros comuns, papéis, grupos, convites nem dados de negócio, e continua recebendo 404 em `/o/<org>/` sem vínculo próprio. Qualquer nova necessidade exige decisão dedicada, nunca o reaproveitamento dessa razão.

Os serviços de ciclo de vida da plataforma (`update_platform_user`, `update_organization`, `deactivate_user` e `restore_user`) exigem `actor` obrigatório e recusam quem não é administrador da plataforma (`PermissionDenied`) ou não coincide com o ator do contexto (`InvalidContext`), mesmo quando chamados fora de `/platform/`; `actor=None` só é aceito em `system_context`. Criar, editar ou remover identidades e criar ou editar organizações exigem autenticação recente no `POST`.

A confirmação de remoção em `/platform/users/<id>/delete/` exibe apenas os dados da identidade, envia a revisão mostrada (retornando 409 se estiver obsoleta) e chama `deactivate_user(user, actor=..., delete=True, expected_revision=...)` — realizando exclusão lógica sem acionar o collector de exclusão física do Django. Perfis, `Membership`s e identificadores externos (`subjects`) são preservados como histórico, enquanto o ciclo de vida invalida logins e sessões. Nunca habilite exclusão física da identidade ou de seus dependentes.

## Papéis limitados de plataforma

O administrador pleno da plataforma continua definido exclusivamente pelas flags (`is_platform_admin`). De forma complementar, `sk_accounts.PlatformRoleAssignment` atribui a uma identidade um papel limitado com capacidades declaradas em código (`skeleton/accounts/platform.py`):

| Papel | Capacidades | Telas |
|---|---|---|
| `auditor` | `audit.read`, `inventory.read` | `/platform/audit/` e catálogo de tabelas, somente leitura |
| `operator` | `updates.operate` | `/platform/updates/` (planos, envio, aprovação e operações) |
| `billing` | `billing.operate` | `/platform/billing/`: vouchers e contas de provedor (os preços dos pacotes ficam em `/platform/packages/`, do administrador) ([cobrança](billing.md#operação-da-plataforma)); a conta de uma organização continua restrita ao administrador |

O decorador `platform_page(capability=..., writes=...)` libera a tela ao portador da capacidade: somente para leitura, exceto quando a capacidade permite escrita (`updates.operate`, `billing.operate`). Todo o restante de `/platform/` permanece exclusivo do administrador pleno. `require_release_operator` aceita tanto o administrador quanto o operador nos serviços de deployment. Conceder ou revogar papéis limitados na página da identidade exige administrador pleno, CSRF e autenticação recente, e incrementa `auth_version` da pessoa; as capacidades são recalculadas a cada requisição.

**Delegação de `updates.operate` por prazo (decidida, ainda não disponível).** O [ADR 0004](adr/0004-atualizacao-agendada-da-instancia.md) define uma credencial de automação para atualizar a instância num horário agendado. Quem tem `updates.operate` a emite com autenticação recente e fixa o prazo, o nível máximo de versão e o período. Ela só atualiza, dentro desses limites, em nome de quem a emitiu, e é revogada quando essa pessoa perde o papel. A entrega está no epic #1552; até lá, toda operação exige a confirmação do plano por uma pessoa.

A leitura da auditoria global pelo auditor respeita a RLS: a política `skeleton_audit_select` libera eventos sem organização quando `skeleton.platform_admin='on'` **ou** `skeleton.platform_auditor='on'`. Esta última GUC é ativada exclusivamente por `platform_audit_scope(user)`, aberta pela página de auditoria após validar `audit.read` em uma requisição de sessão sem tenant; fora desse escopo, o auditor não enxerga eventos globais. A inserção continua restrita ao escritor de auditoria, e `UPDATE` e `DELETE` permanecem bloqueados. A migration `sk_audit.0004_platform_auditor` reinstala a política, e `check_deployed_schema` recusa a versão anterior.

## Contrato de contextos

O contexto informa à execução **quem está agindo, em qual organização e em qual transação**; ele nunca representa uma permissão extra. Utilize sempre as entradas abaixo em vez de manipular variáveis de sessão SQL manualmente:

| Entrada | Uso e contrato |
|---|---|
| `request_context(*, actor, request_id, source, using='default')` | Abre a transação externa da requisição |
| `tenant_context(*, organization_id, actor, source, using='default')` | Valida vínculo e organização ativos |
| `system_context(*, reason, organization_id=None, using='default')` | Exige motivo; restrito a infraestrutura e CLI, nunca derivado de body ou header HTTP, salvo as razões fechadas abaixo |
| `external_context(*, organization_id, actor, source='http:portal', using='default')` | Usado no portal de pessoas externas ([acesso externo](#acesso-externo-portal)): valida `ExternalAccess` em vez de vínculo e marca `external=True` |

Cada entrada grava as oito GUCs `skeleton.*` em uma única instrução (`set_config(..., true)`, local à transação) — incluindo `skeleton.external`, ligada apenas no portal, e `skeleton.system`, ligada apenas em contexto de sistema e verificada pelo guard das [tabelas globais de apps](table-catalog.md#tabelas-globais-de-apps). Se um contexto aninhado terminar com exceção, o rollback do savepoint restaura automaticamente as GUCs anteriores e propaga a exceção original (sem mascarar erros de banco nem fechar a conexão); na saída normal, as GUCs do contexto anterior são regravadas. Duas exceções economizam instruções sem mudar o que vale ([#1168](https://github.com/alaorneto/skeleton/issues/1168)): um contexto aninhado com exatamente os mesmos valores do anterior não grava nem regrava nada, e o `tenant_context` aberto pelo middleware não regrava as GUCs da requisição ao sair, porque a requisição termina (e faz o commit) logo em seguida, sem nenhuma consulta no meio. Um `system_context` de topo salva e restaura o tenant selecionado, permitindo que dois blocos de sistema consecutivos no mesmo processo operem em organizações distintas.

Em requisições HTTP, `system_context` aceita exclusivamente as razões listadas em `HTTP_SYSTEM_REASONS` (`skeleton/tenancy/context.py`), sempre definidas pelo código do servidor após validação própria e nunca recebidas do cliente:

- **`VALIDATED_IDENTITY_REASONS`**: `invitation:validated`, `sso:validated` e `external:validated`, usados após validação de convite, SSO e convite do portal; `inbound_webhook:received` ([#1203](https://github.com/alaorneto/skeleton/issues/1203)), aberto pela rota `/hooks/<org>/<app>/<código>/` para a organização do caminho, só para um webhook declarado por uma app, antes do verificador da app; `public_link:validated` ([#1204](https://github.com/alaorneto/skeleton/issues/1204)), aberto pela rota `/l/<org>/<token>/` para a organização do caminho, com o resumo do token como prova ([links públicos de apps](#links-públicos-de-apps)); e `external:signup` ([#1423](portal.md#inscrição-pelo-portal-1423)), aberto pela inscrição no portal para a organização do caminho: para ler se a inscrição está aberta e, para a conta com email verificado e dentro dos limites, para admitir quem o reconhecedor da app reconheceu.
- **`PLATFORM_ADMIN_REASONS`** (exigem ator administrador da plataforma): `organization:create`, `organization:bootstrap`, `builtin-roles`, `organization:designate-admin`, `platform:organization-inspect`, `platform:billing` (ações da plataforma na cobrança de uma organização), `platform:apps` (atribuição ou retirada de apps pela plataforma) `platform:setting-lock` (travas e valores de configuração ou campos de app geridos pela plataforma, além dos jobs da política de organizações novas) e `platform:support` (a plataforma lendo e respondendo um chamado de suporte de uma organização, só pelo canal de suporte; veja [a decisão](#decisão-suporte-da-plataforma)).
- **`SIGNUP_REASONS`**: `organization:signup`, aberta apenas por `skeleton.tenancy.signup` para um usuário autenticado criar a própria organização após validação, nunca em requisição anônima.
- **`PLATFORM_CLIENT_REASONS`**: `platform:api`, admitida apenas em requisições com token de plataforma que possua `platform.billing:read` ou `platform.billing_contacts:read`, para leitura da cobrança de uma organização ([API de gestão](platform-api.md#rotas)).
- **`JOIN_REASONS`** (abertas apenas pelos serviços de admissão, para uma organização): `join:request` (exige ator autenticado e age em nome do solicitante), `join:link` (valida links também antes do login, usando o resumo do token como prova) e `join:domain` (roda na confirmação de email, mesmo antes do login, usando o email confirmado como prova).
- **Exclusivas de CLI**: `domain:recheck` (reverificação de domínios), `directory:sync` (sincronização de diretório) e `idp:import` (importação de provedores).

Qualquer outra razão — ou uma razão de plataforma solicitada por quem não é administrador da plataforma — levanta `InvalidContext`. Adicionar uma nova razão requer alterar a constante e atualizar o teste que fixa a lista (`test_system_reasons_open_to_http_are_a_closed_list`).

Uma requisição global pode entrar em uma organização validada e retornar ao contexto global, mas nunca alternar de Alfa para Beta na mesma transação. Blocos aninhados reutilizam identidade e organização via savepoints; o ator só muda no hook de login ou logout após a conclusão dos estágios do allauth. Operações sobre múltiplas organizações devem abrir transações independentes por organização. O contexto é sempre restaurado no `finally`, utiliza somente `SET LOCAL` e não sobrevive a `COMMIT` nem `ROLLBACK`.

```python
for org_id in materialized_organization_ids:
    with system_context(reason="job:reconcile-permissions", organization_id=org_id):
        # Uma organização por transação, APIs internas apropriadas.
        reconcile_one(org_id)
```

Esse exemplo ilustra apenas o gerenciamento de contexto — ele não concede permissão HTTP nem `BYPASSRLS`. Nunca envolva o laço inteiro em um `atomic` externo. Callbacks de `on_commit` devem receber dados já materializados, e consultas posteriores exigem um novo contexto. Como querysets do Django são avaliados sob demanda, materializa-se o resultado ainda dentro do bloco em vez de retornar o queryset para avaliação posterior.

### Acesso externo (portal)

Uma pessoa externa — como um cliente que consulta seus próprios documentos — acessa a organização **sem ser membro**. A identidade continua sendo um `User` comum; o caráter externo pertence ao vínculo `ExternalAccess` (organização, pessoa, app que a admitiu e status ativo), separado de `Membership`. Listas e seletores de membros, papéis, a métrica de assentos (`members`) e a regra de último administrador ignoram acessos externos. A organização habilita o portal via `ExternalAccessPolicy` (desligado quando não há registro). O que a pessoa externa visualiza é definido pela app que a admitiu por meio de serviços marcados para uso externo; o núcleo apenas controla a existência do acesso.

`external_context` exige um `ExternalAccess` vivo e ativo, pessoa e organização ativas, e portal ligado. Qualquer falha levanta `PermissionDenied("Organization is unavailable.")` — a mesma mensagem de vínculo ausente. Esse contexto não se aninha com `tenant_context` (em nenhuma ordem, levantando `InvalidContext`), não promove para `system_context` e nunca é aberto por token Bearer. Por isso, mesmo quem é membro **e** externo na mesma organização não possui nenhum poder de membro dentro do portal.

**Negações explícitas** em contexto externo, aplicadas antes de qualquer consulta de vínculo:

| Onde | Regra |
|---|---|
| `skeleton/access/policies.py` | `active_membership`, `authorized_queryset`, `require_record_action` e `authorized_audit_queryset` levantam `PermissionDenied`; `has_table_permission` e `is_organization_admin` retornam falso; `table_permissions`, `effective_roles` e `group_ids` retornam vazio |
| `skeleton/access/capabilities.py` | `capabilities_for` retorna vazio |
| `skeleton/records` | Toda entrada do gateway (especificação exposta, tabelas legíveis, queryset, criação, edição, acesso, exclusão, restauração, seletor de referência, além de exportação e importação) recusa |
| `service_method` | Sem `allow_external=True`, o método responde `Forbidden(code="external_not_allowed")`. No núcleo, possuem essa marca `ExternalAccessService.me`, `FileService.external_download_url`, `DocumentService.external_documents` e `DocumentService.external_download_url` ([#1445](portal.md#documentos-gerados-1445)); além disso, quando chamados a partir de um método `allow_external` da app dona, também são aceitos `SequenceService.next_number`, `EventService.publish` e os eventos gerenciados do calendário. Qualquer outra chamada no portal continua retornando `external_not_allowed` ([portal](portal.md#superfícies-do-núcleo-para-os-recursos-da-própria-app-741)) |

A capacidade `external.manage` (do administrador) gere pessoas externas, e a métrica de plano `external_people` contabiliza os acessos ativos. Um `system_context` nunca pode ser aberto dentro de `external_context` (`InvalidContext`), mesmo com razões admitidas. Escritas realizadas no portal registram a pessoa como ator e `source="http:portal"` na auditoria. Detalhes sobre convite, aceite e `ExternalAccessService` estão em [portal](portal.md); o aceite executa em `system_context(reason="external:validated")`, parte de `VALIDATED_IDENTITY_REASONS`. O convite por telefone ([#1422](portal.md#convite-por-telefone-1422)) troca a prova do email verificado pela de posse do número: um código de uso único de 6 dígitos, válido por 10 minutos, preso à conta que o pediu e guardado só como HMAC, com limite de tentativas por código e de taxa por número, conta e IP; o pedido do código e o aceite rodam no mesmo `system_context(reason="external:validated")`, e toda recusa é a mesma página neutra. A [inscrição pelo portal](portal.md#inscrição-pelo-portal-1423) ([#1423](https://github.com/alaorneto/skeleton/issues/1423)) é a única entrada sem convite: desligada por padrão por organização e por app (404 enquanto desligada), exige o email verificado e o reconhecimento da app, responde igual a não reconhecido, já admitido e registro já ligado, e limita as tentativas por pessoa, IP e organização; um acesso revogado não volta por ela. Em testes, `skeleton.testing.external` disponibiliza `external_scenario` (organizações A e B com portal ligado, uma pessoa externa e uma administradora que também é externa), `acting_external`, `phone_channel_double` e `external_signup`.

### Direitos da assinatura

Na plataforma, o papel limitado **Operador de cobrança** (`billing`, capacidade `billing.operate`) administra o catálogo de cobrança, mas não a conta de uma organização. Dentro da organização, as capacidades `billing.view` e `billing.manage` (restritas ao administrador) controlam a [área de cobrança](billing.md#superfícies).

Com a [cobrança](billing.md#ganchos-de-direito) habilitada, a situação financeira da organização atua como um limite adicional, verificado após o vínculo e antes da autorização de registros: uma app paga sem direito vigente fica indisponível como uma app retirada pela plataforma; uma organização `restricted` fica em modo somente leitura para pessoas; e uma organização `suspended` libera apenas as rotas de cobrança para quem pode regularizá-la. Quem não é membro continua recebendo 404, sem descobrir o estado da conta. Essa situação é obtida apenas da política registrada no servidor, nunca de body ou header, e só restringe acesso — nunca concede.

### Host de organização

Em um endereço próprio `<slug>.<domínio base>` ([#482](https://github.com/alaorneto/skeleton/issues/482)), o host **apenas restringe, nunca concede**: vínculo, RLS e autorização funcionam exatamente como no domínio principal, e não membros continuam sem acesso. O escopo de site deriva exclusivamente de `request.get_host()`, já validado por `ALLOWED_HOSTS`, nunca de header, body ou query; `X-Forwarded-Host` só é considerado segundo a configuração existente de proxy confiável (`DJANGO_TRUST_PROXY`). No host de uma organização, qualquer caminho de outra organização (`/o/<outra>/…` ou `/api/v1/o/<outra>/…`) responde 404, mesmo para quem pertence a ambas, e o host nunca abre `system_context`.

Rotas globais permitidas em um host de organização (lista explícita em `skeleton/tenancy/site_middleware.py`; qualquer outra rota retorna o mesmo 404 neutro):

| Rota | Decisão | Por quê |
|---|---|---|
| `/accounts/…` (login, logout, cadastro, senha, MFA, SSO) | permitida | identidade |
| `/profile/…`, `/me/…` | permitida | páginas da própria pessoa |
| `/api/v1/…` (exceto `/api/v1/o/<outra>/…`) | permitida | mesma API, restrita à organização do host |
| `/site/…`, `/favicon.ico`, `/sw.js`, `/health/…`, `STATIC_URL` | permitida | marca pública, push e sondas |
| `/brand/…` (tema e imagens da instância) | permitida | a organização carrega o tema da instância sob a própria marca |
| `/invite/<uuid do site>/…`, `/join/<uuid do site>/…` | permitida | convite e ingresso na própria organização |
| `/`, `/notifications/`, `/flows/tasks/` | viram a rota da organização | a rota da organização prevalece |
| `/platform/…`, `/admin/…`, `/join/` (diretório), `/join/domain/…`, `/join/requests/…`, `/billing/webhooks/…`, `/invite/<outra>/…` | recusada | plataforma ou múltiplas organizações |

**O que é público antes do login.** Sem autenticação, o host da organização expõe somente a marca publicada (nome, cor, logo, ícone e idioma, lidos do índice `OrganizationSite`) e, quando publicada pelo administrador, a página pública (espelho `OrganizationSitePage`), ambos lidos sem contexto de tenant e sem `system_context`. Qualquer outro caminho organizacional redireciona para o login, e `/o/<uuid>/` no domínio principal nunca é público. O host identifica apenas qual organização corresponde ao endereço, sem expor membros nem registros.

No host de uma organização, as listagens de vínculos são **estreitadas** para aquela organização: isso se aplica a `memberships_for_user` (seletor, contadores, caixa de entrada, tarefas globais, `OrganizationService.my_organizations` e `GET /api/v1/organizations/`) e a `for_each_organization` (feed do calendário e OpenAPI agregado). O estreitamento afeta apenas a **apresentação**, nunca a autorização — nenhuma decisão de acesso depende do escopo de site.

Operações de ciclo de vida, segurança e privacidade da conta passam `all_organizations=True` e consideram todas as organizações em qualquer host (exportação de dados pessoais, sugestões e diretório de admissão). As consultas diretas de `Membership` para último administrador, revogação, `auth_version` e eliminação não utilizam essas funções e não são afetadas. Uma pessoa autenticada sem vínculo com a organização do host recebe a página "Você não tem acesso" (status 404), idêntica para qualquer caminho e exibindo apenas o nome público da organização; na API, retorna o JSON 404 padrão.

Após o login, um parâmetro `next` absoluto só é aceito quando aponta para o endereço de uma organização com site ativo, no mesmo esquema e porta da URL pública, e desde que a requisição ocorra em um host que compartilhe a sessão ([login no endereço da organização](authentication-sso.md#login-no-endereço-da-organização)); qualquer outro host sob o domínio base cai no destino padrão.

**Domínios próprios.** Somente o administrador da organização cadastra, verifica e remove um domínio próprio, sob o lock da organização. A posse (`SiteDomainClaim`) é global e única por domínio, pois autoriza um host externo a representar a organização: ela é gravada apenas na transação de verificação, após a consulta DNS (feita fora de lock), e um domínio já comprovado por outra organização falha com a mesma resposta neutra, sem revelar o titular. A plataforma lista e revoga posses em `/platform/domains/`.

O cadastro recusa domínios iguais ou inferiores ao domínio base, o host da instalação, IPs, `localhost` e curingas. Apenas domínios com posse viva de organizações ativas entram nos hosts permitidos (`SiteAllowedHosts`), e a lista dinâmica nunca aceita curinga nem padrão com ponto inicial; um host da plataforma listado explicitamente mantém seu papel de plataforma mesmo se cadastrado.

Um projeto derivado pode liberar rotas globais próprias no host de organização adicionando seus prefixos em `SKELETON_ORGANIZATION_SITE_EXTRA_PREFIXES` (lista vazia por padrão, como `["/relatorios/"]`). Use isso apenas para rotas da própria pessoa, nunca para rotas que leiam várias organizações.

### Links públicos de apps

Uma app abre um registro seu a quem não tem conta, para um único propósito (confirmar uma consulta, assinar um termo), por um link de uso único ([#1204](https://github.com/alaorneto/skeleton/issues/1204)). O escopo é declarado em `runtime.public_links` e o handler é registrado em `ready()` com `register_public_link("<app>.<escopo>", handler)`; `skeleton.E068` confere o par.

- **Emissão.** `PublicLinkService().issue(*, actor, scope, table_key, record_id, expires_at, max_uses=1) -> IssuedLink`, numa tabela da própria app, com validade futura de até 90 dias e de 1 a 100 usos. Com `actor`, a pessoa precisa ler o registro; em `system_context` (`actor=None`), o registro precisa existir na organização. No portal (desde 0.38.0, [#1457](https://github.com/alaorneto/skeleton/issues/1457)), só um método `allow_external` da própria app dona do escopo emite, com a pessoa externa como `actor`: a app a autorizou pela própria ligação, e o registro só precisa existir na organização; uma view de portal que chame `issue` direto recebe `external_not_allowed`, e o método de outra app, `Forbidden`. O token tem 256 bits aleatórios (`secrets.token_urlsafe(32)`), nenhum dado pessoal, e só o SHA-256 dele fica no banco (`PublicLink.token_digest`, sensível na auditoria); o texto volta uma única vez em `IssuedLink.url`, no endereço próprio da organização quando ele está ativo. `PublicLinkService().revoke` revoga.
- **Rota.** `/l/<org>/<token>/` responde sem login, também no host da organização. A organização vem do caminho, como no convite do portal, porque o link precisa abrir no domínio principal quando o endereço próprio está desligado. A validação roda em `system_context(reason="public_link:validated", organization_id=<do caminho>)`: o token de outra organização não existe sob o RLS dela.
- **Recusa neutra.** Link desconhecido, alterado, vencido, esgotado, revogado, de outra organização ou de app desativada recebem a mesma página com status 404; excesso de tentativas, a mesma página com 429. A resposta leva `Referrer-Policy: same-origin` (o token não sai num `Referer` para outro site; `no-referrer` faria o navegador enviar `Origin: null` no formulário da própria página, recusado pelo CSRF) e `Cache-Control: no-store`.
- **Limite de taxa.** GET e POST contam juntos, por link e por endereço de origem (30 por minuto).
- **Uso atômico.** Um GET mostra a página sem gastar uso (um leitor de email que abre o link não o consome). Um POST trava a linha (`select_for_update`), confere de novo, chama o handler e conta o uso na mesma transação quando a resposta não é erro: de dois POSTs simultâneos de um link de uso único, um vence e o outro recebe a página neutra; um formulário recusado pelo handler (4xx) não gasta o uso; uma exceção do handler desfaz a ação e o uso juntos. O CSRF continua valendo.
- **Handler restrito.** Recebe um `PublicLinkVisit` (organização, escopo, tabela, registro, método, campos do POST, usos restantes e validade); nunca a requisição, a sessão nem um membro. Roda em `system_context` da organização e devolve um `HttpResponse` ou um `PublicLinkPage(template, context, status)`, que o núcleo desenha com a requisição do visitante (por causa do token CSRF).
- **Auditoria.** A emissão, cada uso e a revogação são mudanças auditadas da linha `PublicLink`, com `source=system:public_link:validated` no uso.
- **Link permanente** (desde 0.33.0, [#1404](https://github.com/alaorneto/skeleton/issues/1404)). Um escopo com `"permanent": true` emite links com `expires_at=None`: não vencem e valem até a app revogá-los, por exemplo o QR code impresso num documento assinado. Ele só responde a GET e HEAD; um POST recebe a página neutra sem chamar o handler, e nada se gasta. Token, limite de taxa e recusa neutra são os de qualquer link.
- **Totem** (desde 0.37.0, [#1453](https://github.com/alaorneto/skeleton/issues/1453)). Um escopo permanente com `"accepts_post": true` também aceita POST, para um dispositivo que fica ligado sem sessão, como o totem da recepção. O POST chama o handler com o formulário e não gasta uso. Para barrar a tentativa em série (CPF e data de nascimento num totem, por exemplo), cada resposta 4xx conta uma falha do link. Com `"failure_limit"` falhas (de 1 a 100; 10 se omitido) na hora, o link responde 429 com a página neutra sem chamar o handler, até a janela passar. A janela é fixa, como a do limite de taxa: perto da virada, a hora pode aceitar até o dobro. `PublicLinkVisit.failures_left` diz ao handler quantas tentativas restam contando a atual, para a página pedir que a pessoa procure a recepção antes da última. O limite é por link, além do limite por endereço; outro totem da mesma app tem o seu.
- **Endereço do link.** `PublicLinkVisit.url` é o endereço do próprio link, como `issue` o devolveu (fora do `repr`), para uma página que aponta para si mesma, como o JSON do Validar do ITI aponta para o PDF. Nada dele é gravado.
- **Consulta.** Um escopo com `"query": [...]` (de 1 a 5 nomes) recebe, num GET, esses parâmetros em `PublicLinkVisit.query`: o primeiro valor de cada um, cortado em 256 caracteres. Os outros parâmetros são descartados. A consulta não é gravada nem vai para log, evento ou auditoria do núcleo; ela pode trazer o código que a pessoa digitou.
- **Documento anexo.** `PublicLinkService().attach_document(*, actor, link_id, document_id)` anexa a um link da app, uma única vez, um documento do núcleo `available` que `actor` lê. O handler responde `PublicLinkDocument()` e o núcleo entrega esse PDF, conferido com o selo (como em `DocumentService.content`), `inline`, com o nome neutro `documento.pdf` (o título pode ter dado pessoal), `no-store` e `nosniff`. Sem documento anexo, ou com o arquivo diferente do selo, a resposta é a página neutra. O link não entrega outro documento nem outro registro, e a app não ganha leitura em `system_context` além dele; revogado o link, o documento deixa de sair.

### Leitura agregada entre organizações

Enquanto uma requisição comum opera em um único tenant, visões como o feed pessoal do calendário precisam consolidar itens de todas as organizações da pessoa. Para isso, o núcleo oferece `skeleton.tenancy.aggregate.for_each_organization(user, fn, *, source, app_label=None, limit=50)`:

- A view deve ser decorada com `@aggregate_route`, fazendo o `TenantContextMiddleware` não abrir contexto nem transação; `for_each_organization` recusa executar se já houver um contexto aberto (`InvalidContext`).
- Os vínculos ativos da pessoa são listados em uma transação curta, ordenados por nome, até o teto de `limit` (no máximo 50 organizações).
- Para cada organização, `fn(organization_id)` executa dentro de um par próprio `request_context` + `tenant_context`, aplicando `TablePermission`, visibilidade, ativação de apps e RLS exatamente como em uma requisição comum. No PostgreSQL, a transação é `READ ONLY`, impedindo qualquer escrita dentro de `fn`.
- Uma organização é ignorada quando o vínculo foi desativado, quando `app_label` não está ativa nela ou quando `fn` é recusado com `PermissionDenied` (por exemplo, falta de `TablePermission`) ou com `Forbidden` ou `Unavailable` de uma API de serviços.
- `fn` deve retornar valores materializados: devolver um queryset, iterador ou gerador levanta `LazyAggregateResult`, pois nenhuma consulta ao banco pode ocorrer após o fechamento da transação da organização.
- Quando `organization_id=...` é informado, apenas essa organização é processada — desde que o vínculo esteja ativo; sem vínculo, o resultado é vazio (mecanismo usado pelo link de assinatura de calendários).

Não existe escrita agregada entre organizações: toda operação de escrita ocorre sempre dentro de uma organização específica escolhida pela pessoa.

### Decisão: suporte da plataforma

**Contexto.** Administradores de organizações abrem chamados para a plataforma, e os administradores da plataforma precisam ler e responder esses chamados ([#1283](https://github.com/alaorneto/skeleton/issues/1283)). O chamado é dado da organização: fica nas tabelas da app de chamados, isolado por RLS. Até aqui, nenhum caminho deixava a plataforma ler um registro de negócio de uma organização: a leitura administrativa da plataforma vê só metadados ([designação de administrador](#designação-de-administrador-pela-plataforma)), uma app não abre `system_context` e uma requisição só seleciona uma organização.

**Decisão.** Duas peças do núcleo, `skeleton/support` e `skeleton.service_api.platform_support`, usadas só pela app registrada como **canal de suporte** (`register_support_channel`; uma por instalação, check `skeleton.E073`):

- **Índice de chamados** (`SupportTicketIndex`, tabela operacional global): a cada escrita de um chamado dirigido à plataforma, a app canal chama `PlatformSupportService.publish` na transação da organização. O índice guarda só o que a fila da plataforma lista: código, título, status, prioridade, categoria, quem deve agir (`platform`, `organization` ou `nobody`), desde quando (`awaiting_since`) e datas. Não guarda o texto, as mensagens nem as pessoas. A organização vem do contexto, e um chamado de outra organização é recusado. Quando o chamado passa para a vez da plataforma (aberto ou respondido pela organização), os administradores da plataforma recebem o aviso `platform.support_ticket` depois do commit, só com o código e os identificadores. A fila (`queue`, `queue_totals`, `queue_entry`) é lida apenas pelo administrador da plataforma, fora de organização.
- **Motivo `platform:support`** em `PLATFORM_ADMIN_REASONS`, aberto só por `in_organization(actor=..., organization_id=...)`: exige a app canal como chamadora, o administrador da plataforma como ator da requisição, uma página da plataforma (contexto global) e a app canal efetiva na organização (senão, `NotFound`, como uma organização sem chamados). Vale para uma organização por transação, como `platform:billing`.

**Consequências.**

- Dentro de `in_organization` a app canal lê e grava as próprias tabelas daquela organização, e cada linha escrita é auditada pelos triggers com o administrador da plataforma como ator. Ela deve tocar só os chamados dirigidos à plataforma; o índice diz quais são. Isso é regra da app canal, conferida em revisão e nos testes dela, não pelo banco.
- A organização que desliga a app de chamados some da fila na prática: `in_organization` passa a responder `NotFound`, e as linhas do índice ficam como histórico.
- O papel limitado de plataforma não atende chamados: só o administrador da plataforma abre `platform:support`.
- Do lado da organização, quem abre um chamado para a plataforma é decisão da app canal. Na app de chamados, abre a administração da organização e, desde 0.28.0 ([#1329](https://github.com/alaorneto/skeleton/issues/1329)), o grupo do perfil de acesso **Solicitantes à plataforma** (`skeleton_support.platform_requesters`): cada membro dele lê só os chamados que abriu, e a pertença ao grupo é lida a cada chamada, então sair dele revoga na hora. O perfil só concede `read` na tabela de chamados, nunca capacidade.

### Ordem dos bloqueios administrativos

Um bloqueio de linha (`SELECT ... FOR UPDATE`) impede que outras transações modifiquem aquela linha até o término da transação atual. Em alterações administrativas dentro de uma organização, adquira sempre o bloqueio de `Organization` primeiro via `skeleton.access.services.organization_lock(user, capability=...)` (sem `capability`, exige o administrador) e só depois carregue ou bloqueie o vínculo, papel, grupo ou link a ser modificado. Requisições HTTP sempre informam o ator autenticado; omitir o ator é reservado ao provisionamento interno.

Nos serviços de ciclo de vida de identidade que travam tanto `User` quanto `Organization` (`deactivate_user` e `deactivate_service_account` em `skeleton/accounts/services.py`), a ordem canônica é sempre **`User` antes de `Organization` antes de `Membership`** (alinhada à função SQL `skeleton.assert_user_deactivation`), evitando inversão de locks e deadlocks sob desativação concorrente.

O bloqueio da organização utiliza `SELECT ... FOR NO KEY UPDATE`: dois bloqueios sobre a mesma organização continuam se excluindo mutuamente, mas não conflitam com o `FOR KEY SHARE` adquirido por chaves estrangeiras ao inserir ou confirmar registros da organização. Assim, commits de outras transações não ficam esperando operações administrativas, e transações que já inseriram registros não entram em deadlock ao solicitar o bloqueio. A API dedicada e os `POST`s administrativos HTML seguem rigorosamente essa ordem, os serviços reutilizam o mesmo bloqueio e a revisão é verificada **depois** da aquisição dos locks. Inverter a ordem — uma transação travando o vínculo à espera da organização e outra travando a organização à espera do vínculo — provoca deadlock. Abortar transações no banco não é estratégia de concorrência, e não há retry automático para mascarar esse erro.

## RLS PostgreSQL

**Row-Level Security (RLS)**, ou segurança por linha, é uma proteção nativa do PostgreSQL que restringe quais linhas a conexão pode ler ou gravar. No núcleo, a RLS garante o isolamento por organização, enquanto os serviços Django continuam responsáveis por papéis, visibilidade, ações e exclusão lógica.

O contexto grava parâmetros locais na sessão do PostgreSQL chamados **GUCs**: `skeleton.user_id`, `skeleton.tenant_id`, `skeleton.request_id`, `skeleton.source` e `skeleton.platform_admin`. O ator provém da sessão autenticada e o UUID da requisição é gerado pelo servidor; a organização vem da URL validada, nunca de headers ou do corpo da requisição. Valores vazios não retornam nenhuma linha, e UUIDs inválidos geram erro em vez de assumir algum padrão permissivo.

Tabelas organizacionais aplicam `ENABLE` e `FORCE ROW LEVEL SECURITY`, com política para a conexão runtime definida como `USING T / WITH CHECK T`, em que `T` exige que a organização da linha seja igual ao tenant na GUC. `USING` filtra linhas existentes; `WITH CHECK` valida a organização das linhas gravadas. A RLS **não** filtra `deleted_at`, papéis nem visibilidade: uma nota privada de Alfa não se torna legível para Bob apenas por ambos estarem em Alfa.

**Autodescoberta deliberada.** Uma tabela organizacional pode declarar na especificação congelada de `InstallRecordInfrastructure` a chave `self_discovery_column` (a coluna do usuário dono da linha), refletida no modelo pelo atributo `self_discovery_field`. Nesses casos, `SELECT` permite `(T OR U)`, em que `U` compara a coluna ao usuário da GUC, enquanto `INSERT`, `UPDATE` e `DELETE` continuam exigindo `T`. As políticas chamam-se `skeleton_self_select`, `skeleton_self_insert`, `skeleton_self_update` e `skeleton_self_delete`; `check_skeleton_schema` reprova políticas ausentes, extras ou alargadas, bem como divergências entre o modelo e a especificação.

A leitura entre organizações só ocorre pelo helper explícito `own_rows(model, user)` de `skeleton.tenancy.context`, que filtra o usuário também em Python (como defesa em profundidade sobre a RLS) e exige que ele seja o ator do contexto; o manager padrão continua restrito ao tenant. `Membership` utiliza esse recurso desde `sk_tenancy.0003_membership_self_discovery` (com `memberships_for_user(user)` projetando IDs, status e nomes das organizações), permitindo que Alice descubra seus vínculos em Alfa e Beta antes de selecionar um tenant, sem escrita cruzada nem política recursiva. Da mesma forma, `FlowTask` declara a chave sobre `assignee_id` (`sk_flows.0003_task_self_discovery`, [#409](https://github.com/alaorneto/skeleton/issues/409)), para que a caixa global de tarefas liste apenas as tarefas atribuídas à própria pessoa sem cruzar com a instância (que a RLS de outro tenant mantém oculta).

Na tabela `AuditEvent`, o `SELECT` da conexão runtime restringe-se ao tenant, liberando eventos globais apenas quando `platform_admin=on`. O `INSERT` pertence exclusivamente à role SQL do trigger, e `UPDATE` e `DELETE` são proibidos. Tabelas globais como `User`, `UserProfile`, `Organization` e o catálogo não usam RLS tenant e nunca são expostas como listagens genéricas a membros. Note que uma role SQL é uma credencial do banco de dados, sem relação com o modelo empresarial `Role`.

**Limite da proteção:** `set_config` está acessível a quem detém a credencial runtime. Portanto, a RLS protege contra filtros organizacionais esquecidos e fluxos não autorizados na aplicação, mas não contra uma credencial runtime comprometida ou injeção SQL arbitrária capaz de alterar GUCs. Da mesma forma, DBA, superuser SQL e roles com `BYPASSRLS` ignoram `FORCE`, e a flag `is_superuser` do Django não transforma a conexão em owner do banco. Proteja os DSNs (endereços e credenciais de conexão), utilize SQL parametrizado e blinde todas as superfícies HTTP.

## Auditoria autorizada

Administradores organizacionais visualizam a auditoria da própria organização. Os demais membros precisam de `table.audit` e leitura autorizada do registro atual — ou autorização de `restore`, caso o registro esteja marcado como excluído. O filtro é sempre aplicado **antes** de paginar ou contar. Se o registro foi removido offline e não existe mais, apenas administradores organizacionais ou da plataforma podem consultar seus eventos: nunca reconstrua a ACL a partir do conteúdo histórico. O inventário técnico e os eventos globais são exclusivos da plataforma (acessíveis ao administrador e, em somente leitura, ao auditor de plataforma).

A origem de cada evento vem da GUC `skeleton.source` da transação e indica qual credencial executou a escrita: `http` para sessão web, `http:token:<prefixo>` para [token de API](api.md#autenticação-por-token), `http:oidc:<client_id>` para access token de [cliente nativo](api.md#access-tokens-oidc-de-clientes-nativos) e `system:<motivo>` para contextos de sistema (como `system:native-client:register`). Nenhuma origem registra o segredo do token.
