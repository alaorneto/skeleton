# Deployment, credenciais e transporte de dados

Este roteiro orienta quem coloca a aplicação em produção e precisa operá-la ou recuperá-la sem relaxar a segurança. **Deployment** designa a instalação em execução (código, processos e serviços); **release** designa um conjunto identificado de código e dependências preparado para essa instalação. Atualizar código não transporta dados nem torna migrations reversíveis.

Antes de operar, leia [apps, pacotes e deployment](concepts.md#apps-pacotes-e-deployment) e [registros e banco de dados](concepts.md#registros-e-banco-de-dados). Os comandos abaixo usam caminhos de exemplo: substitua-os pelos caminhos provisionados no seu ambiente, preservando sempre a separação de contas e credenciais.

### Quem executa o quê

| Termo | Significado e uso seguro |
|---|---|
| Credencial | Identidade de conexão e respectivo segredo. Não equivale ao usuário Django. Nunca a exponha em logs, Git ou argumentos de linha de comando. |
| DSN | Endereço de conexão, normalmente uma URL com banco, host e role (podendo conter senha). `DATABASE_URL` é o DSN de runtime; `MIGRATION_DATABASE_URL` é o DSN owner. Conexões de runtime permanecem persistentes por 60 s e são validadas antes do reuso (`CONN_HEALTH_CHECKS`), impedindo que um reinício do PostgreSQL derrube a requisição seguinte. |
| Schema | Espaço de nomes dentro do banco (aqui, `skeleton`), e não outro banco. Contém tabelas, funções e infraestrutura de proteção. |
| Runtime | Processo que atende usuários com a role `skeleton_runtime`; lê e grava apenas o permitido, sem alterar o schema. |
| Owner | Role privilegiada `skeleton_owner`, usada offline para criar ou alterar infraestrutura e recuperar dados. Nunca serve requisições. |
| Migrator | Processo temporário que o agente executa com o perfil `migration` e a credencial owner para aplicar migrations. Não é uma terceira role nem um worker web. |
| Operador/agente | O serviço `agent` dos arquivos Compose, que prepara releases, migra e coordena manutenções, e o operador que o conduz pela tela de atualizações ou por `docker compose`. Só o `agent` tem a credencial owner; nenhum container tem o socket Docker, e nada disso chega ao processo web. |

**Todo deployment roda o agente, sempre em container.** A única instalação suportada são os arquivos Compose do repositório: `compose.standalone.yaml` como [instalação padrão de produção](#instalar-em-produção-1520), em um nó, `compose.yaml` como nó de aplicação de um cluster e `compose.sandbox.yaml` para avaliação. O serviço `agent` instala o release publicado na [primeira partida](#primeira-partida-pelo-agente-containers) e controla `web`, `worker` e `scheduler` [sem o socket Docker](#serviços-em-containers-sem-socket-docker). Apenas releases publicados e assinados chegam à instalação, e o operador [escolhe a versão do core](updates.md#atualizar-pelo-github) com uma confirmação por passo. Somente o desenvolvimento local (`runserver`, [README](../README.md)) dispensa o agente.

**Instalações fora dos containers não são mais suportadas (#932).** O agente no host, com virtualenv próprio, units de serviço e hooks de linha de comando, deixou de existir: o `agent.json` aceita só o backend `directory` com `service_control` (o backend `compose` é recusado com `unsupported_backend`; sem `service_control`, `missing_service_control`), e o subcomando `agent-install` saiu. Leve uma instalação dessas para os containers pelo roteiro "Trazer uma instalação de fora dos containers" de [alta disponibilidade](high-availability.md#roteiros): dump e restore do banco, `manage.py instance export-env`, cópia dos anexos e o primeiro nó do `compose.yaml` com a configuração exportada.

**Ordem segura:** provisione serviços e segredos → crie roles e schema → aplique migrations como owner → valide como runtime → inicie o processo web → confirme saúde e comportamento. Um check executado como owner não comprova o isolamento do processo web.

### Índices da auditoria (`sk_audit.0005`)

A migration `sk_audit.0005_audit_indexes` cria `sk_audit_record_created` com `CREATE INDEX CONCURRENTLY` e, só depois, remove os índices sem leitor, executando fora de transação (`atomic = False`). Em bancos grandes, a criação consome tempo e I/O, mas não bloqueia escritas.

Se a execução for interrompida, o índice pode ficar inválido sem registro da migration em `django_migrations`. Nesse caso, conecte como owner, execute `DROP INDEX CONCURRENTLY IF EXISTS skeleton.sk_audit_record_created;` e rode `migrate` novamente. O rollback (`migrate sk_audit 0004`) recria os índices anteriores.

### Apps fechadas por padrão

Toda app instalada nasce indisponível e desativada: sem linha de disponibilidade nenhuma organização a enxerga, e sem `AppInstallation` ela permanece desativada.

Após rodar as migrations e `sync_table_catalog`, execute `manage.py upgrade_app_activation` antes de liberar tráfego (`--dry-run` exibe o que mudará). O agente executa essa etapa automaticamente em `finish()`, usando a credencial runtime, em todo core publicado (`APP_ACTIVATION_UPGRADE_CORE`, 0.1.0); em deploys manuais, execute o comando explicitamente. Ele é idempotente e retomável, podendo ser repetido com segurança a cada deploy. `runtime.default_enabled` é ignorado e alterá-lo não ativa nenhuma app.

### API de serviços

Todo core publicado reconhece `runtime.service_api` ([API de serviços](service-api.md)); o piso `SERVICE_API_CORE_MINIMUM` é `0.0.0`. Apps já instaladas sem esse campo continuam carregando com o aviso `skeleton.W018`, mas novos releases precisam declará-lo, pois `package build` e `package doctor` recusam sua ausência.

### Contratos de apresentação

O core empacota `django-crispy-forms==2.7` e o pack SSR próprio `skeleton_crud`, incluídos no lock do release sem downloads em tempo de execução nem renderers alternativos. Novas publicações usam `manifest_version=2`, e todo core publicado suporta `col_span` e `rows` (pisos `MANIFEST_V2_CORE_MINIMUM` e `FIELD_DIMENSIONS_CORE_MINIMUM` em `0.0.0`). Pacotes v1 e v2 assinados continuam verificáveis sem normalizar JSON nem alterar bytes, digest ou inventário. O [contrato de interfaces](application-admin-ui-plan.md) define a grade de 12 unidades, dimensões e padrões, separando a administração da plataforma (`/platform/`) da visão da organização; nenhum layout concede acesso ou altera autorização, CAS ou persistência.

A prévia e a aprovação incluem `presentation_changes` (grupos, seções, telas, layouts e campos de configuração). Alterar apenas `col_span` ou `rows` gera `model_layout/change` sem incompatibilidade de configuração e integra o digest do plano. Mudanças incompatíveis aparecem de forma explícita: reordenar campos ou trocar rótulos preserva a configuração gravada, enquanto remoções, renomeações, mudanças de tipo ou restrições exigem migration histórica que mantenha o estado válido.

Após as migrations e antes de abrir tráfego, o agente executa `check_application_configuration` com a credencial runtime, além dos checks padrão. O comando percorre as organizações em transações independentes, não imprime valores ou segredos e recusa qualquer estado persistido incompatível. Em caso de falha, a manutenção e o journal permanecem preservados para recuperação — não há coerção nem descarte acionável via HTTP.

```sh
# Depois de migrations owner, no ambiente com somente DATABASE_URL runtime:
DJANGO_SETTINGS_MODULE=config.settings.production .venv/bin/python manage.py check_application_configuration
```

## Instalar em produção (#1520)

A instalação padrão de produção é **um servidor com um nó**, configurado pela tela de setup. O `compose.standalone.yaml` da raiz traz tudo o que ele precisa: o agente de deployment, `web`, `worker`, `scheduler`, PostgreSQL e Redis. Não há arquivo de configuração para montar à mão nem comando para criar o administrador. Mais nós são um passo **posterior e opcional**: quando um servidor só não bastar, [a mesma instância cresce](high-availability.md#roteiros), sem refazer o setup.

Um nó só não é alta disponibilidade: se o servidor cair, o sistema fica fora do ar até ele voltar ou até o [backup ser restaurado](backup-recovery.md#um-nó-perda-do-servidor) em outro.

| Arquivo | Para quê |
|---|---|
| `compose.standalone.yaml` | Produção em um nó. O padrão |
| `compose.proxy.yaml` | O proxy de TLS (Caddy) de um servidor sem painel, somado ao arquivo acima |
| `compose.node.yaml` | Um nó de uma instância com vários, todos com [a mesma configuração](high-availability.md#configuração), e o [servidor de dados](#provisionamento-postgresql) à parte. Só ao crescer |
| `compose.yaml` | O mesmo, num [cluster configurado por arquivo](high-availability.md#cluster-configurado-por-arquivo) |
| `compose.sandbox.yaml` | Avaliação e dados de teste no Coolify ([sandbox](#sandbox-no-coolify-369)) |

**Antes de começar:** um servidor Linux com Docker e Compose v2 (ou com o Coolify), um registro DNS do endereço público apontando para ele, e um servidor SMTP, que o setup testa com uma mensagem de verdade.

### Variáveis da instalação

Guarde-as no cofre de segredos: a [recuperação](backup-recovery.md) precisa dos mesmos valores. Gere cada senha com `openssl rand -hex 32`, só letras e dígitos, porque elas entram em URLs sem codificação.

| Variável | Uso |
|---|---|
| `SKELETON_PUBLIC_HOST` | Endereço público, sem esquema: `app.example.com` |
| `POSTGRES_PASSWORD` | Administrador do PostgreSQL; só o container do banco a recebe |
| `SKELETON_OWNER_DB_PASSWORD` | Role owner; só o `agent` e o init do banco a recebem |
| `SKELETON_RUNTIME_DB_PASSWORD` | Role runtime; digitada no setup |
| `REDIS_PASSWORD` | Senha do Redis; digitada no setup |

Opcionais: `SKELETON_BUNDLED_APPS` (padrão `calendar,ledger,helpcenter`; vazia, nenhuma), `SKELETON_ENABLE_EXAMPLE_APP` e `SKELETON_BILLING_ENABLED` (padrão `true`), as mesmas do `compose.yaml`; `SKELETON_WEB_WORKERS` e `SKELETON_WEB_THREADS` ([workers e threads](#workers-e-threads-do-web-1169)); `REDIS_MAXMEMORY` (padrão `256mb`); e `SKELETON_CORE_VERSION`, a versão da primeira partida (padrão a mais nova publicada). Decida as apps **antes** da primeira partida: numa instalação de produção, comece com `SKELETON_ENABLE_EXAMPLE_APP=false`, porque a app de exemplo existe para quem desenvolve.

### Sem painel

```sh
git clone --branch <vX.Y.Z> https://github.com/alaorneto/skeleton.git /srv/skeleton/source   # a tag da última release
install -m 600 /dev/null /srv/skeleton/<instância>.env                                      # preencha com as variáveis acima
cd /srv/skeleton/source
docker compose -p <instância> --env-file /srv/skeleton/<instância>.env \
  -f compose.standalone.yaml -f compose.proxy.yaml up -d --build
```

O `compose.proxy.yaml` põe um Caddy nas portas 80 e 443, que emite e renova sozinho o certificado de `SKELETON_PUBLIC_HOST`. Para isso o endereço precisa resolver para o servidor e as duas portas precisam estar abertas. Se o servidor já tem um proxy, deixe esse arquivo de fora e leve o proxy à rede do projeto, até `web:8000`; ele precisa repassar o `Host` original e **substituir** `X-Forwarded-Proto` e `X-Forwarded-For`. Subdomínios de organização e domínios próprios também pedem um proxy configurado para eles, porque este só atende `SKELETON_PUBLIC_HOST` ([endereços de organização](#endereços-de-organização-477)).

O nome do projeto (`-p`) identifica os volumes. Use sempre o mesmo, inclusive ao crescer.

### Com o Coolify

1. No environment do projeto, *+ New* → *Public Repository*, com *Build Pack* `Docker Compose`, *Base Directory* `/` e *Docker Compose Location* `/compose.standalone.yaml`. Use o branch [`sandbox`](#o-branch-sandbox), que apesar do nome sempre aponta para a última versão final publicada; nunca a `main`.
2. Cadastre as variáveis na aba *Environment Variables*.
3. Na configuração do serviço `web`, informe o domínio `https://<SKELETON_PUBLIC_HOST>:8000`. O sufixo é a porta do container, não uma porta pública. O proxy do Coolify emite o certificado; não use o `compose.proxy.yaml`.
4. *Deploy*.

### Primeiro acesso

Na primeira partida, o `agent` instala o release publicado e cria o schema, e o `web` abre o setup. O token de uso único sai no log do `web` (no Coolify, na aba de logs do serviço):

```sh
docker compose -p <instância> logs web | grep 'primeiro acesso'
```

Abra `https://<SKELETON_PUBLIC_HOST>/setup/` e siga as [seis etapas](#primeira-instalação-pelo-setup-146):

| Etapa | O que informar |
|---|---|
| Instância | O endereço e a URL pública já vêm preenchidos. Marque **Há um proxy reverso na frente recebendo o HTTPS** |
| Banco | Servidor `postgres`, porta `5432`, banco `skeleton`, usuário `skeleton_runtime` e a senha `SKELETON_RUNTIME_DB_PASSWORD` |
| Tabelas do banco | Nada: o agente já migrou, e a senha da role owner nunca é pedida |
| E-mail | O seu servidor SMTP |
| Cache e arquivos | `redis://redis:6379/0` e a senha `REDIS_PASSWORD`; anexos na pasta `/files`, já sugerida |
| Administrador | A primeira conta e a primeira organização |

Ao concluir, o `web` reinicia sozinho em modo normal. Entre com a conta criada e ative o segundo fator, exigido de administradores. Em seguida, [exporte a configuração](backup-recovery.md#configuração-da-instância) para o cofre e agende o [backup](backup-recovery.md#backup-de-um-nó).

*Resultado esperado:* `https://<SKELETON_PUBLIC_HOST>/health/ready/` responde `200`, `/setup/` responde `404`, e `docker compose ps` mostra `agent`, `web` e `worker` saudáveis. *Se falhar:* com o `agent` parado antes do setup, o motivo está no log dele (`initial_release_unavailable` indica que o servidor não alcança o GitHub). Um erro 403 ao enviar o token indica que o proxy não informa `X-Forwarded-Proto: https`. Se o certificado não sair, confira o DNS e as portas 80 e 443 e leia o log do `proxy`.

### Depois de instalado

- **Atualizações e aplicativos:** por `/platform/updates/` ([atualizações](updates.md)). Refazer o `up` ou o *Deploy* só reconstrói as imagens do agente e do runtime; o release ativo e a configuração continuam nos volumes. Para renovar as imagens, avance o checkout para a tag da versão instalada e repita o comando.
- **Configuração:** por `/platform/instance/` ([alterar depois do setup](#alterar-a-configuração-depois-do-setup-147)).
- **Senhas do banco:** o init do PostgreSQL só roda com o volume vazio. Para trocar uma senha, use `ALTER ROLE` no banco, atualize a variável e a configuração da instância e recrie os serviços.
- **Mais nós:** [crescer de um nó para vários](high-availability.md#roteiros) uma vez; depois, cada servidor novo entra pela página **Nós**, com um código e uma aprovação. A própria página lista o que ainda falta para receber outro nó.

## Settings e serviços

- `development`: PostgreSQL (`DATABASE_URL`, ou `tools/dev_postgres.py` para um banco local descartável), e-mail no console e cache LocMem. Sem configuração prévia, `runserver` inicia no modo [setup](#primeira-instalação-pelo-setup-146).
- `production`: exige PostgreSQL, Redis compartilhado, SMTP, `SECRET_KEY`, hosts explícitos, remetente padrão e chaves MFA, com `DEBUG=False`, cookies seguros, redirecionamento HTTPS/HSTS, validadores de senha e origens CSRF explícitas. O Redis requer um prefixo de chaves por instância (`SKELETON_CACHE_KEY_PREFIX` ou `?key_prefix=` na `CACHE_URL`, traduzido para o `KEY_PREFIX` do Django; definir ambos impede a partida; omitir gera `skeleton.W049` ou, em modo cluster, `skeleton.E049`). As sondas live e ready ficam isentas do redirecionamento HTTPS para healthcheck interno, sem expor inventário ou segredos.
- `migrate`: usa exclusivamente `MIGRATION_DATABASE_URL` (PostgreSQL, role owner) vinda do ambiente, sem fallback.
- `test`: usa `TEST_DATABASE_URL` (runtime) e `TEST_MIGRATION_DATABASE_URL` (owner) apontando para um PostgreSQL descartável — nunca o banco de produção.
- `build`: executa `collectstatic` com manifest storage sem exigir credenciais de produção. Não deve ser usado para servir requisições.
- `setup`: perfil do [primeiro acesso](#primeira-instalação-pelo-setup-146), sem banco de dados.
- **Somente PostgreSQL:** todos os dados da aplicação (usuários, negócio, auditoria, eventos, jobs, notificações e anexos) vivem no PostgreSQL. O check `skeleton.E025` recusa qualquer outro backend em `DATABASES` ou um `DATABASES` vazio fora do setup, e as migrations de infraestrutura falham explicitamente fora do PostgreSQL. O SQLite da instância guarda apenas configuração e estado do setup.
- **Arquivos:** `STORAGES["skeleton_files"]` é privado em todos os perfis. Em produção, configure `SKELETON_FILES_ROOT` fora de `STATIC_ROOT` em um volume persistente, ou `SKELETON_FILES_BACKEND=s3` com o extra `[s3]` e um bucket sem acesso público (`check --deploy` recusa armazenamento público ou ausente via `skeleton.E024`). Para delegar downloads ao proxy, configure `SKELETON_FILES_ACCEL=nginx` com uma `location` interna (`internal;`) em `SKELETON_FILES_ACCEL_PREFIX` apontando para a raiz privada, ou `SKELETON_FILES_ACCEL=sendfile` no Apache — o Django continua autorizando cada requisição ([arquivos](files.md#download)).
- **Motor de PDF dos documentos (#1183):** os [documentos para impressão](documents.md) são renderizados pelo WeasyPrint, o extra opcional `[pdf]` (`pip install "django-skeleton[pdf]"`), que precisa das bibliotecas de sistema Pango e HarfBuzz e de fontes: no Debian e no Ubuntu, `libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 fonts-liberation fonts-dejavu-core`. A imagem oficial (estágios `runtime` e `agent`) e o lock `requirements.txt` já trazem o motor e os pacotes. Sem ele, o núcleo parte normalmente e só a renderização de um documento falha, com o código `renderer_unavailable`; nenhum módulo importa o motor fora da renderização. As imagens do corpo de um documento têm limite próprio ([#1391](https://github.com/alaorneto/skeleton/issues/1391)): `SKELETON_DOCUMENTS_MAX_IMAGES` (padrão 50) imagens e `SKELETON_DOCUMENTS_MAX_IMAGE_BYTES` (padrão 20 MB) somados por documento. O agente aceita os wheels do motor a partir da 0.22.0: de um diretório `.data`, só páginas de manual (`data/share/man/man<N>/`, como as do fonttools), e razão de expansão de até 256:1 por arquivo (uma biblioteca do Pillow passa de 200:1). Um agente anterior recusa a release com `wheel_set_conflict`: atualize-o antes do núcleo. A partir da 0.22.1, a tela faz isso sozinha ([agente de transição](#atualizar-o-agente)); numa instância na 0.21.0, siga [Instância na 0.21.0](updates.md#instância-na-0210-agente-de-transição).

### Configuração da instância (#143)

As chaves do catálogo (`skeleton/instance/schema.py`: `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DATABASE_URL`, `CACHE_URL`, `EMAIL_URL`, chaves MFA e de provedores, limites e armazenamento de arquivos) seguem a precedência **ambiente > SQLite da instância > default**. O arquivo `.env` carregado na partida conta como ambiente. Chaves fora do catálogo são recusadas.

- **Variáveis de bootstrap:** `SKELETON_INSTANCE_DB` (padrão `var/instance/instance.sqlite3`) e `SKELETON_INSTANCE_KEY_FILE` (padrão `var/instance/master.key`) ficam exclusivamente no ambiente, assim como `DJANGO_SETTINGS_MODULE`, caminhos do inventário e do agente e o marcador de manutenção. A credencial owner (`MIGRATION_DATABASE_URL`) nunca é gravada no SQLite.
- **Comandos CLI:**
  - `manage.py instance set <chave> <valor>` valida e grava; prefira `--stdin` para segredos, mantendo-os fora do histórico do shell. Valores iniciados por `-` (o que ocorre em cerca de 1 a cada 64 chaves Fernet) seriam interpretados como opções e rejeitados com `unrecognized arguments`: passe-os via `--stdin` ou após `--` (`instance set mfa_encryption_keys -- <valor>`).
  - `instance unset` remove a chave; chaves obrigatórias (`DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, `DATABASE_URL`) só podem ser removidas do SQLite quando fornecidas pelo ambiente ou com `--force` (recurso de recuperação local).
  - `instance show` lista cada chave com sua origem efetiva (`env`, `instance` ou `default`), mascarando segredos; `instance status` exibe caminhos, versão do schema e pendências do setup; `instance export-template` gera um `.env` comentado sem valores; `instance setup-token` emite um novo token de primeiro acesso revogando o anterior ([setup](#primeira-instalação-pelo-setup-146)).
- **Migração de uma instalação existente:** instalações configuradas só por variáveis de ambiente continuam operando sem alteração, pois o ambiente tem precedência. Execute `manage.py instance import-env` para copiar as chaves do catálogo presentes no ambiente para o SQLite (`--keep-existing` preserva chaves já gravadas) e, em seguida, remova-as do ambiente.
- **Chave mestra:** criada automaticamente na primeira gravação de um segredo, com permissão `0600`, em arquivo separado do SQLite (que também nasce `0600` em modo WAL). Se a chave faltar ou não corresponder, a leitura de segredos falha explicitamente na partida sem recorrer ao default. **Faça backup da chave mestra separadamente do SQLite:** sem ela, os segredos tornam-se ilegíveis e precisam ser recadastrados. Se já houver segredos gravados e o arquivo da chave sumir, novas gravações de segredos falham com `MasterKeyMissing`, impedindo a criação acidental de uma nova chave incompatível. A criação usa publicação atômica (arquivo temporário com `flush`, `os.fsync`, `link` e `fsync` do diretório em POSIX), garantindo que partidas simultâneas leiam a mesma chave íntegra.
- **Rotação da chave mestra:** o arquivo aceita uma chave por linha, com a ativa na primeira linha (o formato original de linha única segue válido). `manage.py instance rotate-key` grava a nova chave à frente das anteriores com troca atômica (`os.fsync` do arquivo e do diretório em POSIX, modo `0600`) e recifra todos os segredos do SQLite em uma transação, registrando `("*", "rotate-key", "cli:rotate-key")` no `change_log` sem expor valores. Se a recifragem falhar, ambas as chaves permanecem no arquivo e tudo segue legível para nova tentativa. Após concluir, faça backup do novo arquivo de chave, reinicie a instância (processos leem os segredos na partida) e rode `manage.py instance rotate-key --drop-old`, que remove chaves antigas somente quando nenhum segredo depende mais delas. Backups antigos do SQLite requerem o arquivo de chave da mesma época. Em POSIX, `check --deploy` emite `skeleton.W036` se o SQLite ou a chave mestra estiverem legíveis por grupo ou outros (`chmod 600`).
- **Uma configuração para vários nós:** com `SKELETON_INSTANCE_MODE=replicated` (o `compose.node.yaml`), o SQLite de cada nó é uma cópia mantida pelo agente, e as gravações da página e de `manage.py instance set|unset|import-env` viram uma revisão da instância, que vale depois de aplicada nó a nó ([como funciona](high-availability.md#configuração)). `rotate-key` gira a chave em todos os nós pelo agente, e `--drop-old` é recusado, porque a retirada da antiga faz parte da rotação. O setup não abre nesse modo.
- **Modo cluster:** em ambientes com múltiplos nós de aplicação, a configuração precisa ser idêntica em todos os nós — um SQLite local por nó divergiria. A variável de bootstrap `SKELETON_INSTANCE_MODE=cluster` (padrão `standalone`; um valor que não seja `standalone`, `replicated` ou `cluster` impede a partida) faz a instância ler **exclusivamente do ambiente**:
  - o SQLite não é aberto para configuração e o setup nunca é acionado (se faltar `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` ou `DATABASE_URL`, a partida falha com `ImproperlyConfigured` listando as chaves ausentes);
  - `/platform/instance/` torna-se somente leitura (gravar ou clicar em "Pedir reinício" retorna 409 `instance_cluster_mode`) e `manage.py instance set|unset|import-env|rotate-key|setup-token` recusam alterações;
  - para migrar uma instalação `standalone` para cluster, execute nela `manage.py instance export-env --output /caminho/cluster.env`: o comando grava um arquivo novo (`0600`) com todas as chaves efetivas e segredos decifrados no formato `NOME="valor"` compatível com `env_file` do Compose, recusando sobrescrever (`export_target_exists`) ou imprimir no terminal (`export_requires_file`), e registra apenas o evento `instance.exported` e o `change_log` sem valores. Guarde o arquivo no cofre, distribua aos nós e remova a cópia local;
  - em cluster, os anexos exigem armazenamento compartilhado (`SKELETON_FILES_BACKEND=s3` ou `SKELETON_FILES_SHARED=true` com `SKELETON_FILES_ROOT` em volume compartilhado como NFS, EFS ou CephFS; caso contrário, `skeleton.E048`). Chaves remanescentes no SQLite são ignoradas e disparam `skeleton.W048`. Alterações de configuração em cluster exigem atualizar o arquivo de ambiente e reiniciar os nós.
- **Validação na gravação:** os sete keyrings (`MFA_ENCRYPTION_KEYS`, `IDENTITY_PROVIDER_ENCRYPTION_KEYS`, `INTEGRATION_ENCRYPTION_KEYS`, `BILLING_ENCRYPTION_KEYS`, `REMOTE_INSTANCE_ENCRYPTION_KEYS`, `FILES_STORAGE_ENCRYPTION_KEYS` e `APP_SECRET_ENCRYPTION_KEYS`) aceitam apenas chaves Fernet válidas, e `secret_key` exige ao menos 50 caracteres com no mínimo 5 distintos (mesmo critério de `security.W009`). Essa validação vale em `manage.py instance set`, `import-env`, no setup e em `/platform/instance/`, sem nunca ecoar o valor enviado na mensagem de erro. Valores antigos já persistidos continuam sendo lidos; a validação aplica-se a novas gravações.

### Endereços de organização (#477)

Consulte o guia completo — incluindo DNS, TLS, proxy, roteiro de verificação e limites — em [endereços de organização](organization-sites.md).

- `SKELETON_ORGANIZATION_BASE_DOMAIN` (catálogo da instância, padrão vazio): define o domínio base dos endereços `<slug>.<domínio base>` (por exemplo, `skeleton.com`). Vazio, o recurso fica desativado e todas as organizações respondem apenas em `/o/<uuid>/`. Deve conter somente o domínio (sem esquema, caminho, porta ou curinga) e exige `SKELETON_PUBLIC_URL` para definir esquema e porta; erros disparam `skeleton.E038`.
- **Domínio base dedicado:** todos os subdomínios abaixo dele recebem o cookie de sessão compartilhado entre o domínio principal e os endereços das organizações ([sessão entre hosts](authentication-sso.md#sessão-entre-o-domínio-principal-e-os-endereços-de-organização)). Não delegue subdomínios a terceiros nem hospede outras aplicações sob ele. Ativar o domínio base altera o nome do cookie de sessão para `skeleton_session`, exigindo um novo login de todos os usuários. Defina `SKELETON_PUBLIC_URL` dentro desse domínio base (ex.: `https://app.skeleton.com`), senão a sessão não será compartilhada (`skeleton.W039`).
- `SKELETON_ORGANIZATION_CUSTOM_DOMAINS` (catálogo da instância, booleano, padrão desligado; requer domínio base): permite que o administrador da organização cadastre até 3 domínios próprios em `/o/<org>/settings/domains/` e comprove posse via registro TXT `_skeleton-site.<domínio>` ([#488](https://github.com/alaorneto/skeleton/issues/488)). A reverificação periódica usa `manage.py verify_domains --recheck` ([reverificação de domínios](#reverificação-de-domínios)): três falhas consecutivas marcam o domínio como falho e revogam a posse.
- Com domínio base ativo, `.<domínio base>` é acrescentado automaticamente ao final de `ALLOWED_HOSTS` (inclusive em produção); não o inclua manualmente em `DJANGO_ALLOWED_HOSTS`. A primeira entrada continua sendo o host de saúde padrão.
- Quando o endereço de uma organização está ligado, todos os **novos** e-mails (notificações, convites, links de ingresso e aprovações de pedido) usam links em `<slug>.<domínio base>`; ao desligá-lo, novos e-mails voltam ao domínio principal e links antigos para o subdomínio passam a responder 404 ([notificações](notifications.md#email-imediato)).

#### Domínios próprios (#489)

Com `SKELETON_ORGANIZATION_CUSTOM_DOMAINS` e o domínio base ativos, qualquer domínio próprio comprovado de uma organização com endereço habilitado funciona exatamente como `<slug>.<domínio base>` — com URLs limpas, marca própria e os mesmos bloqueios.

`ALLOWED_HOSTS` passa a usar `SiteAllowedHosts` (`skeleton/tenancy/site.py`), preservando os hosts estáticos de `DJANGO_ALLOWED_HOSTS` e agregando dinamicamente os domínios com posse ativa (`SiteDomainClaim`). Curingas e padrões com ponto inicial nunca entram nessa lista, e `"*"` segue recusado em produção.

- **Propagação:** os domínios próprios ficam em cache por processo por 30 s (`custom_hosts`), portanto comprovações ou revogações levam até 30 s para refletir em cada worker.
- **Indisponibilidade do banco:** hosts estáticos continuam aceitos; domínios próprios permanecem aceitos apenas enquanto houver cache válido de até 5 minutos e, após isso, falham fechados sem gerar erro 500. Se um host aceito pelo cache deixar de ser reconhecido na classificação, recebe o 404 neutro — nunca a plataforma.
- **Sessão:** no domínio próprio, o cookie de sessão vale apenas para aquele host; o login é local e OIDC/SAML não são oferecidos ([login no endereço da organização](authentication-sso.md#login-no-endereço-da-organização)).
- **HSTS:** respostas em domínios próprios enviam `Strict-Transport-Security: max-age=<SECURE_HSTS_SECONDS>` sem `includeSubDomains` nem `preload`, evitando forçar HTTPS em outros subdomínios do cliente; no domínio base, o cabeçalho padrão permanece inalterado.
- **Proxy e TLS:** o proxy deve repassar o cabeçalho `Host` original e emitir um certificado por domínio próprio (a aplicação não emite certificados). Para emissão sob demanda, o proxy consulta `GET http://<DJANGO_HEALTH_HOST>/health/site-host/?domain=<host>`: retorna `200` (corpo vazio) para endereços ativos por slug ou domínio próprio comprovado e `404` para todo o resto. Essa rota responde apenas no host de saúde, fica isenta de redirecionamento HTTPS (`SECURE_REDIRECT_EXEMPT`) e retorna apenas sim ou não. Sem emissão automática, o domínio comprova normalmente, mas o navegador exibirá erro de certificado até emissão manual.
- **Links em e-mails:** organizações com domínio próprio comprovado usam esse domínio nos e-mails enviados (o mais antigo, caso haja mais de um).

### Provedor OIDC para clientes nativos (#603)

O provedor OIDC ([autenticação](authentication-sso.md#provedor-oidc-para-clientes-nativos-603)) só é habilitado com uma chave RSA de assinatura, mantida sempre fora do repositório e fora do SQLite da instância:

- `IDP_OIDC_PRIVATE_KEY` (conteúdo PEM no ambiente) ou `IDP_OIDC_PRIVATE_KEY_FILE` (caminho de um arquivo PEM com modo `0600`; definir ambos impede a partida);
- `IDP_OIDC_PRIVATE_KEYS_FILE` (opcional): JSON `[{"pem": "...", "not_before": "<ISO 8601>", "expires_at": "<ISO 8601>"}]` para rotação sem interrupção.

```sh
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out /etc/skeleton/oidc-key.pem
chmod 600 /etc/skeleton/oidc-key.pem   # IDP_OIDC_PRIVATE_KEY_FILE=/etc/skeleton/oidc-key.pem
```

**Rotação:** publique a chave nova antes de começar a assinar, com `not_before` no futuro, para que o JWKS a anuncie e os clientes a armazenem. A partir de `not_before`, ela passa a assinar novos tokens; mantenha a chave anterior até expirar o último `id_token` emitido por ela e então defina `expires_at` ou remova-a. Como a chave assina apenas `id_token` (access tokens são opacos), a troca não derruba sessões de dispositivos.

**Host canônico:** defina `SKELETON_PUBLIC_URL` com a origem pública (`https://app.example.com`), usada como issuer e origem de todos os endpoints do discovery — inclusive atrás de proxy e em endereços de organização. Na ausência dela, o issuer é derivado da requisição, exigindo que o proxy repasse o `Host` original e `X-Forwarded-Proto` (`SECURE_PROXY_SSL_HEADER`). Aplique as migrations (`allauth_idp_oidc` e `sk_accounts.0010`) antes de registrar o primeiro cliente com `manage.py native_client register`.

### Primeira instalação pelo setup (#146)

Uma instância nova sobe sem exigir `.env` nem comandos prévios: enquanto faltar alguma chave obrigatória (`secret_key`, `allowed_hosts` ou `database_url`) no ambiente e no SQLite da instância, os entrypoints WSGI (`config.wsgi`), ASGI (`config.asgi`) e `manage.py runserver` iniciam em **modo setup** (`config.settings.setup`).

O modo setup também permanece ativo enquanto uma configuração iniciada não for concluída: mesmo após os passos "Instância" e "Banco runtime" gravarem as três chaves obrigatórias, um reinício antes da conclusão retorna ao passo pendente, evitando subir com perfil de produção ainda sem cache, e-mail e demais ajustes. Considera-se iniciado apenas o setup que salvou ao menos uma etapa (emitir o token isoladamente não conta). Para abandonar o setup iniciado e configurar manualmente, defina `SKELETON_SETUP=off`.

Nesse modo não existe alias de banco de dados, a sessão utiliza cookie assinado derivado da chave mestra e apenas `/setup/` e as sondas de saúde respondem (qualquer outra rota redireciona para `/setup/`). Erros de leitura do SQLite distintos de tabela inexistente (como `database is locked`) respondem `503` com `Retry-After: 5` em vez de reabrir o setup. `SKELETON_SETUP=off` desliga o redirecionamento automático (útil para ferramentas e instâncias provisionadas externamente). O runtime suportado em produção é WSGI com Gunicorn ([arquitetura](architecture.md)).

1. **Token:** na primeira partida, o processo gera um token de uso único (válido por 24 h), grava apenas o SHA-256 no SQLite, imprime o token uma única vez no log e o salva em `setup-token` (`0600`, ao lado do SQLite). Tokens incorretos, reutilizados ou expirados recebem `403`, com limite de 5 tentativas por IP em 15 minutos (`429`), contabilizado por processo. Um token válido é conferido antes do limite, entrando mesmo após falhas do mesmo IP (útil atrás de proxy). Cada recusa emite o evento de segurança `setup.token_rejected`, sem expor o token. Reiniciar sem token aberto gera um novo. Sem reiniciar, `manage.py instance setup-token` (no Compose, `docker compose exec web python manage.py instance setup-token`) revoga tokens abertos e emite um novo apenas na saída do comando e em `setup-token`; após o setup concluído, o comando recusa a emissão. A sessão do setup é um cookie assinado renovado a cada requisição (`SESSION_SAVE_EVERY_REQUEST`), expirando após 2 horas de inatividade.

2. **Instância:** configura hosts, origens CSRF, confiança no proxy e endereço público.
   - O campo de hosts já sugere o host da requisição (sem porta, preservando IPv6 entre colchetes), e o fuso horário padrão (`default_timezone`) vem com `America/Sao_Paulo` selecionado.
   - A confiança no proxy nunca vem pré-marcada a partir de cabeçalhos recebidos — o operador precisa ligá-la explicitamente.
   - O endereço público é sugerido pela origem da requisição (exigido por links e provedores de pagamento, `skeleton.W037`). Se as origens CSRF ficarem em branco com o endereço público preenchido, o setup grava esse endereço como origem confiável, prevenindo o erro de CSRF mais frequente após a conclusão.
   - Essa etapa gera automaticamente `SECRET_KEY` e os sete keyrings verificados por `skeleton.E026`/`E027` (`MFA_ENCRYPTION_KEYS`, `IDENTITY_PROVIDER_ENCRYPTION_KEYS`, `INTEGRATION_ENCRYPTION_KEYS`, `BILLING_ENCRYPTION_KEYS`, `REMOTE_INSTANCE_ENCRYPTION_KEYS`, `FILES_STORAGE_ENCRYPTION_KEYS` e `APP_SECRET_ENCRYPTION_KEYS`), gravando-os cifrados no SQLite sem exibi-los.
   - Antes de gravar, valida tudo o que impediria a partida: cada host deve conter apenas o nome (sem `http://`, porta ou caminho; `.exemplo.com` cobre subdomínios e IPv6 vai entre colchetes), `*` é recusado em produção, origens CSRF devem seguir `https://host` sem caminho e o host do endereço público deve estar nos hosts aceitos.

3. **Banco runtime:** recebe servidor, porta, nome do banco, usuário (`skeleton_runtime`) e senha em campos separados, montando a URL com percent-encoding (`build_dsn` em `skeleton/setup/database.py`) para aceitar qualquer caractere na senha. O bloco "Avançado" aceita a URL completa, restringindo parâmetros libpq à lista fechada `CONNECT_OPTIONS` (`sslmode`, `sslrootcert`, `sslcert`, `sslkey` e `target_session_attrs`; opções como `passfile` ou `servicefile` são recusadas tanto no teste de conexão quanto no alias do setup) e ignorando os campos individuais quando preenchido. A role é rejeitada se for superuser, possuir `BYPASSRLS`, for dona do schema `skeleton`, possuir `CREATE` nele ou se o schema ainda não existir (provisione antes com `deploy/postgres/bootstrap.sql`), indicando em cada caso a role esperada.

4. **Schema:** solicita apenas usuário (`skeleton_owner`) e senha, reaproveitando banco, host e porta da etapa anterior (URL completa no bloco "Avançado"). A credencial owner (dona do schema no mesmo banco, outra role) executa `migrate`, `sync_table_catalog` e o check de schema **exclusivamente na memória daquela requisição**, sem gravá-la no SQLite, nos logs ou na sessão; falhas registram apenas a classe da exceção, sem `exc_info`.

   Falhas de conexão nas etapas 3 e 4 são apontadas no campo correspondente com mensagem própria do setup — nunca exibindo a mensagem bruta do driver, o usuário ou a senha. O log `skeleton.setup` registra apenas `setup.database_connect_failed code=... error_class=... sqlstate=...`. Antes de acionar o driver, o setup testa resolução DNS e conexão TCP (limite de 5 s) para distinguir causas de rede:

   | Código | Campo | Causa |
   |---|---|---|
   | `dns` | Servidor | o nome não resolve (no Docker, use o nome do serviço, não `localhost`) |
   | `refused` | Porta | nada escuta no endereço e porta, ou um firewall recusa |
   | `timeout`, `network` | Servidor | o servidor não respondeu em 5 s ou não é alcançável |
   | `auth` | Senha | usuário ou senha recusados (SQLSTATE `28P01`/`28000`, ou texto do servidor quando o psycopg não traz SQLSTATE) |
   | `database_missing` | Nome do banco | o banco não existe (`3D000`) |
   | `too_many_connections` | — | excesso de conexões (`53300`) |
   | `connect_failed` | — | outra falha; a tela mostra a classe do erro |

5. **E-mail, cache e arquivos, e administrador inicial:** o setup aplica as exigências do perfil final com que a instância subirá, registrado em `SKELETON_SETUP_TARGET` por `select_settings_module`. Pelo WSGI de produção, e-mail SMTP (`smtp+tls://`, `smtp+ssl://` ou `smtp://`) e cache Redis compartilhado (`redis://` ou `rediss://`) são obrigatórios; apenas `development` e `test` aceitam backends locais (`target_is_strict` em `skeleton/setup/mode.py`; perfis desconhecidos são tratados como produção). Cada etapa valida todos os campos antes de gravar qualquer valor, impedindo salvamentos parciais.
   - **E-mail:** recebe servidor, porta, segurança (STARTTLS, SSL/TLS ou nenhuma, convertidos em `smtp+tls://`, `smtp+ssl://` e `smtp://`), usuário e senha em campos separados (codificados na URL), ou URL completa no bloco "Avançado" (em produção, apenas esquemas SMTP). Inclui envio de teste cujas falhas apontam o campo a corrigir conforme a classe da exceção (autenticação, remetente, destinatário, segurança, host, porta, tempo esgotado ou conexão fechada), sem exibir a resposta SMTP nem gravar traceback para falhas conhecidas. Fora de produção, "Configurar depois" marca a etapa como `skipped` sem bloquear a conclusão, e a tela final lembra de definir `email_url` e `default_from_email` em `/platform/instance/`.
   - **Cache e arquivos:** recebe o endereço do Redis (`redis://redis:6379/0`) e a senha em campos separados, além do campo opcional "Prefixo das chaves no cache" (`cache_key_prefix`, sugerido a partir do primeiro host) para isolar instâncias no mesmo Redis. Endereços contendo `@` são recusados; a senha recebe percent-encoding e é gravada cifrada em `cache_url` sem nunca voltar à tela (instâncias antigas concluídas sem Redis configuram via `manage.py instance set cache_url --stdin`). No armazenamento, apenas a seção da opção escolhida (pasta local ou S3) fica visível via CSS. A pasta local vem sugerida com a `location` de `STORAGES["skeleton_files"]` (`SKELETON_FILES_ROOT`, como `/files` nos arquivos Compose; sem a variável, o padrão `var/files` sob o agente cai dentro do release somente leitura e é recusado). Antes de gravar, a etapa valida o `E024` e testa os serviços ativos: envia `PING` ao Redis (limite de 5 s, sem retentativa) e, para S3, grava e remove um objeto de prova usando a região, o endpoint e as credenciais do ambiente (`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` ou papel IAM). Falhas indicam o campo exato e registram apenas `setup.probe_failed probe=... error_class=...` em `skeleton.setup`, sem expor URL, senha ou resposta do servidor. Fora de produção e sem endereço Redis, nenhum teste de cache é feito.
   - **Administrador e organização:** executa `bootstrap_identity` validando a senha com os validadores do Django. Reenviar a etapa com o mesmo e-mail preserva a senha atual, com aviso na tela.

6. **Conclusão:** com todas as etapas validadas, a tela final resume o que cada uma gravou, sem nenhuma senha, com "Editar" para voltar a ela. Ao clicar em "Conferir e concluir", o setup executa `manage.py check` no perfil de destino em um processo filho (mesmo interpretador, sem shell, `SKELETON_SETUP=off`, limite de 60 s; `skeleton/setup/preflight.py`). Se houver erro que impediria a partida (falta de Redis, SMTP ou hosts), a tela responde `400` com o diagnóstico sanitizado (trechos `esquema://…` substituídos por `[URL]`, limitado a 300 caracteres) e mantém o setup aberto para correção. Se não for possível iniciar o processo filho, conclui com um aviso.

   Concluído o setup e até o processo reiniciar, toda rota fora de `/health/` e `/static/` — inclusive `/setup/` — responde `503` com `Retry-After: 5` e uma página de espera com atualização automática, sem executar nenhuma view do setup. Após o reinício em modo normal, `/setup/` passa a responder `404`. Com reinício automático, a tela redireciona ao login; com reinício manual, exibe os comandos aplicáveis (`docker compose restart web worker scheduler`, `runserver`).

   O mecanismo de reinício comporta-se conforme o ambiente: `SKELETON_SETUP_RESTART=exit` encerra o processo com código `3` (`WORKER_BOOT_ERROR` do Gunicorn, encerrando o processo mestre para acionar a política de reinício do container); no Gunicorn comum envia `SIGHUP`; no `runserver` aciona recarga. Atenção: com `gunicorn --preload`, `SIGHUP` não recarrega os settings (workers herdam o modo setup), exigindo reinício completo do serviço. Falhas inesperadas nas etapas de schema, e-mail ou administrador exibem apenas a classe do erro e gravam etapa e traceback em `skeleton.setup` sem valores de formulário.

**Retomar o setup.** Todo passo salvo permanece no SQLite da instância: retornar a uma etapa já salva preenche os campos não secretos (hosts, origem, banco, servidor SMTP, Redis sem senha e armazenamento), e deixar um campo de senha em branco preserva o segredo gravado — senhas e URLs com credenciais nunca entram no HTML. Valores gravados ilegíveis apenas deixam o campo vazio. As etapas "Tabelas do banco" e "Administrador" exigem as etapas anteriores concluídas e redirecionam automaticamente com explicação caso falte alguma; as demais podem ser preenchidas em qualquer ordem.

Todas as telas do setup usam formulários HTML com CSRF e zero JavaScript. A página inicial lista o que ter em mãos e direciona à primeira etapa pendente; cada etapa exibe "Etapa N de 6", introdução, marcador "(opcional)", botão "Voltar" e confirmação ao avançar. Em modo setup, `SKELETON_SETUP_ALLOWED_HOSTS` (padrão `localhost,127.0.0.1`) controla os hosts aceitos e `SKELETON_SETUP_SECURE_COOKIES` controla cookies seguros (ligado por padrão quando `DJANGO_DEBUG` é falso).

**Setup atrás de proxy TLS.** Se o proxy termina TLS, o Django em modo setup recebe a requisição como `http://` enquanto o navegador envia `Origin: https://<host>`, fazendo todo POST — inclusive o do token — falhar com `403` de CSRF. Como `DJANGO_TRUST_PROXY` salvo na etapa **Instância** só vigora após o setup, configure a variável de bootstrap `SKELETON_SETUP_TRUST_PROXY=true`, que ativa `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")` **exclusivamente durante o setup** (o padrão herda `DJANGO_TRUST_PROXY` do ambiente ou SQLite, senão desligado). Aplicam-se as mesmas precauções de `DJANGO_TRUST_PROXY`: habilite apenas se o proxy substituir o `X-Forwarded-Proto` vindo do cliente e se o backend não for acessível diretamente. Como essa variável não é persistida, habilite também a confiança no proxy na etapa **Instância** para o modo normal. Como alternativa sem confiar no proxy, defina a origem exata em `DJANGO_CSRF_TRUSTED_ORIGINS` no ambiente (que também terá precedência sobre o SQLite após o setup).

### Alterar a configuração depois do setup (#147)

A tela `/platform/instance/` organiza as chaves do catálogo por seção (`SettingSpec.group`, seguindo a ordem de `SETTING_GROUPS` em `skeleton/instance/schema.py`: segurança e acesso, chaves de cifra, banco e cache, endereços, e-mail e push, arquivos, limites e retenção, tokens de API, cobrança, aplicativos e observabilidade), com busca (`?q=`) e filtro por origem (`?origem=env|instance|default`) no servidor.

Cada linha apresenta descrição, chave, variável de ambiente, valor e origem efetiva (`ambiente`, `configuração da instância` ou `padrão do núcleo`):
- segredos aparecem mascarados como definidos ou vazios, com o selo "Segredo";
- chaves provenientes do ambiente recebem o selo "Somente leitura" (tentativas de gravação respondem `409`);
- clicar em "Alterar" abre o editor adequado ao tipo (Sim/Não para booleano, numérico para inteiro, campo de senha para segredo); valores recusados retornam na própria linha aberta e ancorada, sem repetir o valor enviado.

O acesso é exclusivo do administrador da plataforma (`403` para demais perfis, exigindo MFA quando configurado) e cada edição requer autenticação recente. Chaves obrigatórias só podem ser substituídas: se o ambiente não fornecer a chave, "Voltar ao padrão" fica oculto e o POST responde `409`, pois apagar a chave faria o próximo reinício cair em um setup já encerrado (`404`). A URL do banco passa pela mesma verificação de privilégios do setup.

Toda alteração registra no `change_log` do SQLite (chave, ação e `platform:<usuário>`) e dispara o evento de segurança `instance.setting_changed`, sempre sem o valor. As mudanças entram em vigor após o reinício; "Pedir reinício" exige página de confirmação ([ações pela intenção](ui-design.md#ações-pela-intenção)) e usa o mesmo mecanismo da conclusão do setup.

**Containers e imagem Docker.** A imagem utiliza Python 3.14-slim fixado por patch e digest multiarquitetura em ambos os Dockerfiles (atualizados via Dependabot), bibliotecas XML/xmlsec, Pango, HarfBuzz e as fontes dos [documentos](documents.md), usuário não-root e Gunicorn WSGI. O contexto de build exclui `var/` (SQLite, chave mestra e PostgreSQL local), `.private/`, `.sso-fixtures/` e quaisquer arquivos `*.sqlite3`, `*.pem` e `*.key` em qualquer profundidade. Nenhum estágio copia o contexto inteiro em camada: `project-assets` lê `templates/` via bind mount, exigindo BuildKit (padrão desde o Docker 23; o builder legado falha em `RUN --mount`). `collectstatic` roda no build, WhiteNoise vem após `SecurityMiddleware`, produção utiliza `CompressedManifestStaticFilesStorage` com `STATIC_ROOT=staticfiles` (que grava `.gz` e, com o extra `whitenoise[brotli]` das dependências, `.br`; o WhiteNoise entrega Brotli a quem envia `Accept-Encoding: br` e gzip aos demais, [#1225](https://github.com/alaorneto/skeleton/issues/1225)), e desenvolvimento usa `runserver`/`staticfiles`. Nunca dispare migrations automaticamente na partida de cada worker.

**Nó de aplicação de um cluster (`compose.yaml`).** Uma instalação nova começa em [um nó, pelo setup](#instalar-em-produção-1520), e cresce pelo `compose.node.yaml`, com [uma configuração para todos os nós](high-availability.md#configuração). Este arquivo é a alternativa de quem guarda a configuração num cofre e a distribui aos nós. O `compose.yaml` da raiz representa **um nó de aplicação** em alta disponibilidade — contendo o agente de deployment e os serviços `web`, `worker` e `scheduler`, sem PostgreSQL nem Redis, que rodam no [servidor de dados](#provisionamento-postgresql) (`deploy/data-server/compose.yaml`, um projeto por instância). Cada nó executa esse arquivo como projeto independente atrás de um balanceador que sonda `/health/ready/` (guia completo em [alta disponibilidade](high-availability.md)). Nenhum serviço monta o socket Docker, e a credencial owner existe apenas no serviço `agent` de nós candidatos.

| Serviço | Papel |
|---|---|
| `agent` | Imagem do alvo `agent` do `Dockerfile`. Opera como candidato (com `SKELETON_MIGRATION_DATABASE_URL`, apto a virar primário e migrar) ou seguidor (`SKELETON_AGENT_ROLE=follower`, usando `SKELETON_COORDINATION_DATABASE_URL` da role `skeleton_agent` e sem credencial owner — um seguidor que receba a owner falha com `follower_has_owner`). O bootstrap grava o bloco `cluster` em `agent.json` usando `SKELETON_NODE_ID`, `SKELETON_AGENT_ROLE` e `SKELETON_CLUSTER_PREFERRED`, e o marcador de drenagem em `/control/drain`. O agente não publica porta: os nós conversam só pelo PostgreSQL ([barramento](#agente-em-vários-nós-678)). Volumes: `agent_private`, `agent_state` (caminho compartilhado em `SKELETON_AGENT_STATE_SOURCE` quando houver dois ou mais candidatos), `releases`, `control` e `control_state` (somente leitura). |
| `web`, `worker`, `scheduler` | Imagem de runtime executando o [inicializador](#serviços-em-containers-sem-socket-docker) com `--wait-for-agent`, garantindo que o serviço só suba quando o agente confirmar o release do cluster. Montam `releases` e `control` somente leitura, `control_state`, a [CA do servidor de dados](#certificado-do-servidor-de-dados) (`SKELETON_CA_FILE`) e os anexos (`SKELETON_FILES_SOURCE` compartilhado ou S3 na configuração). Recebem `SKELETON_INSTANCE_MODE=cluster`, `SKELETON_NODE_ID` e `SKELETON_DRAIN_MARKER`. O Gunicorn lê `SKELETON_WEB_WORKERS` (padrão `3`) e `SKELETON_WEB_THREADS` (padrão `4`) pelo [arquivo de configuração do núcleo](#workers-e-threads-do-web-1169). |

Em modo cluster, todos os nós compartilham a mesma configuração via ambiente: `SKELETON_INSTANCE_ENV_FILE` (obrigatória) aponta para o arquivo privado gerado por `manage.py instance export-env`, carregado via `env_file` por todos os serviços — inclusive pelo agente, que o repassa aos seus perfis. Esse arquivo reúne a URL do banco (com `sslmode=verify-full` até o servidor de dados), o cache com `SKELETON_CACHE_KEY_PREFIX`, o e-mail, as chaves e os anexos (S3 ou `SKELETON_FILES_SHARED=true`). Dimensione o `max_connections` do PostgreSQL para acomodar `nós × (workers × threads do Gunicorn + worker + scheduler) + agente`, ou utilize o PgBouncer do servidor de dados para a role runtime.

1. **Instância:** é a que o setup [instalou em um nó](#instalar-em-produção-1520). O roteiro [crescer de um nó para vários](high-availability.md#roteiros) traz os comandos dos passos seguintes.
2. **Servidor de dados e configuração:** suba um projeto `deploy/data-server/compose.yaml` por instância, leve o banco para ele e exporte a configuração com `manage.py instance export-env`; armazene o arquivo no cofre de segredos e entregue-o a todos os nós.
3. **Primeiro nó:** a própria instalação existente, com o mesmo nome de projeto, como candidato com `SKELETON_CLUSTER_PREFERRED=true`. O agente adquire a trava do primário, mantém o release ativo e as apps, publica o release do cluster e inicia os serviços. Num volume vazio, ele instala a geração 0 a partir do release publicado (ou `SKELETON_CORE_VERSION`).
4. **Demais nós:** sobem autonomamente — cada agente confere os pacotes do release ativo do cluster e o recebe do primário pelo barramento antes de liberar os serviços.
5. **Operação contínua:** atualizações e apps ocorrem por [`/platform/updates/`](updates.md) em qualquer nó (encaminhado ao primário); alterações de configuração são aplicadas atualizando o arquivo de ambiente e executando um reinício em rolagem.

```sh
docker compose -p no-a --env-file /srv/skeleton/no-a.env up -d   # um nó; o .env do projeto tem as variáveis acima
docker compose -p no-a exec agent python -m deployment_agent --config /agent/private/agent.json cluster status
```

Ao [retirar uma app first-party com dados](#apps-first-party), declare `SKELETON_BUNDLED_RETAINED` no arquivo de ambiente da instância (`SKELETON_INSTANCE_ENV_FILE`), não no `.env` do projeto: o `compose.yaml` não a repassa de lá. O agente a leva a todos os perfis (`runtime`, `migration` e `build`), para que as fases de uma atualização continuem classificando as tabelas retidas.

O healthcheck do `web` (`python -m skeleton.api.healthcheck`) consulta `/health/live/` localmente sem inicializar o Django, escolhendo o cabeçalho `Host` nesta ordem: `localhost` em modo setup; depois `DJANGO_HEALTH_HOST` (se definido no ambiente ou no SQLite da instância); caso contrário, o primeiro host de `DJANGO_ALLOWED_HOSTS`. Só é necessário definir `DJANGO_HEALTH_HOST` quando o primeiro item da lista não serve como host concreto (por exemplo, um curinga `.example.org`), e o valor escolhido precisa estar na allowlist. Durante uma manutenção, quem responde na porta é o inicializador, com 503 e o cabeçalho `X-Skeleton-Maintenance`, e o healthcheck o aceita (#1543). Na primeira partida, enquanto o serviço ainda espera o agente instalar a versão ou entrar no cluster, o cabeçalho não vai e o container segue como *starting*: quem espera o container ficar saudável continua esperando a aplicação. Numa manutenção, o processo do container está vivo, e um painel que segue a saúde do Docker (o Coolify, por exemplo) tiraria da rota a página de manutenção e o console de resgate. Para o agente e para um balanceador que consulta `/health/ready/`, a resposta continua 503. O mesmo vale quando a versão ativa não consegue iniciar: o container segue saudável para o console de resgate continuar acessível, e o motivo fica no estado dos serviços e no log. A sonda e o inicializador vêm da imagem: reconstrua a imagem para recebê-los numa instalação existente. No `compose.standalone.yaml` e no `compose.sandbox.yaml`, o web usa os nomes `postgres` e `redis` da rede Compose; no `compose.yaml`, usa os endereços do servidor de dados (em um único host, `host.docker.internal` alcança o host).

Por padrão, `SKELETON_BUNDLED_APPS` (`calendar,ledger,helpcenter`), `SKELETON_ENABLE_EXAMPLE_APP` e `SKELETON_BILLING_ENABLED` vêm ligados e podem ser desativados por variável de ambiente; a cobrança ligada não cobra nada sem produtos, preços e conta de provedor configurados.

O `helpcenter` é a app **Suporte**, que desenha o botão Ajuda do cabeçalho. Uma instalação que não define `SKELETON_BUNDLED_APPS` passa a tê-la ao reaplicar este `compose.yaml`; depois do `migrate`, ela é registrada e o job `system.default_apps` a ativa nas organizações. Quem define a variável mantém a própria lista e precisa acrescentar o nome. Para não instalar o Suporte, defina a variável sem `helpcenter` antes do primeiro `migrate` com ele. Para retirá-lo depois ([retirar o Suporte](#apps-first-party)), além de tirá-lo de `SKELETON_BUNDLED_APPS`, declare `SKELETON_BUNDLED_RETAINED=helpcenter` no arquivo de configuração da instância (`SKELETON_INSTANCE_ENV_FILE`; este `compose.yaml` não repassa essa variável a partir do `.env`), recrie os serviços e rode `docker compose exec web python manage.py sync_bundled_apps`. Só tirar o nome faz o `check_skeleton_schema` apontar `bundled_divergence`. Para escondê-lo numa instalação que já o tem, desligue a app na plataforma ou na organização.

**Endurecimento dos containers.** Os serviços `agent`, `web`, `worker` e `scheduler` herdam o bloco `x-hardened`: `read_only: true`, `cap_drop: ["ALL"]`, `security_opt: ["no-new-privileges:true"]` e um `tmpfs` de 512 MiB em `/tmp` (para uploads de pacotes e anexos e heartbeat do Gunicorn). Apenas volumes montados sem `:ro` e `/tmp` permitem escrita: ao usar `PROMETHEUS_MULTIPROC_DIR`, monte um volume para esse diretório; projetos derivados que escrevam em outros caminhos devem montar seus próprios volumes. Todos os comandos do Gunicorn (imagens e Compose) incluem `--no-control-socket`, pois a partir do Gunicorn 25.1 o socket padrão em `$HOME/.gunicorn/` falha sob raiz somente leitura; o projeto não utiliza `gunicornc`, e o agente controla o web pelo inicializador e pelos [arquivos de controle](#serviços-em-containers-sem-socket-docker). A senha do Redis chega pelo ambiente do container sem figurar no `command` renderizado (`docker compose config`), mantendo o `docker-entrypoint.sh` oficial que reduz privilégios para o usuário `redis`. A app de exemplo acompanha a imagem por padrão; para excluí-la, construa com `docker build --build-arg INCLUDE_EXAMPLES=false .`, mantendo apenas `__init__.py` em `examples/`.

**Proxy HTTPS e IP do cliente.** Posicione um proxy HTTPS na frente do processo web. Se o proxy termina TLS, habilite `DJANGO_TRUST_PROXY=true` apenas se ele remover ou substituir qualquer `X-Forwarded-Proto` vindo do cliente — nunca confie em cabeçalhos públicos. Defina `DJANGO_ALLOWED_HOSTS` e `DJANGO_CSRF_TRUSTED_ORIGINS` com hosts e origens exatos. Essas chaves (incluindo `DJANGO_TRUST_PROXY`, falso por padrão) fazem parte da configuração da instância (definidas no setup, em `/platform/instance/` ou sobrescritas em `.env.instance`; o `compose.yaml` não as fixa). Para o setup atrás do proxy, defina `SKELETON_SETUP_TRUST_PROXY=true` no `web` (padrão `false` no `compose.yaml`), com as mesmas ressalvas ([setup](#primeira-instalação-pelo-setup-146)). Nunca configure CORS ou domínios de cookie com curinga. Para SSO em container, monte o JSON privado em modo somente leitura e injete `SSO_PROVIDER_CONFIG_PATH` e as referências de ambiente; o Compose base não provisiona IdP de produção.

O rate limiting por IP depende da declaração explícita da topologia: configure `DJANGO_TRUSTED_PROXY_COUNT` (quantidade de proxies confiáveis no `X-Forwarded-For`) **ou** `DJANGO_TRUSTED_CLIENT_IP_HEADER` (como `X-Real-IP` sobrescrito pelo proxy), nunca ambos. Ambos exigem `DJANGO_TRUST_PROXY=true`; com os padrões (`0` e sem header), cabeçalhos forjados são ignorados e usa-se `REMOTE_ADDR`. Bloqueie acesso direto ao backend ao confiar no proxy e sanitize cabeçalhos recebidos do cliente; confiar no protocolo TLS não habilita automaticamente confiança no IP, evitando que clientes diferentes compartilhem o mesmo balde de rate limit em login e redefinição de senha.

### Content-Security-Policy

Toda resposta do web e do setup inclui o cabeçalho `Content-Security-Policy` baseado em `SKELETON_CSP` (`skeleton/conf/base.py`):
- `default-src`, `script-src`, `font-src`, `connect-src` e `base-uri`: apenas `'self'`;
- `style-src`: `'self'` mais um nonce único por resposta, utilizado exclusivamente pela paleta de cores da organização;
- `img-src`: `'self' data:` (necessário para o QR code do TOTP);
- `object-src 'none'` e `frame-ancestors 'none'`.

A política não admite `'unsafe-inline'` nem `'unsafe-eval'`. Também omite `form-action` propositalmente: o login SSO inicia por um POST local que redireciona para o provedor de identidade, e o Chromium aplica `form-action` ao destino do redirecionamento. Downloads de anexos mantêm sua própria política (`sandbox`), preservada pelo middleware.

Templates do núcleo e das apps não usam `<script>` inline, atributo `style=` nem handlers `on*=`: scripts e estilos vêm de arquivos estáticos, dados trafegam via `json_script` e cores dinâmicas usam `data-swatch` processado por `site.js`. Templates de e-mail não passam pelo navegador e podem manter estilos inline.

Para liberar uma origem extra, estenda a política no overlay de settings em vez de substituí-la integralmente:

```python
from skeleton.conf.base import SKELETON_CSP

SECURE_CSP = {**SKELETON_CSP, "img-src": [*SKELETON_CSP["img-src"], "https://cdn.example.com"]}
```

Para ajustes pontuais em uma view, use `django.views.decorators.csp.csp_override` (ou `csp_report_only_override` para testar antes). Ao adicionar uma nova origem, teste primeiro com `SECURE_CSP_REPORT_ONLY` e verifique o console do navegador nas telas afetadas.

**Scripts injetados por proxy ou CDN.** Proxies e CDNs podem injetar scripts no HTML em trânsito, que a CSP bloqueia por não pertencerem a `'self'`. Um exemplo comum é o Web Analytics automático da Cloudflare (injetando `https://static.cloudflareinsights.com/beacon.min.js`), assim como Rocket Loader e ofuscação de e-mail. A recomendação padrão é desativar essas injeções no painel do proxy. Caso o operador opte deliberadamente por manter a métrica do proxy — ciente de que qualquer script de terceiros executa com acesso integral à página, inclusive em telas autenticadas —, estenda a CSP no overlay de settings (a política padrão do núcleo permanece restrita a `'self'`):

```python
from skeleton.conf.base import SKELETON_CSP

SECURE_CSP = {
    **SKELETON_CSP,
    "script-src": [*SKELETON_CSP["script-src"], "https://static.cloudflareinsights.com"],
    "connect-src": [*SKELETON_CSP["connect-src"], "https://cloudflareinsights.com"],
}
```

`script-src` autoriza o carregamento do beacon, e `connect-src` libera o envio direto à Cloudflare (em domínios atrás do proxy dela, o envio geralmente vai para `/cdn-cgi/rum` no próprio domínio, já coberto por `'self'`). Como o script injetado é externo e não inline, não requer nonce nem `'unsafe-inline'`. Estender a política exige um `config/` próprio: instâncias que rodam o pacote de release oficial sem settings personalizados devem simplesmente desativar a injeção no proxy.

### Workers e threads do web (#1169)

As imagens partem o Gunicorn com `gunicorn -c python:skeleton.conf.gunicorn`, que lê as variáveis abaixo. O launcher do Compose (e do sandbox) roda a release ativa, que pode ser anterior a esse arquivo, por exemplo durante uma atualização. Por isso, ele passa os mesmos valores como opções que todo Gunicorn entende: `--workers ${SKELETON_WEB_WORKERS:-3} --threads ${SKELETON_WEB_THREADS:-4}`.

| Variável | Padrão | Efeito |
|---|---|---|
| `SKELETON_WEB_WORKERS` | `3` | Processos do web (1 a 64). |
| `SKELETON_WEB_THREADS` | `4` | Threads por processo (1 a 64). Acima de `1`, o worker é `gthread`; com `1`, `sync`. |

Com threads, uma requisição que espera (banco, cache, uma página lenta) não prende o processo inteiro, e arquivos estáticos e páginas rápidas não ficam na fila atrás dela. O núcleo é seguro para threads: o estado da requisição, do tenant e do tempo de cada etapa vive em `ContextVar`, o Django abre uma conexão por thread, e os caches por processo só trocam um valor inteiro.

As duas variáveis vêm só do ambiente, nunca do catálogo da instância, porque o Gunicorn parte antes de ler a configuração da instância. No Compose, defina-as no `.env` do projeto, e o serviço `web` as repassa ao comando e ao container. Com um valor inválido, o Gunicorn não parte. Nas imagens, a mensagem nomeia a variável; no Compose, o `skeleton.W061` também a aponta. Uma opção na linha de comando continua valendo sobre o arquivo.

**Conexões.** Cada thread é uma conexão com o banco. Por nó, o web usa `workers × threads`, o worker de jobs usa duas (uma para os jobs e uma que só escuta o aviso de job enfileirado, [#1223](https://github.com/alaorneto/skeleton/issues/1223)) e o agendador usa uma; o agente usa mais uma. Sem pooler, `nós × (workers × threads + 3) + 1` precisa caber em `max_connections` menos as reservadas ao superusuário. O check `skeleton.W061` (`check --database default`) avisa quando a conta de um nó já não cabe, e também quando uma das variáveis é inválida. Acima disso, reduza threads ou workers, aumente `max_connections` ou ponha o PgBouncer na frente da role runtime ([failover e pooler](#provisionamento-postgresql)).

**Onde está o tempo de uma página lenta.** Compare três números da mesma página:

1. `duration_ms` do log `http.request`: o tempo dentro do Django, com `db_queries` e `db_ms`.
2. O tempo no proxy, por exemplo `request_time` do Nginx ou a duração no log de acesso do Traefik.
3. O tempo até o primeiro byte no navegador ("Aguardando resposta do servidor" na aba Rede).

Se o Django é rápido e o proxy mede bem mais, as requisições esperam na fila do Gunicorn: aumente as threads ou os workers. Se o proxy é rápido e o navegador mede bem mais, o tempo está na rede, no TLS ou no navegador. Se o próprio Django é lento, o cabeçalho [`Server-Timing`](#tempo-de-cada-etapa-da-requisição-1014) mostra as etapas, e `python tools/page_cost.py --email <pessoa> --path <página> --sql --profile 20` lista as instruções SQL e as funções mais caras. Os arquivos estáticos saem com nome com hash do manifesto, e o WhiteNoise os marca como `immutable` com validade de dez anos: o navegador não os pede de novo.


## Provisionamento PostgreSQL

**Pré-requisitos:** operador autorizado, banco novo vazio, cliente `psql` e DSN administrativo privado. O bootstrap prepara roles/schema, mas não cria o banco nem salva senhas. Não o trate como migração de uma instalação existente.

```sh
# ADMIN_DSN referencia banco recém-criado; segredo via pgpass/secret store.
psql "$ADMIN_DSN" -v ON_ERROR_STOP=1 -f deploy/postgres/bootstrap.sql
psql "$ADMIN_DSN"
```

A busca exige `pg_trgm` no schema `public` (#1360). Antes de atualizar uma instância existente, confira `SELECT extnamespace::regnamespace FROM pg_extension WHERE extname = 'pg_trgm'`. Se faltar, instale o pacote contrib da versão do servidor e execute o bloco `DO $trgm$` de `deploy/postgres/bootstrap.sql` como operador no banco da instância. Repita `manage.py migrate` e `manage.py check_skeleton_schema`. O owner só verifica a extensão. As migrations de índices GIN são transacionais e podem bloquear escritas durante a criação. Reserve uma janela de manutenção para tabelas grandes e confira espaço para os índices e WAL. A reversão remove os novos índices e preserva a extensão.

**Limites de espera, `search_path` e acesso ao banco (#318, #923).** O bootstrap revoga `CONNECT` e `TEMP` de `PUBLIC` no banco da instância, concedendo `CONNECT` explicitamente apenas a `skeleton_owner`, `skeleton_runtime` e `skeleton_agent`, fixa `pg_temp` por último no `search_path` das três roles e define, para `skeleton_runtime` e `skeleton_agent`, `lock_timeout = '10s'` (um comando que espera um bloqueio por mais que isso falha com SQLSTATE `55P03`) e `idle_in_transaction_session_timeout = '60s'` (a sessão ociosa dentro de uma transação aberta é encerrada). Uma transação parada segurando, por exemplo, o bloqueio da organização deixa de bloquear sem prazo as demais mudanças daquela organização. `statement_timeout` não é definido, e `skeleton_owner` fica sem limites (migrations e restauração podem esperar). O erro chega ao Django como `OperationalError` e, numa request, vira 500 com rollback: nada fica gravado pela metade. Como o bootstrap só roda em banco novo, numa instalação existente o operador aplica, com a credencial administrativa no banco `<db>`, `REVOKE CONNECT, TEMP ON DATABASE <db> FROM PUBLIC;`, `GRANT CONNECT ON DATABASE <db> TO skeleton_owner, skeleton_runtime, skeleton_agent;`, `ALTER ROLE skeleton_owner SET search_path TO skeleton, public, pg_temp;`, `ALTER ROLE skeleton_runtime SET search_path TO skeleton, public, pg_temp;`, `ALTER ROLE skeleton_agent SET search_path TO skeleton_deploy, pg_temp;`, `ALTER ROLE skeleton_runtime SET lock_timeout = '10s';`, `ALTER ROLE skeleton_runtime SET idle_in_transaction_session_timeout = '60s';`, `ALTER ROLE skeleton_agent SET lock_timeout = '10s';` e `ALTER ROLE skeleton_agent SET idle_in_transaction_session_timeout = '60s';`, e reinicia web, worker, agendador e agente (valem para conexões novas). Para desfazer os timeouts: `ALTER ROLE skeleton_runtime RESET lock_timeout;` e o mesmo nos demais parâmetros.

No psql interativo, use `\password skeleton_owner` e `\password skeleton_runtime`; nunca senha na CLI/log/SQL versionado. Roles existentes também precisam ter atributos revisados pelo operador.

**Servidor de dados (#679).** Para tirar o PostgreSQL e o Redis dos nós de app, o `deploy/data-server/compose.yaml` sobe, num servidor à parte, **um projeto Compose por instância**: `docker compose -p <instância> --env-file /srv/data/<instância>.env -f deploy/data-server/compose.yaml up -d`, com as variáveis de `deploy/data-server/instance.env.example` (arquivo 0600, nunca versionado). Cada instância tem o próprio cluster PostgreSQL (a imagem `deploy/coolify/postgres.Dockerfile`, com o bootstrap revisado e `DATA_CLIENT_CIDR` validado antes de escrever as regras), o próprio Redis somente por TLS (`port 0`, `tls-port 6379` usando `DATA_TLS_DIR`, senha gravada em `redis.conf` 0600 fora da linha de comando, `--maxmemory` com `volatile-lru` para nunca despejar um marcador de antirreuso do TOTP; nos nós use `CACHE_URL=rediss://...` e opcionalmente `SKELETON_CACHE_SSL_CA_CERTS`) e, com o perfil `pooler`, um PgBouncer em modo transação só para a role runtime. O PgBouncer chega ao PostgreSQL pelo socket local de um volume que só ele divide e aplica aos próprios clientes a mesma regra do PostgreSQL: TLS obrigatório, SCRAM e só `DATA_CLIENT_CIDR` (`pgbouncer_hba.conf` gerado pelo entrypoint e `pgbouncer_userlist.txt` 0600 alimentado apenas com o verificador `SCRAM-SHA-256` lido de `pg_authid`, sem senha em texto claro nem no ambiente do container dele). Ele lê `server.crt` e `server.key` de `DATA_TLS_DIR` com o próprio usuário (uid 70): deixe a chave legível para ele. **Nunca ponha duas instâncias no mesmo cluster:** as roles do núcleo têm nome fixo e são globais no cluster, então as duas dividiriam a role runtime e a senha dela; `skeleton.W051` (com `check --database default`) avisa quando a role runtime pode conectar em outro banco do cluster. O PostgreSQL publica a porta só em `DATA_BIND_ADDRESS`, aceita as roles da instância só por TLS (`DATA_TLS_DIR` com `server.crt` e `server.key`) e só da rede dos nós (`DATA_CLIENT_CIDR`, que o entrypoint `deploy/data-server/postgres-entrypoint.sh` escreve no `pg_hba.conf`), com SCRAM; o init revoga o `CONNECT` público no banco `postgres` e define a senha de `skeleton_agent` quando `SKELETON_AGENT_DB_PASSWORD` está definida. Nos nós, use `sslmode=verify-full` na URL. O servidor de dados sozinho não é alta disponibilidade: réplica com failover e Redis com Sentinel atrás de um endereço estável ficam por conta do operador ([alta disponibilidade](high-availability.md)). O `compose.sandbox.yaml` continua com o próprio PostgreSQL e Redis.

**Failover e pooler (#676).** Para o PostgreSQL com réplica e failover, liste os nós na URL e peça o primário: `postgres://skeleton_runtime:...@db-a:5432,db-b:5432/skeleton?target_session_attrs=read-write`. A libpq tenta os hosts em ordem; o setup aceita a lista quando ao menos um responde (no bloco "Avançado"), e o agente monta `PGHOST`/`PGPORT`/`PGTARGETSESSIONATTRS` em listas para o `pg_dump` e o `pg_restore`. Vários hosts sem `target_session_attrs` geram `skeleton.W050` (a conexão poderia cair numa réplica somente leitura). Com muitos nós de app, ponha um PgBouncer em modo transação (`pool_mode = transaction`) na frente da role runtime e ligue `DATABASE_TRANSACTION_POOLER=true`: os settings deixam de enviar `options=-c search_path=...` na partida (o PgBouncer recusa o parâmetro) e desligam os cursores do lado do servidor; o `search_path` passa a vir do `ALTER ROLE skeleton_runtime SET search_path` do bootstrap, e `skeleton.E050` (com `check --database default`) reprova a role sem ele. O contexto de organização usa `set_config(..., true)`, local à transação, e por isso funciona com o pooler. A owner (migrations) e o agente conectam sempre direto no PostgreSQL. `DATABASE_CONN_MAX_AGE` (padrão 60) controla o reuso de conexões por processo; atrás do pooler, `0` é o usual. Conta de conexões sem pooler: nós × (workers × threads do Gunicorn + worker + scheduler) + agente ≤ `max_connections`; `skeleton.W061` avisa quando a de um nó não cabe ([workers e threads](#workers-e-threads-do-web-1169)).

| Role | Privilégios/finalidade |
|---|---|
| skeleton_owner | LOGIN, NOSUPERUSER/NOCREATEDB/NOCREATEROLE, BYPASSRLS; ownership/schema/migrations offline |
| skeleton_runtime | LOGIN, NOSUPERUSER/NOCREATEDB/NOCREATEROLE/NOBYPASSRLS; sem ownership/membership privilegiada/CREATE/TRIGGER/TRUNCATE |
| skeleton_audit_writer | NOLOGIN/NOBYPASSRLS; dona das funções SECURITY DEFINER e INSERT audit, não escrita de negócio |
| skeleton_agent | LOGIN/NOBYPASSRLS; só o schema `skeleton_deploy` (coordenação dos agentes de um cluster, #678): lê o primário e informa o estado do próprio nó. Sem `USAGE` em `skeleton`; o web nunca a recebe. Defina a senha com `\password skeleton_agent` só se houver seguidores |

O banco usa schema `skeleton` e `search_path` `skeleton,public` (ordem de busca de nomes SQL). `CREATE` público é revogado. A distribuição de privilégios é deliberadamente restrita:

- Owner é membro de `audit_writer` para transferir funções offline; runtime nunca é membro.
- A migration concede `CREATE` no schema a `audit_writer` **temporariamente**, transfere a propriedade da função e revoga o privilégio na mesma migration. Não faça grant permanente nem regrant manual antes de `migrate`.
- Funções de auditoria usam `search_path` `pg_catalog,skeleton`, referências qualificadas e não concedem `EXECUTE` ao público/runtime. A função separada de verificação de lifecycle global permite `EXECUTE` runtime somente sob o controle de plataforma descrito em [controle de acesso](access-control.md).
- Os grants vêm do inventário congelado em migrations: tabelas próprias recebem `SELECT/INSERT/UPDATE`; `AuditEvent` permite somente `SELECT` runtime. `DELETE` físico não é concedido.
- Tabelas técnicas recebem só a escrita necessária ao framework. Nenhum grant genérico autoriza automaticamente tabelas futuras.

O inventário técnico está congelado em `sk_system.0002_technical_privileges`: migrations/contenttypes/auth permissions/groups e configuração/tokens sociais são somente SELECT; sessões, endereços/confirmações de email, vínculos sociais e autenticadores recebem o DML de lifecycle necessário; django_admin_log recebe SELECT/INSERT. Sequências acompanham apenas as tabelas mutáveis. Novas tabelas técnicas exigem migration e revisão explícita; o schema check compara também privilégios efetivos herdados e grant options.

```sh
DJANGO_SETTINGS_MODULE=config.settings.migrate .venv/bin/python manage.py migrate
DJANGO_SETTINGS_MODULE=config.settings.migrate .venv/bin/python manage.py sync_table_catalog
# Ambiente abaixo contém somente DATABASE_URL runtime e requisitos production:
DJANGO_SETTINGS_MODULE=config.settings.production .venv/bin/python manage.py check_skeleton_schema
DJANGO_SETTINGS_MODULE=config.settings.production .venv/bin/python manage.py validate_provider_bindings --database default
DJANGO_SETTINGS_MODULE=config.settings.production .venv/bin/python manage.py check --deploy
```

`validate_provider_bindings` confere também os provedores do banco (#29): fingerprint recalculado, organização ativa, segredos decifráveis com as chaves atuais e papel padrão. Para migrar o JSON, rode `manage.py import_identity_providers --from-config <arquivo> --dry-run`, depois sem `--dry-run`, confira os avisos de transição do preflight e só então retire as entradas `oidc`/`saml` do arquivo ([provedores no banco](authentication-sso.md#provedores-no-banco-29)).

Env dos dois primeiros inclui MIGRATION_DATABASE_URL owner; ambiente web não inclui essa variável/credencial. Execute bootstrap offline com settings.migrate e segredo interativo. Migration owner é privilegiado por definição; check com owner não prova RLS runtime.

**Resultado esperado:** migrations e catálogo concluídos pelo owner; os três checks seguintes passam usando a conexão runtime. **Se falhar:** não inicie web nem troque o check para owner para obter sucesso. Corrija o provisionamento ou a infraestrutura indicada e repita a etapa pertinente; não conceda privilégios adicionais ao runtime.

RLS ENABLE/FORCE e policies exatas isolam tenants; ausência de GUC não vê linhas, Membership discovery tem exceção SELECT própria. Flags Django não bypassam RLS. Credencial runtime/SQL injection arbitrária pode chamar set_config; essa é a fronteira de confiança, não defesa contra invasor com DSN. Confira [access-control](access-control.md).

### Certificado do servidor de dados

O `server.crt` e a `server.key` de `DATA_TLS_DIR` protegem o PostgreSQL e o Redis entre o servidor de dados e os nós. **Uma instalação em um nó não precisa deles:** no `compose.standalone.yaml` o banco e o cache só existem na rede interna do projeto. Eles entram quando a instância [cresce](high-availability.md#roteiros).

O certificado vem de uma autoridade (CA) privada, criada por você. Não use o certificado público do site: ele não cobre o nome interno do servidor de dados e venceria a cada poucos meses.

```sh
# 1. A autoridade, uma vez. Faça numa máquina de confiança; a ca.key vai para o cofre e nunca para um servidor.
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
  -subj "/CN=CA dos dados" -addext "keyUsage=critical,keyCertSign,cRLSign" -keyout ca.key -out ca.crt

# 2. O certificado do servidor de dados, com o nome que os nós usam na URL.
NOME=dados.interno.example
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
  -subj "/CN=$NOME" -keyout server.key -out server.csr
printf '%s\n' "subjectAltName=DNS:$NOME" "basicConstraints=critical,CA:FALSE" \
  "keyUsage=critical,digitalSignature" "extendedKeyUsage=serverAuth" \
  "subjectKeyIdentifier=hash" "authorityKeyIdentifier=keyid" > server.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 825 \
  -extfile server.ext -out server.crt
chmod 0644 ca.crt
```

- **No servidor de dados:** ponha `server.crt` e `server.key` em `DATA_TLS_DIR`. Se os nós o alcançam por IP, troque `DNS:$NOME` por `IP:<endereço>`.
- **Em cada nó:** copie o `ca.crt` para o host e aponte `SKELETON_CA_FILE` para ele. O `compose.yaml` o monta, somente leitura, em `/etc/skeleton/ca.crt` no agente e nos serviços. Nas URLs do banco, use `?sslmode=verify-full&sslrootcert=/etc/skeleton/ca.crt`; em `CACHE_URL`, `?ssl_ca_certs=/etc/skeleton/ca.crt`.
- **Renovar o certificado:** repita o passo 2 com a mesma CA, troque os dois arquivos e recrie o PostgreSQL e o Redis (`docker compose -p <instância> … up -d --force-recreate postgres redis`), numa janela curta. Os nós não mudam. Anote o vencimento: `openssl x509 -enddate -noout -in server.crt`.
- **Trocar a CA:** ponha no `ca.crt` dos nós a CA nova junto da antiga, no mesmo arquivo, e recrie os serviços de cada nó. Depois emita o certificado pela nova e, por fim, retire a antiga.

*Resultado esperado:* `openssl verify -CAfile ca.crt server.crt` responde `OK` e os nós conectam com `verify-full`. *Se falhar:* `certificate verify failed` indica que o nó não recebeu a CA certa (confira `SKELETON_CA_FILE`), e uma recusa pelo nome indica que o host da URL não está no `subjectAltName`.

### Integrações externas das apps (#1200)

Apps que falam com provedores externos ([extensões](extending.md#integrações-externas-das-apps)) dependem de três ajustes da instância:

- **`APP_SECRET_ENCRYPTION_KEYS`**: lista de chaves Fernet (a primeira cifra, todas decifram) dos segredos que o administrador de cada organização ou o operador da plataforma (segredos da instância, #1208) grava para as apps e dos corpos dos webhooks que elas recebem. Gerada pelo setup com os demais keyrings, validada por `skeleton.E026`/`E027` e rotacionada por `manage.py rotate_encryption_keys --keyring APP_SECRET_ENCRYPTION_KEYS` ([manutenção](maintenance.md)). Com uma app instalada que declara segredos ou webhooks e a lista vazia, `check --deploy` falha com `skeleton.E066`. Uma instância configurada antes de um chaveiro existir não o tem: em **Configuração da instância** (`/platform/instance/`), a linha dele oferece **Gerar chave**, que cria a primeira chave no servidor, cifrada com a chave mestra e nunca exibida (#1544). O botão só existe para um chaveiro vazio, e o servidor recusa a troca de uma chave gravada, porque outra tornaria ilegível o que ela cifrou; no modo cluster e com a variável no ambiente, defina a chave lá. Para instalar a app que a exige, basta gravar a chave e conferir de novo: o agente lê a configuração gravada, e a versão que ele põe no ar já sobe com ela. Com a configuração única em vários nós, aplique antes em todos; e, para usar a chave sem instalar nada, reinicie a instância. Uma atualização nunca gera a chave sozinha: ela precisa entrar no backup da configuração, e isso é uma decisão de quem opera.
- **`SKELETON_OUTBOUND_HTTP_PORTS`** (padrão `[443]`): as portas que o cliente de saída aceita. Um host de `runtime.outbound_hosts` com outra porta é recusado em toda chamada, e `skeleton.E065` aponta a app na partida.
- **Webhooks recebidos e links públicos** (`/hooks/<org>/<app>/<código>/` e `/l/<org>/<token>/`) respondem sem sessão, também no endereço próprio da organização. Ajustes opcionais: `SKELETON_INBOUND_WEBHOOK_RATE_PER_MINUTE` (padrão 120, por webhook da organização e por endereço de origem), `SKELETON_INBOUND_WEBHOOK_BODY_HOURS` (padrão 72: depois disso o corpo cifrado é apagado) e `SKELETON_INBOUND_WEBHOOK_RETENTION_DAYS` (padrão 30: a linha que garante a idempotência pelo id do provedor). O email das apps segue o `EMAIL_URL` da instância; `SKELETON_APP_MAIL_RETENTION_DAYS` (padrão 30) limita quanto tempo a fila guarda o recibo da chave de idempotência. O proxy deve deixar passar em `/hooks/` corpos de até 256 KB ou, com uma app que recebe documentos (`max_body_bytes`), de até 10 MiB.

## Health, email e operação

`/health/live/` só vivacidade; `/health/ready/` usa SELECT 1 e uma gravação no cache, sem secrets/schema/grants. Somente esses paths exatos são atendidos antes de sessão/autenticação/contexto transacional; DB parado mantém live=200 e ready=503 JSON. O cache não reprova a prontidão (#675): sem Redis, `ready` responde 200 com `{"status": "ok", "degraded": ["cache"]}` e o evento `health.probe_degraded`, porque todas as réplicas dividem o mesmo Redis e tirá-las do balanceador derrubaria o site inteiro. Enquanto o Redis estiver fora, o login, o MFA e o provedor OIDC falham (o allauth guarda no cache o limite de tentativas, o antirreuso dos códigos TOTP e os códigos de autorização); quem já está logado continua navegando, porque as sessões ficam no banco. Host continua validado; outros paths não recebem bypass. Health não substitui check de infraestrutura ou teste de isolamento. Proteja interfaces de operação na rede/proxy.

Leia as respostas como sinais diferentes: `live=200` significa que o processo responde; `ready=200` significa que o banco respondeu ao probe (e o cache, sem `degraded`). Nenhuma delas prova isolamento entre organizações, SMTP, login ou versão correta do código. Para releases gerenciados, confira também `/health/release/` e os checks descritos abaixo.

O email é configurado por `EMAIL_URL` e vira `MAILERS["default"]` do Django 6.1 ([#127](https://github.com/alaorneto/skeleton/issues/127)); o núcleo não define mais as settings `EMAIL_*` por conexão, que o 6.1 deprecou. O conversor (`skeleton/conf/mailers.py`) usa o parser do django-environ e aceita:

| `EMAIL_URL` | Backend e opções |
|---|---|
| `smtp://usuário:senha@host:porta` | SMTP, sem TLS |
| `smtp+tls://...` ou `smtps://...` | SMTP com STARTTLS (`use_tls`) |
| `smtp+ssl://...` | SMTP sobre SSL (`use_ssl`) |
| `consolemail://` | Console (só desenvolvimento: imprime links privados) |
| `filemail:///caminho` | Arquivos no diretório indicado |
| `memorymail://` e `dummymail://` | Memória e descarte (testes) |

No SMTP, a query aceita `timeout` (segundos, inteiro positivo), `ssl_keyfile` e `ssl_certfile`. Esquema desconhecido, parâmetro desconhecido, SMTP sem host e `filemail://` sem caminho são recusados com `ImproperlyConfigured` na partida, em vez de ignorados. Usuário e senha com caracteres especiais vão codificados na URL (`%40` para `@`). A senha fica só no ambiente (ou no SQLite cifrado da instância) e sai redigida no relatório de erro do Django, porque a chave `password` de `MAILERS` é filtrada. Produção continua recusando qualquer backend que não seja SMTP.

O SMTP tem prazo padrão de 30 s por operação (`EMAIL_TIMEOUT`, em segundos, no ambiente, ou `?timeout=` na URL): um servidor mudo nunca prende o job de email do worker (#297). `EMAIL_TIMEOUT` continua sendo uma variável de ambiente, não uma setting: o valor entra nas `OPTIONS` do SMTP.

Projetos derivados não podem misturar as settings antigas (`EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_TIMEOUT`, `EMAIL_SSL_KEYFILE`, `EMAIL_SSL_CERTFILE`, `EMAIL_FILE_PATH`) com `MAILERS`: o Django recusa a mistura. Para migrar um overlay, apague essas settings e use `EMAIL_URL`, ou redefina `MAILERS` inteiro. `DEFAULT_FROM_EMAIL`, `SERVER_EMAIL` e `EMAIL_SUBJECT_PREFIX` não mudam.

Redis compartilhado é necessário a rate limits entre workers; configure autenticação e rede privada. O probe usa REDISCLI_AUTH com expansão de ambiente, não senha literal/argv. SMTP entrega após commit de mensagens já materializadas e pré-validadas. Falha real é registrada por classe/UUID sem segredo e não vira 500 enganoso após dados confirmados: API recebe `X-Email-Delivery: failed`, HTML recebe aviso, e permanece um caminho explícito de reenvio. Convite reenviado revoga o antigo por tombstone e emite UUID/token novos na mesma transação, com revisão obrigatória; convite consumido não pode ser reenviado. Não há retry/outbox nem promessa de entrega distribuída/transacional. Isso vale para emails com token (allauth e convites). Os emails de **notificação** são outra coisa: saem por job (`notifications.email`), com retentativa e estado em `NotificationDelivery`, e por isso exigem um worker (`manage.py run_worker`) e o agendador de jobs periódicos rodando; sem worker, ficam na fila. `SKELETON_DEFAULT_LANGUAGE` (padrão `pt-br`) e `SKELETON_DEFAULT_TIMEZONE` (padrão `UTC`) ficam no catálogo da instância e valem para quem não escolheu um idioma ou fuso no perfil, nem tem um padrão na organização ([#170](https://github.com/alaorneto/skeleton/issues/170)). O setup grava o fuso escolhido na etapa "Instância" (`America/Sao_Paulo` já vem selecionado, #467); numa instância já instalada com `UTC`, ajuste com `manage.py instance set default_timezone America/Sao_Paulo` ou em `/platform/instance/` e reinicie. A exportação CSV ([exportação e importação](data-transfer.md)) roda no worker e respeita `SKELETON_EXPORT_MAX_ROWS` (padrão 100.000), `SKELETON_IMPORT_MAX_ROWS` (padrão 10.000) e `SKELETON_TRANSFER_RETENTION_DAYS` (padrão 7), todos no catálogo da instância. Defina `SKELETON_PUBLIC_URL` (a origem pública, como `https://app.example.com`) para que os links desses emails sejam absolutos. Sem uma origem válida (esquema e host, sem caminho), o `check --deploy` avisa com `skeleton.W035` (#279). A mesma origem vale para os convites emitidos sem requisição (por um job ou comando): sem ela, o convite é recusado com um erro que cita `SKELETON_PUBLIC_URL` ([#169](https://github.com/alaorneto/skeleton/issues/169)). Veja [notificações](notifications.md#email-imediato). Com a [cobrança](billing.md#provedores-de-pagamento) ligada, configure no painel de cada provedor o webhook `https://<origem pública>/billing/webhooks/<provedor>/<sysid da conta>/` (o endereço aparece na administração da plataforma), defina `BILLING_ENCRYPTION_KEYS` e mantenha o proxy encaminhando o corpo intacto: a assinatura é conferida sobre os bytes recebidos. Ainda com a cobrança ligada, os prazos de inadimplência (`SKELETON_BILLING_GRACE_DAYS`, `_SUSPEND_AFTER_DAYS`, `_CANCEL_AFTER_DAYS`, `_RETRY_SCHEDULE_DAYS` e `_PENDING_PAYMENT_HOLD_DAYS`) ficam no catálogo da instância, e o `billing.cycle` precisa do worker e do agendador. O **web push** é opcional: gere a chave VAPID com `manage.py generate_vapid_keys /caminho/privado/vapid.pem` (arquivo novo, 0600, fora do repositório e do diretório estático; o comando imprime a chave pública) e defina `WEBPUSH_VAPID_PRIVATE_KEY_FILE`, `WEBPUSH_VAPID_SUBJECT` (`mailto:` ou `https:`) e, se preciso, `WEBPUSH_ALLOWED_HOSTS`. As assinaturas exigem `INTEGRATION_ENCRYPTION_KEYS`. Trocar a chave VAPID invalida as assinaturas existentes, e cada pessoa precisa ativar o push de novo. Sem a chave, a seção de push não aparece e `/sw.js` responde 404. Os [locais de armazenamento da plataforma](files.md#locais-de-armazenamento-da-plataforma) exigem `FILES_STORAGE_ENCRYPTION_KEYS` (chaves Fernet, no catálogo da instância; a primeira cifra) para guardar a credencial de cada bucket; um local de diretório (`SKELETON_FILES_LOCATIONS_ROOT`) só é aceito nos perfis de desenvolvimento e teste. Uma instância central ([API de gestão](platform-api.md)) exige `REMOTE_INSTANCE_ENCRYPTION_KEYS` (chaves Fernet, no catálogo da instância) para guardar os tokens das conexões remotas; os números de gestão ([API de gestão](platform-api.md#resumo-e-métricas-skeletoninsights)) só são coletados com `SKELETON_INSIGHTS_ENABLED`; `SKELETON_INSIGHTS_RETENTION_DAYS` (padrão 800, mínimo 400) controla a retenção das métricas diárias, e os jobs `insights.*` precisam do worker e do agendador.

Os logs da aplicação e do Django usam `SecurityJSONFormatter`, com um evento de conclusão `http.request` após resultado transacional/callbacks e UUID gerado pelo servidor, sem URL/body/cookies. Desde #1014 ele traz também `route` (o padrão da rota, o mesmo rótulo da métrica de requests, nunca o caminho), `duration_ms`, `db_queries` e `db_ms` ([tempo de cada etapa](#tempo-de-cada-etapa-da-requisição-1014)). Outcomes distinguem success, validation_error, conflict, access_denied, not_found e server_error; falha de entrega preserva o status de persistência e registra reason_code. status_code do Django é mapeado para status; error_class e target_sysid são seguros, sem mensagem/traceback bruto. Registros com exceção trazem `error_stack`: até 25 posições `arquivo:linha:função`, da mais externa para a mais interna, sem mensagem, código-fonte ou variáveis locais. Um readiness com falha registra `health.probe_failed` com `reason_code` `database_unavailable` ou `cache_unavailable`; a resposta HTTP continua sendo só 503. O agente de deployment escreve no stderr uma linha JSON `agent.internal_error`, no mesmo formato, antes de responder `agent_internal_error`; a thread que executa ou recupera uma operação faz o mesmo para qualquer exceção que não seja um código conhecido (#244). O comando Gunicorn da imagem não habilita access log bruto. Proxy, ingress, APM e capturas de HTTP também precisam redigir caminhos/query de convite, reset e callbacks (as integrações do núcleo com Prometheus, OpenTelemetry e Sentry já não enviam caminhos, ver [Observabilidade](#observabilidade-87)); não acrescente `--access-logfile -` sem formatter seguro. O backend de email console é somente desenvolvimento e imprime links privados por definição.

**Marca e tema da instância:** o nome do produto, as imagens e o tema ficam no PostgreSQL e valem em até 5 s em todos os processos, sem reinício ([aparência](appearance.md)). Um tema cujo CSS personalizado esconda a interface não tranca o administrador (as páginas de `/platform/appearance/` carregam o tema sem o CSS livre), e no servidor há a saída de emergência: `python manage.py appearance show` mostra a marca (nunca as chaves das imagens) e `python manage.py appearance reset-theme` volta ao tema do núcleo, auditado com o motivo `appearance.reset_theme`. `/brand/` é público e cacheável (`/brand/theme.css?v=<versão>` é imutável); se o proxy tiver cache próprio, não cacheie `/brand/theme.css` sem o `?v=` por mais de 5 minutos. Um tema empacotado (`.zip`, [pacote de tema](appearance.md#pacote-de-tema)) entra na implantação automatizada com `python manage.py appearance install-package <arquivo>`: idempotente (o mesmo pacote não grava nada, uma versão maior atualiza) e nunca ativa o tema; ative-o uma vez pela tela. Um tema trazido por uma app sai do catálogo quando a app é desinstalada; se era o ativo, vale o tema do núcleo até outro ser ativado. A limpeza das imagens substituídas e dos arquivos de pacotes removidos (`appearance.orphans`) depende do worker e do agendador.

**Query string da busca no proxy:** a página de busca da organização envia o termo por `POST`, mas a rota REST `GET /api/v1/o/<org>/search/?q=…` o leva na query string ([privacidade](privacy.md#termo-da-busca-global)). O núcleo não registra a query string de rota alguma; configure o log de acesso do proxy para também não registrá-la nessa rota (no Nginx, um `log_format` que use `$uri` em vez de `$request` para esse `location`; em outro proxy, a opção equivalente que omite a query string).

**Limite de corpo no proxy:** configure no proxy um limite de corpo (`client_max_body_size` no Nginx, ou equivalente) próximo de `SKELETON_UPLOAD_MAX_BYTES` em todas as rotas e igual ou maior que `SKELETON_PACKAGE_MAX_BYTES` só em `/platform/updates/upload/`. O Django já interrompe o corpo multipart no limite (#242); o proxy evita que o corpo chegue ao processo.

**Antivírus de anexos (opcional):** rode um `clamd` numa rede privada (por exemplo, a imagem `clamav/clamav` com a porta 3310 sem publicação externa), defina `SKELETON_FILES_SCANNER=clamav` e `SKELETON_FILES_CLAMAV_ADDRESS=tcp://clamav:3310` e mantenha o worker de jobs rodando: sem ele, os anexos ficam `pending` e não podem ser baixados. Ajuste `StreamMaxLength` do `clamd` para pelo menos `SKELETON_UPLOAD_MAX_BYTES`, senão o `clamd` responde erro e o anexo fica pendente. A cota de armazenamento e a limpeza de órfãos também dependem do worker. Veja [arquivos e anexos](files.md#antivírus).

**Imagens do texto formatado:** usam o mesmo limite de envio, cota, local e antivírus dos anexos. `SKELETON_INLINE_IMAGE_MAX_PIXELS` (padrão 40 milhões) recusa imagens com mais pixels, contra bomba de descompressão, e `SKELETON_INLINE_IMAGE_DRAFT_HOURS` (padrão 24) é o prazo das imagens enviadas antes de o registro ser salvo, excluídas depois pelo job `files.orphans`. O editor reduz as imagens no navegador antes de enviá-las ([#1375](https://github.com/alaorneto/skeleton/issues/1375)): `SKELETON_MARKDOWN_IMAGE_MAX_SIDE` (padrão 2048) é o maior lado em pixels e `SKELETON_MARKDOWN_IMAGE_TARGET_BYTES` (padrão 1.500.000) o tamanho a que o arquivo deve chegar; `0` em qualquer um desliga a redução. São só a meta do navegador: o servidor continua aplicando os próprios limites a tudo o que chega. Veja [imagens do texto formatado](files.md#imagens-do-texto-formatado).

Backups PostgreSQL devem incluir entidades, audit e estado de migrations; proteja DSNs e chaves Fernet separadamente. Teste restore em DB vazio com mesmas versões/apps, check de schema e contagens/IDs. Backups de Authenticator exigem chaves antigas; não exclua chave só porque runtime novo deixou de usá-la. Banco/audit não é WORM contra DBA. Nunca use purge/flush/TRUNCATE no runtime protegido.

## Observabilidade (#87)

Métricas, traces e relatórios de erro são **extras opcionais**, todos desligados por padrão. Sem o setting de cada um, o processo não importa a biblioteca correspondente (`prometheus_client`, `opentelemetry`, `sentry_sdk`). Instale só o que for usar, na mesma imagem e com hashes: `pip install "django-skeleton[metrics]"`, `[otel]` ou `[sentry]`. As faixas ficam em `pyproject.toml`, e as versões travadas e auditadas por `pip-audit` estão em `requirements-dev.txt`. Um setting definido sem o extra instalado gera o aviso `skeleton.W030` e não liga nada.

Nenhum dos três envia dado de negócio. Rótulos e atributos não carregam sysid de organização ou de pessoa, slug, email, nome, corpo, cookie, cabeçalho de autenticação nem parâmetro SQL. O que cada um envia está descrito abaixo.

### Métricas Prometheus (#175)

Defina `SKELETON_METRICS_TOKEN` (setting sensível da instância, cifrado no SQLite; ao menos 32 caracteres sem espaços, senão `skeleton.E030`). Gere um com `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Sem o token, `/metrics` não existe (404). Com ele:

- `/metrics` responde antes de sessão, autenticação e contexto de tenant, só a `GET`/`HEAD`, e só com `Authorization: Bearer <token>`. O token é comparado em tempo constante (SHA-256 dos dois lados e `hmac.compare_digest`). Token errado ou ausente responde 401 sem corpo, com `WWW-Authenticate: Bearer`, e registra `metrics.denied`. O host continua validado por `ALLOWED_HOSTS`.
- Restrinja o caminho também na rede ou no proxy: o token é um segundo fator, não o único.

Configuração do Prometheus:

```yaml
scrape_configs:
  - job_name: skeleton
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/skeleton-metrics-token
    static_configs:
      - targets: ["app.internal:8000"]
```

| Métrica | Rótulos | Origem |
|---|---|---|
| `skeleton_http_request_duration_seconds` (histograma) | `method`, `route`, `status` | Cada request, medido pelo middleware. `route` é o **padrão** resolvido (`<org:organization_id>tables/<str:table_key>/`: desde #479 as rotas web de organização usam o conversor `org`, antes `o/<uuid:organization_id>/…`), nunca o caminho; sem rota, `unresolved`; os probes usam `health/live/` e `health/ready/` |
| `skeleton_jobs` | `job_type`, `state` | Jobs por tipo registrado e estado; tipo não registrado entra como `other` |
| `skeleton_delivery_jobs` | `channel` (`webhook`, `email`, `push`), `state` | Jobs de entrega de webhook e de notificação |
| `skeleton_jobs_due`, `skeleton_jobs_oldest_due_lag_seconds`, `skeleton_jobs_dead` | — | `queue_health()`, o mesmo de `check_jobs` e de `/platform/jobs/` |
| `skeleton_job_workers` | `state` (`live`, `stale`) | Heartbeats dos workers |
| `skeleton_queue_metrics_up` | — | 1 quando a coleta leu a fila; 0 quando o banco falhou (o resto da coleta continua) |
| `skeleton_flow_instances` | `flow_key`, `status` | Instâncias de fluxo por fluxo registrado e estado, somadas em todas as organizações; chaves fora do registro em código entram como `other` (#420, #914) |
| `skeleton_flow_tasks_open`, `skeleton_flow_tasks_overdue` | `flow_key` | Tarefas de fluxo abertas e as abertas com prazo vencido (`other` para chaves fora do registro) |
| `skeleton_flow_failed_service_steps` | `flow_key` | Etapas automáticas (de serviço) com falha, à espera de repetição ou cancelamento |
| `skeleton_flow_metrics_up` | — | 1 quando havia snapshot pré-calculado das tabelas de fluxo no cache compartilhado; 0 quando ausente ou indisponível (o resto da coleta continua) |

As métricas da fila são calculadas **na coleta** e cada processo reutiliza o resultado por `SKELETON_METRICS_QUEUE_TTL_S` segundos (padrão 15; serializado por lock por processo, sem guardar falhas, #275, #914), por consultas agregadas de leitura num `system_context` sem organização (as tabelas de jobs são globais). O worker não mantém contadores. Requisições `HEAD /metrics` respondem sem disparar coletores (#914). Cada coleta `GET` faz apenas as consultas agregadas constantes sobre `Job` e `WorkerHeartbeat`; um intervalo de 15 a 60 s basta. Veja [jobs](jobs.md#métricas-da-fila).

**Gunicorn com vários workers (modo multiprocess).** Cada processo tem o próprio histograma de requests. Para somá-los, defina `PROMETHEUS_MULTIPROC_DIR` com um diretório privado e vazio, gravável pelo usuário do web, **antes** de o gunicorn iniciar, e esvazie-o a cada início do serviço:

```sh
export PROMETHEUS_MULTIPROC_DIR=/run/skeleton-metrics
rm -rf "$PROMETHEUS_MULTIPROC_DIR" && install -d -m 0700 -o skeleton "$PROMETHEUS_MULTIPROC_DIR"
gunicorn -c python:skeleton.conf.gunicorn config.wsgi:application --timeout 120 --no-control-socket
```

O check de deploy `skeleton.W034` avisa quando as métricas estão ligadas fora de `DEBUG` sem a variável, e `skeleton.E034` reprova uma variável que não aponta para um diretório gravável; com um processo só atendendo o site, silencie o aviso com `SILENCED_SYSTEM_CHECKS = ["skeleton.W034"]` (#275). Com a variável, a coleta lê os arquivos de todos os processos (`MultiProcessCollector`) e as métricas da fila continuam vindo do banco. Só há histogramas por processo, sem gauges, então não é preciso o hook `child_exit`. Sem a variável, cada scrape vê apenas o processo que o atendeu. Nos containers, use um diretório sob o `tmpfs` de `/tmp`, que começa vazio a cada partida do container. O worker de jobs não expõe métricas.

As métricas de fluxo são calculadas **fora do scrape** pelos jobs periódicos `observability.flow_snapshot_org` (um por organização ativa, a cada 5 minutos, no `system_context` da organização) e `observability.flow_snapshot` (global, soma os totais no cache compartilhado), e lidas em O(1) sem consultas SQL durante o `GET /metrics` (#914). O único rótulo é a chave de fluxo declarada em código (`skeleton.flows.registry`); chaves desconhecidas ou autoradas por organizações são agrupadas em `other`. As falhas de etapas automáticas são lidas do banco, não contadas no worker.

Fora do escopo: dashboards, alertas e métricas por organização.

### Tempo de cada etapa da requisição (#1014)

Sem extra nem coletor, cada `http.request` registra quanto a requisição levou e quanto disso foi SQL:

| Campo | Conteúdo |
|---|---|
| `route` | Padrão da rota resolvida, o mesmo rótulo de `skeleton_http_request_duration_seconds` (`unresolved` sem rota, `health/live/` e `health/ready/` nas sondas) |
| `duration_ms` | Da entrada no `RequestCompletionMiddleware` à saída dele, em milissegundos inteiros |
| `db_queries`, `db_ms` | Quantidade de statements SQL da requisição e a soma do tempo deles (o `BEGIN` e o `COMMIT` da transação não passam por `execute` e ficam de fora); o texto e os parâmetros nunca são guardados |

Para ver a divisão por etapa no navegador, ligue o cabeçalho [`Server-Timing`](https://www.w3.org/TR/server-timing/) com `SKELETON_SERVER_TIMING` (setting do catálogo da instância, grupo Observabilidade; vale na partida):

| Valor | Quem recebe |
|---|---|
| `off` (padrão) | Ninguém; o middleware se remove |
| `platform_admins` | Só requisições do administrador da plataforma, nas páginas e na API |
| `everyone` | Todos, apenas com `DEBUG`. Fora dele o `skeleton.E053` reprova e o cabeçalho continua indo só ao administrador da plataforma |

O cabeçalho mostra tempo que o cliente não veria de outra forma: a duração e a quantidade de SQL podem distinguir um registro inexistente de um não autorizado, que o núcleo responde da mesma forma. Por isso ele fica desligado por padrão e nunca aberto a todos em produção. O valor tem só durações e a contagem de statements, por exemplo `pre;dur=12.3, view;dur=80.1, db;dur=41.0;desc="23 queries", post;dur=3.2, total;dur=95.6`:

- `pre`: middlewares antes do handler (sessão, autenticação, site da organização, contexto de tenant, MFA);
- `view`: o handler, marcado por `skeleton.common.request_timing.ViewTimingMiddleware`, o último de `MIDDLEWARE`: resolução da URL, `process_view`, a view e a renderização de `TemplateResponse`. Um middleware que o projeto derivado puser depois dele entra nesta etapa;
- `post`: do handler de volta (middlewares de resposta, commit da transação do tenant e callbacks `on_commit`);
- `db`: todos os statements SQL da requisição, sobrepostos às etapas acima;
- `total`: até `ServerTimingMiddleware`, logo abaixo de `RequestCompletionMiddleware`.

Uma resposta dada por um middleware antes do handler (manutenção, host de organização recusado, sondas, redirecionamento de MFA) traz só `db` e `total`. O corpo de uma resposta em streaming (`FileResponse`, exportações) é enviado depois que a medição termina. O cabeçalho só sai para quem já foi autenticado durante a requisição: a decisão nunca carrega sessão nem pessoa depois que o contexto do tenant fechou.

### Orçamento de tempo das páginas (#1170)

`SKELETON_REQUEST_BUDGET_MS` é o tempo que uma página pode levar no servidor, em milissegundos: padrão `300`, de `50` a `60000`. É uma setting do catálogo da instância, no grupo Observabilidade, e vale na partida. Um valor inválido é reprovado por `skeleton.E062`, e enquanto isso vale o padrão.

Uma página acima do orçamento deixa duas marcas. *Página* é um `GET` ou `HEAD` respondido com HTML que não é uma região adiada; regiões, rotas de status, API, arquivos e `POST` ficam de fora ([orçamento de tempo das páginas](ui-design.md#orçamento-de-tempo-das-páginas)).

- **Log:** uma linha `http.slow_request`, logo depois do `http.request` da mesma requisição, com `route`, `status`, `duration_ms`, `budget_ms`, `db_queries` e `db_ms`. Só usa os campos estruturados permitidos; a pessoa e a organização aparecem apenas como nos outros eventos.
- **Métrica:** com as [métricas](#métricas-prometheus-175) ligadas, `skeleton_http_slow_requests_total{route}` conta as páginas lentas por padrão de rota, sem rótulo de pessoa ou organização. No modo multiprocess, a soma vem dos arquivos de `PROMETHEUS_MULTIPROC_DIR`, como o histograma.

As páginas lentas de uma rota indicam onde aplicar uma [região adiada](ui-design.md#regiões-adiadas). Para achar o tempo, use o roteiro abaixo e o de [workers e threads](#workers-e-threads-do-web-1169).

Roteiro para uma página lenta: na aba Network do DevTools, veja em **Timing** se o tempo está em "Waiting for server response" (TTFB). Se estiver, a divisão de `Server-Timing` diz se é banco (`db` alto, ou `desc` com muitas consultas: N+1), código e template (`view` alto com `db` baixo) ou middlewares (`pre`). Para o detalhe de cada consulta, use o [tracing](#tracing-opentelemetry-176); para a tendência por rota, as [métricas](#métricas-prometheus-175) ou os campos `route` e `duration_ms` dos logs. Se o TTFB for baixo, a demora está na rede, no proxy ou nos assets, fora do Django.

### Tracing OpenTelemetry (#176)

Instale o extra `[otel]` (SDK, exportador OTLP/HTTP e as instrumentações oficiais de Django e psycopg) e configure-o pelas variáveis padrão do OpenTelemetry, no ambiente do web e do worker. O tracing liga quando há um endpoint e não há `OTEL_SDK_DISABLED=true`:

| Variável | Uso |
|---|---|
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` ou `OTEL_EXPORTER_OTLP_ENDPOINT` | Coletor OTLP/HTTP (`http://collector:4318`); sem nenhuma das duas, o tracing fica desligado |
| `OTEL_SERVICE_NAME` | Nome do serviço; padrão `skeleton`. Use nomes diferentes para web e worker |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | Amostragem, por exemplo `parentbased_traceidratio` e `0.1` |
| `OTEL_EXPORTER_OTLP_HEADERS` | Cabeçalhos do coletor. Podem conter credencial: entregue por secret do ambiente, nunca no repositório |
| `OTEL_PYTHON_DJANGO_EXCLUDED_URLS` | Rotas sem span; padrão ancorado para `/health/live/`, `/health/ready/` e `/metrics` (mantendo `/api/v1/platform/metrics/` rastreado, #914) |
| `OTEL_RESOURCE_ATTRIBUTES` | Atributos do recurso, como `deployment.environment=prod` |

Essas variáveis são lidas pelo SDK direto do ambiente, por isso não fazem parte do catálogo da instância. O núcleo instala a instrumentação em `AppConfig.ready()`, antes de o handler WSGI carregar os middlewares. Com `gunicorn --preload`, o `BatchSpanProcessor` é recriado em cada worker depois do fork.

O que vira span:

- **Request:** um span `SERVER` por request, com nome `<método> <padrão de rota>` (`GET <org:organization_id>`), método, rota, status e `skeleton.request_id`, o mesmo UUID do cabeçalho `X-Request-ID` e do log `http.request`. O contexto W3C (`traceparent`) de entrada é respeitado.
- **Job:** um span `CONSUMER` `job <code>` por execução no worker, com `skeleton.job_id`, `skeleton.job_type`, `skeleton.job_queue`, `skeleton.job_attempt`, `skeleton.job_state` e, na falha, `error.type` (a classe). Cada execução tem `skeleton.request_id` próprio, que também vai nos logs do job.
- **SQL:** um span `CLIENT` por statement, filho do request ou do job, com `db.system`, `db.name`, a operação (`SELECT`, `INSERT`...) e o `skeleton.request_id` de quem o executou.

Nenhum span leva URL, query string, host, IP ou user agent do cliente, texto SQL, parâmetros SQL, email, nome, corpo, cookie ou cabeçalho. A garantia não depende das instrumentações: o único exportador é `RedactingSpanExporter`, que reconstrói cada span com uma lista fixa de atributos, reduz o nome dos spans de SQL à palavra-chave inicial, mantém dos eventos de exceção só `exception.type` (sem mensagem nem stack trace) e remove a descrição do status. Os comentários SQL (`sqlcommenter`) e a captura de parâmetros ficam desligados. Atributos que você acrescentar num span próprio também passam por essa lista: fora dela, são descartados.

O exportador fala com o coletor que o operador configurou; não é saída controlada por tenant, por isso não passa por `skeleton.common.outbound_http`. Ponha o coletor numa rede privada.

Fora do escopo: o coletor e o backend de traces.

### Sentry (#177)

Instale o extra `[sentry]` e defina `SKELETON_SENTRY_DSN` (setting sensível da instância, cifrado no SQLite) com o DSN do projeto, `https://<chave>@<host>/<projeto>`. Sem o DSN, `sentry_sdk` não é importado nem inicializado; a variável `SENTRY_DSN` do próprio SDK é ignorada, porque o núcleo só chama `sentry_sdk.init` com `SKELETON_SENTRY_DSN`. `SENTRY_ENVIRONMENT` e `SENTRY_RELEASE` continuam lidos pelo SDK do ambiente.

O extra usa o `sentry-sdk` 3 (#1175). O SDK é iniciado com todas as categorias de `data_collection` no valor mais fechado: sem usuário, cookies, cabeçalhos, query string, corpos, parâmetros de SQL, filas, variáveis locais nem linhas de código-fonte (`frame_context_lines: 0`). O padrão do SDK 3 coleta tudo isso. O corpo nunca é lido (`max_request_body_size="never"`). Logs e métricas do Sentry nunca saem: `before_send_log` e `before_send_metric` descartam tudo, e a integração de logging não envia registros como logs (`level=None`). Só os logs de nível `ERROR` viram eventos, redigidos como os demais, e os de `INFO` viram breadcrumbs. Também ficam desligados as sessões, os relatórios do cliente e o performance monitoring: sem `traces_sample_rate` nem `traces_sampler`, nenhuma transação ou span é criado, porque os traces são do OpenTelemetry. O nome da transação só sai quando o SDK o construiu do código (`transaction_info.source` `route`, `component` ou `task`) e tem a forma esperada: um padrão de rota (`/o/<uuid:organization_id>/`) ou um nome pontuado, sem UUID, `@` nem `?`. Uma requisição a rota inexistente, cujo nome seria o caminho bruto (`source` `url`), sai sem transação (#326). Sem tracing, o SDK 3 também troca o nome pelo do último span vazio, como o texto de uma consulta SQL, e esse nome é descartado.

Um `before_send` reconstrói cada evento por lista fixa, a mesma regra dos logs JSON (`skeleton.common.logging`):

| Sai | Não sai |
|---|---|
| Tipo e módulo de cada exceção; frames com nome do arquivo sem diretório, linha, função e módulo, no máximo 25, como o `error_stack` dos logs | Mensagem da exceção, variáveis locais, linhas de código, caminho absoluto |
| Nome do evento de log (`job.dead`, `health.probe_failed`) e os campos estruturados que os logs aceitam (`safe_fields`: `status`, `reason_code`, `outcome`, `target_sysid` válido...) | Texto e parâmetros da mensagem de log, `extra` arbitrário, contexto de segurança |
| Método HTTP e padrão de rota, quando o SDK os fornece (com `data_collection` fechado, o SDK 3 não extrai o método) | URL, query string, cabeçalhos, `Authorization`, cookies, corpo, IP, user agent, texto de SQL como nome de transação |
| Tag `skeleton.request_id`, o mesmo UUID do `X-Request-ID` e dos logs | Usuário (`user`), tags arbitrárias |
| IDs de trace, nome e versão do runtime, `environment`, `release`, `server_name` | Threads, módulos instalados, outros contextos |
| Tipo, categoria, nível e hora dos breadcrumbs | Mensagem (SQL, texto de log) e dados (parâmetros, URLs) dos breadcrumbs |

Os eventos de log `ERROR` (como `job.dead`) também viram eventos no Sentry, pela integração de logging do SDK, com o mesmo tratamento. O SDK envia ao host do DSN, configurado pelo operador, e não passa por `skeleton.common.outbound_http`.

Fora do escopo: performance monitoring do Sentry.

## Instalações antigas com SQLite

Produção sempre exigiu PostgreSQL. Bancos SQLite de desenvolvimento deixam de ser suportados (#144) e não são migrados: recrie o ambiente local com `tools/dev_postgres.py start` e os comandos do README. O transporte de dados SQLite para PostgreSQL foi retirado deste guia.

## Sandbox no Coolify (#369)

Um ambiente de sandbox e testes numa VPS com [Coolify](https://coolify.io). Como todo deployment, ele roda o agente (#649): instala só releases publicados (não segue mais a `main`) e é atualizado pela tela `/platform/updates/`, com manutenção coordenada, backup antes da migration e recuperação. Tudo vem ligado: as apps first-party, a app de exemplo e a cobrança. Use só dados de teste: para produção em um servidor, use o [`compose.standalone.yaml`](#instalar-em-produção-1520).

O `compose.sandbox.yaml` da raiz é a instalação completa de um host só, para avaliação e testes: `agent`, `web`, `worker` e `scheduler` como no `compose.yaml`, mais o próprio PostgreSQL e o próprio Redis (que no `compose.yaml` de produção ficam no servidor de dados, #685), num nó só, com a configuração no SQLite da instância e o setup pela tela. Em relação ao `compose.yaml`, difere também em três pontos:

| Ponto | `compose.sandbox.yaml` |
|---|---|
| Portas | Nenhum serviço publica porta no host; o proxy do Coolify chega ao `web` na 8000 pela rede interna. |
| Funcionalidades | Ligadas de forma fixa (`calendar,ledger`, app de exemplo e cobrança), sem variável para desligar. |
| Proxy | `SKELETON_SETUP_TRUST_PROXY` e cookies seguros ligados para o setup atrás do TLS do Coolify; o agente confere a saúde com o Host `SANDBOX_HOST`. |

**Aviso de versão nova sem agente (#502).** Todo deployment suportado, este sandbox inclusive, roda o agente e vê as versões novas em `/platform/updates/`. Fora dele (desenvolvimento local, um projeto derivado que ainda não adotou o agente), o job abaixo pode ao menos avisar que saiu versão nova. É **opt-in**, porque a consulta revela ao GitHub o endereço IP da instalação: `SKELETON_UPDATE_REPOSITORY` (`dono/nome`; vazio, o padrão, desliga; também configurável na instância), `SKELETON_UPDATE_GITHUB_TOKEN_FILE` (opcional, só em variável de ambiente: arquivo com um token de leitura para repositório privado) e `SKELETON_UPDATE_CHECK_HOURS` (intervalo, padrão 24, mínimo 1). Com o repositório definido e sem `SKELETON_AGENT_SOCKET`, o job periódico global `system.update_check` faz uma única `GET` a `https://api.github.com/repos/<dono/nome>/releases/latest` (host fixo no código, saída por `skeleton.common.outbound_http`, `User-Agent: django-skeleton` sem versão nem identificação da instalação, redirecionamento não seguido), lê só `tag_name` e guarda no cache do Django, por 3 intervalos, a versão e o link `https://github.com/<dono/nome>/releases/tag/<tag>` montado localmente. Quem tem `updates.operate` vê nas páginas de `/platform/` (inclusive as de atualização) a faixa "Há uma versão nova do Skeleton (<versão>). Esta instalação não tem agente de deployment…", com o link "Ver a release". O aviso é **só informativo**: não verifica assinatura, não baixa nem instala nada, e a atualização continua sendo o processo de deploy do operador. Uma falha (404, 403, 429, 3xx, 5xx, corpo inválido) só deixa um registro de log com o código e mantém o resultado anterior. O cache precisa ser compartilhado entre o worker e o web (o Redis de produção); com cache local por processo, em desenvolvimento, o web não vê o que o worker gravou.

No resto, ele segue o `compose.yaml`: o agente e os serviços de aplicação (`web`, `worker` e `scheduler`) usam a mesma âncora `x-hardened` (sem capabilities, sem ganho de privilégio e raiz somente leitura, [#318](https://github.com/alaorneto/skeleton/issues/318)), o Redis recebe a senha pelo ambiente do container e não pelo comando renderizado, e o Gunicorn usa o mesmo `--timeout 120` (#298) e `--no-control-socket` (#441) da imagem.

### Criar o recurso

1. **DNS:** um registro A do host do sandbox (por exemplo `sandbox.example.com`) para o IP da VPS.
2. **Projeto:** no Coolify, crie um projeto e um environment `sandbox`.
3. **Recurso:** no environment, *+ New* → *Public Repository* (repositório privado: *Private Repository (with GitHub App)*), a URL do repositório e o branch `sandbox` ([abaixo](#o-branch-sandbox)), nunca a `main`. *Build Pack* `Docker Compose`, *Base Directory* `/` e *Docker Compose Location* `/compose.sandbox.yaml`.
4. **Variáveis** (aba *Environment Variables*). Gere cada senha com `openssl rand -hex 32`, só letras e dígitos, porque elas entram em URLs sem codificação:

   | Variável | Uso |
   |---|---|
   | `SANDBOX_HOST` | Host público, sem esquema: `sandbox.example.com`. O compose acrescenta `localhost` aos hosts do setup, porque é o Host que o healthcheck manda em modo setup (#436) |
   | `POSTGRES_PASSWORD` | Administrador do PostgreSQL; só o container do banco a recebe |
   | `SKELETON_OWNER_DB_PASSWORD` | Role owner; só o `agent` e o init do banco a recebem |
   | `SKELETON_RUNTIME_DB_PASSWORD` | Role runtime; digitada no setup |
   | `REDIS_PASSWORD` | `requirepass` do Redis |

5. **Domínio:** na configuração do serviço `web`, informe `https://<SANDBOX_HOST>:8000`. O sufixo `:8000` é a porta do container, não uma porta pública; o Coolify emite o certificado e o Traefik termina o TLS.
6. **Auto Deploy:** opcional. Ligado, o Coolify reconstrói as imagens quando o branch `sandbox` anda, o que só acontece numa release final nova; o release ativo continua o mesmo até a atualização pela tela.
7. *Deploy*. Na primeira vez, o `agent` instala o release publicado mais novo (ou `SKELETON_CORE_VERSION`) e cria o schema, e o `web` sobe em modo setup.

### O branch `sandbox`

O Coolify constrói as imagens a partir do branch do recurso, e a imagem não é só embalagem: o agente (`deployment_agent` e o wheel do núcleo dentro da imagem `agent`), o inicializador da imagem de runtime, o `Dockerfile`, o `.dockerignore` e o `compose.sandbox.yaml` vêm do branch. O código da aplicação, não: ele vem do release assinado que o agente instala. Apontado para a `main`, um *Redeploy* pegaria trabalho ainda não publicado (#724).

Por isso o recurso usa o branch `sandbox`, que só aponta para a última versão final publicada. O workflow "Artefatos de release" (`.github/workflows/release-artifacts.yml`, job "Branch do sandbox na última release") o move para o commit da tag depois de anexar os artefatos e o índice assinados, então o agente do sandbox nunca vê um release sem índice. Ele só anda para frente (fast-forward; um movimento que não é fast-forward falha o job) e fica parado numa pré-release e num hotfix de uma linha de manutenção (`release/X.Y`), mesmo quando o hotfix é a release mais recente: o commit dele não está na `main`, e a partir dele nenhuma versão seguinte seria fast-forward (#1505). A correção chega ao sandbox na próxima versão da `main`. Não faça push nele à mão; um ruleset que só deixe o `github-actions[bot]` atualizá-lo é a proteção recomendada.

Antes da primeira release com este job, o branch não existe. Crie-o na última tag, por exemplo `git push origin v0.5.1^{commit}:refs/heads/sandbox`, ou espere a próxima versão final.

### Primeiro acesso

O token de uso único aparece nos logs do serviço `web` no Coolify. Abra `https://<SANDBOX_HOST>/setup/` e preencha o [setup](#primeira-instalação-pelo-setup-146) com:

- **Instância:** host `<SANDBOX_HOST>`, origem CSRF `https://<SANDBOX_HOST>` e confiança no proxy ligada (o Traefik substitui o `X-Forwarded-Proto` recebido de fora). Antes desse passo, o setup já vê a requisição como `https://` porque o compose liga `SKELETON_SETUP_TRUST_PROXY`; sem isso o POST do token responderia 403 de CSRF (#442). A origem CSRF fica no SQLite, não no ambiente, e pode ser alterada em `/platform/instance/`. Um sandbox configurado antes disso, com a origem só no ambiente (#439), continua aceitando os formulários sem ela: com a confiança no proxy ligada, o Django vê `https://<SANDBOX_HOST>` e o `Origin` do próprio host já confere.
- **Banco runtime:** `postgres://skeleton_runtime:<SKELETON_RUNTIME_DB_PASSWORD>@postgres:5432/skeleton`.
- **Schema:** nada a digitar. O agente já aplicou as migrations; o setup só confere com a role runtime e nunca pede a owner.
- **Cache:** `redis://:<REDIS_PASSWORD>@redis:6379/0`.
- **Arquivos:** backend local em `/files`, o volume persistente `files`.

Na conclusão, o processo sai, a política de reinício o traz de volta em modo normal, e o `worker` e o `scheduler` passam a ficar saudáveis.

### Atualizar o sandbox

O backup diário do sandbox e a recuperação depois da perda do host estão em [backup e recuperação](backup-recovery.md#backup-do-sandbox).

O sandbox não recebe deploy a cada merge (o job `deploy-sandbox` saiu do CI, #654). Versões novas do core e apps chegam pela tela `/platform/updates/`, que consulta o repositório oficial: escolha a versão, confira o plano e confirme cada passo ([atualizações](updates.md)). Um *Redeploy* no Coolify só reconstrói as imagens do agente e de runtime a partir do [branch `sandbox`](#o-branch-sandbox); o release ativo continua o mesmo.

**Sandbox criado antes do agente.** O volume `postgres_data` já tem o schema e o `instance` a configuração, mas não há estado do agente, e a primeira partida sobre um banco já migrado não é coberta pelos testes. Como o sandbox só tem dados de teste, apague os volumes do recurso (`postgres_data`, `instance` e os do agente) antes do primeiro *Deploy* com este arquivo e refaça o [primeiro acesso](#primeiro-acesso).

**Limites:** o init do PostgreSQL só roda com o volume vazio. Trocar uma senha depois exige `ALTER ROLE` no banco e a atualização da variável e da configuração da instância. Se uma migration falha, o `migrate` termina com erro e o `web` com o código novo não sobe. Confira os logs do `migrate` no Coolify. Migrations já aplicadas antes da falha continuam no banco, porque o sandbox não tem o backup do agente.

## Distribuição do core e adoção de projetos derivados

O `pyproject.toml` é a fonte única da versão do `django-skeleton`. O wheel contém somente `skeleton`, incluindo migrations históricas, templates/static, defaults reutilizáveis e inventário técnico. `config`, `applications`, `examples`, `deployment_agent`, `manage.py`, bancos e secrets não pertencem à distribuição. A biblioteca de protocolo (`skeleton_protocol`, #1152) é um wheel à parte, `skeleton-protocol`, dependência do núcleo na versão do agente que ele fixa em `skeleton-protocol==` (#1154), não na do núcleo: agentes já instalados recusam um wheel do núcleo com outro pacote de topo, e por isso ela não vai dentro dele. Os imports históricos e os labels `sk_accounts`, `sk_tenancy`, `sk_access`, `sk_system` e `sk_audit` permanecem estáveis.

Os entrypoints de `config/settings` importam `skeleton.conf.base` e aplicam os profiles de `skeleton.conf.profiles`; o overlay de negócio continua em `config/settings/project.py`. O núcleo calcula `BASE_DIR` pelo entrypoint do projeto ou por `SKELETON_PROJECT_ROOT`, nunca pelo diretório site-packages. Templates de branding podem ficar em `<projeto>/templates`; templates do core são descobertos pelos apps instalados. `config/urls.py` usa `skeleton.conf.urls.application_urls("config.urls_project")`, conservando o hook de rotas do derivado.

### Construir e publicar

**Pré-requisitos:** versão definida em `pyproject.toml` (é ela o `<versão>` dos nomes de arquivo abaixo), dependências fixadas, manifesto revisado e chave privada de um publicador aprovado. **Publisher** é quem assina o artefato; aprovação da chave é decisão do operador, não algo que o próprio pacote possa conceder. A assinatura demonstra procedência e integridade, não ausência de código malicioso.

```sh
# Ambiente de build com requirements-dev.txt atualizado e hashes:
.venv/bin/python -m build --wheel --no-isolation
.venv/bin/python manage.py build_core_package \
  --wheel dist/django_skeleton-<versão>-py3-none-any.whl \
  --manifest /caminho/privado/core-manifest.json \
  --private-key /caminho/privado/publisher.pem \
  --output /caminho/privado/core-<versão>.skapp
# Equivalente independente de settings/Django startup:
skeleton-core build --wheel dist/django_skeleton-<versão>-py3-none-any.whl \
  --manifest /caminho/privado/core-manifest.json \
  --private-key /caminho/privado/publisher.pem \
  --output /caminho/privado/core-<versão>.skapp
```

**Manifesto gerado (#494).** Em vez de escrever o manifesto à mão, gere-o do wheel: `skeleton-core manifest` lê a versão, o `Requires-Python` e o pin exato do Django do `METADATA` do wheel (sem executá-lo) e calcula `from_versions` pela política de linhas. A faixa do Django é a da linha do pin (`Django==6.1.3` vira `>=6.1,<6.2`); um wheel sem pin exato é recusado ("Core wheel must pin Django to derive compatibility."). As dependências não entram no manifesto do core: viajam por alvo no [pacote de release](#pacote-de-release). O arquivo de saída nunca é sobrescrito.

```sh
skeleton-core manifest --wheel dist/django_skeleton-<versão>-py3-none-any.whl \
  --publisher <publisher> --output /caminho/privado/core-manifest.json \
  --known-version 0.3.1 --known-version 0.3.2 --earliest-source 0.1.0 \
  [--release-notes-file notas.md] [--build "<procedência>"]
```

**Política de versões de origem.** Um release aceita ser instalado sobre a própria linha e sobre a linha imediatamente anterior: `from_versions` (e `compatibility.skeleton`, que é a mesma faixa) vai do `.0` da linha anterior já publicada até a própria versão. `--known-version` lista as versões já publicadas; `--earliest-source` é o piso usado só quando nenhuma linha anterior é conhecida (o primeiro release automatizado). Um piso acima da versão construída é recusado ("Earliest source X is above the version Y."), e a validação do manifesto de core recusa `from_versions` ou `compatibility.skeleton` que não contenham a própria versão, antes de assinar (#650): uma faixa vazia seria publicada e não serviria a nenhuma instalação. O piso da receita oficial (`deploy/release/recipe.json`) é a `0.1.0`, a primeira release publicada. Quem instala confere de novo: o agente recusa pular uma linha (`version_jump_forbidden`).

| Versão | Versões conhecidas | `--earliest-source` | `from_versions` |
|---|---|---|---|
| 0.3.1 | — | 0.1.0 | `>=0.1.0,<=0.3.1` (o primeiro release automatizado) |
| 0.3.2 | 0.3.1 | 0.1.0 | `>=0.1.0,<=0.3.2` |
| 0.4.0 | 0.3.1, 0.3.2 | 0.1.0 | `>=0.3.0,<=0.4.0` |
| 1.0.0 | 0.4.0, 0.7.2 | — | `>=0.7.0,<=1.0.0` |
| 1.0.1 | 0.7.2, 1.0.0 | — | `>=0.7.0,<=1.0.1` |
| 0.4.0 | — | — | `>=0.4.0,<=0.4.0` (só a própria versão) |

Para o passo a passo de quem opera uma instalação (por arquivo, pelo GitHub, forks, agente, avisos e solução de problemas), veja o [guia de atualização](updates.md). A lista abaixo descreve o formato do manifesto core, que `skeleton-core manifest` gera:

O manifesto core identifica o artefato e limita como instalá-lo:

- Use `manifest_version=2`, `kind="core"` e `component_id="django-skeleton"`, com nome, descrição, versão e publisher. Formato 1 continua aceito para verificação de artefatos existentes, sem reescrever sua assinatura.
- Declare intervalos explícitos de compatibilidade `skeleton/python/django`, dependências, conflitos opcionais e migrations (`leaves`, `from_versions`, labels opcionais).
- O arquivo de entrada usa `files=[]`, `python_dependencies` e lifecycle com `data_retention="retain"`, `maintenance=true`, `backup=true`.
- Declare o wheel principal em `python_dependencies`: `name="django-skeleton"`, versão, `wheel="wheels/<nome>.whl"` e `sha256`. O builder recalcula o hash e gera o inventário completo antes de assinar; a versão do wheel deve equivaler à do manifesto.
- `release_notes` e `build` registram instruções/notas e procedência. Declare wheels adicionais e forneça-os por `--dependency-wheel`; nunca use sdist (distribuição de fontes que exige build na instalação).

A assinatura segue o mesmo contrato e trust store dos pacotes de apps. O pacote não pode trazer uma segunda chave para autorizar a si mesmo. Todos os membros do arquivo ZIP (inclusive `manifest.json` e `manifest.sig`, antes da verificação da assinatura) são lidos em streaming em blocos de até 64 KiB com teto real por membro, teto total acumulado e taxa de expansão calculada sobre os bytes efetivamente descomprimidos, aceitando apenas `ZIP_STORED` e `ZIP_DEFLATED` (#891).

#### Pacote de release

O pacote do core leva só o wheel do core: as dependências Python e o lock ficam por conta do operador. O **pacote de release** (#492) resolve isso num arquivo único por release do core: um `.skapp` de `kind: "release"` que embrulha o pacote do core **sem alterá-lo** e acrescenta, por **alvo** (interpretador e plataforma, como `cp314-manylinux_2_28_x86_64`), o lock com hashes e os wheels que ele fixa, mais o wheel do agente. Todo alvo leva também o wheel da biblioteca de protocolo, fixado no lock do alvo (`skeleton-protocol==<versão> --hash=...`): assim o agente de uma versão anterior, que monta o virtualenv com o lock do alvo, o core e o agente, instala a biblioteca de que o core novo depende (#1152). É verificado com o mesmo trust store dos pacotes de componente; o código está em `skeleton/system/packaging/release.py`.

```
manifest.json, manifest.sig
packages/django-skeleton-<versão>.skapp           pacote do core, intacto
wheels/<arquivo>.whl                              dependências; um wheel puro aparece uma vez para todos os alvos
locks/<id do alvo>.txt                            lock com --hash=sha256 de cada wheel do alvo
agent/skeleton_deployment_agent-<versão>-py3-none-any.whl   (opcional)
```

O manifesto (JSON canônico, contador próprio `release_format: 1`, que não é o `manifest_version` dos pacotes de componente) declara `kind`, `component_id="django-skeleton"`, `name`, `version`, `publisher`, `core` (`path` e `sha256`), `targets` (cada um com `id`, `environment` de quatro chaves — `implementation_name`, `python_version`, `platform_machine`, `sys_platform` —, `lock` e `wheels`), o inventário `files` (`path`, `size`, `sha256`, `role` coerente com o diretório) e, opcionais, `agent`, `release_notes` e `build`. A validação recusa campo desconhecido, membro a mais, a menos ou alterado, alvo repetido, dois wheels da mesma distribuição num alvo, wheel fora de qualquer alvo ou ausente do lock do alvo, o core ou o agente entre os wheels de um alvo, e um wheel do agente de outra distribuição ou versão. O core embutido é verificado como pacote: **mesmo publicador e mesma versão** do pacote de release, de modo que um publicador aprovado para apps não consegue embrulhar o core de outro. `validate_package` continua recusando um pacote de release (leitores antigos falham de forma limpa).

```sh
# receita.json: {"name": "Skeleton", "release_notes": "", "build": "",
#   "targets": [{"id": "cp314-manylinux_2_28_x86_64",
#                "environment": {"implementation_name": "cpython", "python_version": "3.14",
#                                "platform_machine": "x86_64", "sys_platform": "linux"},
#                "lock": "locks/x86_64.txt", "wheels": "wheels-x86_64"}]}
# Caminhos relativos à receita; "wheels" é um diretório e entram todos os *.whl dele.
.venv/bin/python -m skeleton.system.packages release-build   --core /caminho/privado/core-<versão>.skapp --recipe /caminho/privado/receita.json   --agent-wheel dist/skeleton_deployment_agent-<versão>-py3-none-any.whl   --private-key /caminho/privado/publisher.pem --output /caminho/privado/skeleton-release-<versão>.skapp
.venv/bin/python -m skeleton.system.packages validate /caminho/privado/skeleton-release-<versão>.skapp   --trust-store /caminho/privado/publishers.json
```

`release-build` só produz o arquivo se a mesma chave assinou o core ("Release and core must be signed by the same publisher key."), nunca sobrescreve o destino e gera arquivos byte a byte iguais para as mesmas entradas. `inspect` e `validate` reconhecem os dois tipos de arquivo; sem trust store, `inspect` diz `"trusted": false`. Como nos demais pacotes, a assinatura prova procedência, não ausência de código malicioso.

#### Publicação automática nos releases do GitHub

Cada GitHub Release recebe, sem intervenção, os artefatos assinados (#496). Depois de publicar a versão, o workflow "Versão e release" dispara `.github/workflows/release-artifacts.yml` (`release.dispatch_workflow` em `.github/dev-workflow.toml`, com os inputs `version` e `tag`), que constrói os wheels a partir da tag, baixa os wheels das dependências do lock e anexa:

| Asset | O que é |
|---|---|
| `django-skeleton-<versão>.skapp` | Pacote do core (pacote de componente). Não entra no índice. |
| `skeleton-<versão>.release.skapp` | [Pacote de release](#pacote-de-release): a entrada do core no índice. |
| `django_skeleton-<versão>-py3-none-any.whl` | Wheel do núcleo, que o CI de uma app em repositório próprio instala numa versão fixa (#521); o SHA-256 também vai para o corpo da release. |
| `skeleton_protocol-<versão do agente>-py3-none-any.whl` | Wheel da biblioteca de protocolo (#1152) na versão que o núcleo fixa (a do agente, #1154), dependência do núcleo: o CI de uma app ou suíte em repositório próprio o instala junto com o do núcleo, pelo nome listado em `SHA256SUMS` e conferido por ele, e o SHA-256 também vai para o corpo da release. |
| `skeleton-index.json` | Índice assinado e acumulado, com validade; `artifact` é `<tag>/<asset>`, por exemplo `v0.6.0/skeleton-0.6.0.release.skapp`. |
| `SHA256SUMS` | SHA-256 de cada asset (conveniência; a confiança vem das assinaturas). |

O índice novo acumula o do release anterior (`package index --previous`) e, quando a release "latest" do GitHub é outra (um hotfix numa linha antiga), o índice também é enviado para ela, porque o agente lê o índice de `releases/latest`. No dia 1 de cada mês o mesmo workflow renova a validade do índice da release "latest" (mesmas entradas, geração e validade novas). A receita `deploy/release/recipe.json` declara o nome, o piso do primeiro release automatizado (`earliest_source`), a validade do índice em dias (`index_validity_days`) e os alvos: para cada um, o ambiente (quatro chaves), o lock (`requirements.txt` para o alvo oficial `cp314-manylinux_2_28_x86_64`) e as opções do `pip download` (o pip não expande `manylinux_2_28` para as marcas mais antigas, então a receita lista cada plataforma). Um alvo novo é uma entrada nova com o próprio lock; uma dependência sem wheel para o alvo faz a publicação falhar, e nunca se publica sdist.

`tools/release_artifacts.py` é o que o workflow roda, e roda igual localmente:

```sh
# Ensaio, com chave efêmera e trust.json gerado na saída (o job build do CI faz isso a cada PR):
.venv/bin/python tools/release_artifacts.py build --ephemeral-key --version <versão> --tag v<versão> \
  --core-wheel dist/django_skeleton-<versão>-py3-none-any.whl \
  --verify-install --out /tmp/release-rehearsal
# Publicação, com a chave do publicador:
.venv/bin/python tools/release_artifacts.py build --version <versão> --tag v<versão> \
  --publisher <publisher> --private-key /caminho/privado/release.key --out /tmp/release \
  [--previous-index skeleton-index.json] --verify-install
.venv/bin/python tools/release_artifacts.py refresh-index --publisher <publisher> \
  --private-key /caminho/privado/release.key --previous-index skeleton-index.json --out /tmp/index
```

O wheel da biblioteca de protocolo vem de `--protocol-wheel` ou, sem ele, é construído de `skeleton_protocol/`; ele precisa ter a versão que o wheel do núcleo fixa (`skeleton-protocol==`, a versão do agente, #1154). O agente não é anexado: na major 0 do núcleo, o pacote de release leva o **agente de transição**, o agente do código-fonte com o número do núcleo (sem `--agent-wheel`, `build` o monta), para os agentes anteriores a `1.0.0`. `build` confere que a tag nomeia a versão e que o wheel do núcleo (e o agente de transição) têm essa versão (senão falha, sem publicar nada), gera o manifesto do core pela política de linhas com as versões do índice anterior, monta o pacote do core, o pacote de release e o índice, e verifica tudo com a chave pública derivada; um pacote de release acima de 128 MiB (o limite padrão de upload do agente e da tela) é recusado. Com `--verify-install`, num interpretador que casa com um alvo da receita, instala sem rede num virtualenv temporário o lock do alvo, o wheel do core e o do agente, e roda `pip check` e `skeleton-deployment-agent --help`: um pin do agente (`deployment_agent/pyproject.toml`) que diverge do lock falha a publicação, e não a instalação de alguém. Nenhuma saída imprime a chave.

**Configuração do repositório (passo do dono, uma vez).** Crie o ambiente `release` em Settings → Environments, de preferência restrito a tags `v*`, com:

- o segredo `RELEASE_SIGNING_KEY`: a chave privada Ed25519 gerada por `python -m skeleton.system.packages keygen --private-key release.key --public-key release.pub.pem` (o conteúdo PEM inteiro);
- a variável `RELEASE_PUBLISHER`: o id do publicador (por exemplo `skeleton`), o mesmo que os operadores usam em `approved_publishers`.

Publique a chave pública (`release.pub.pem`) no guia de atualização, para os operadores a aprovarem. Sem o segredo, o job de publicação falha dizendo o que configurar e a renovação mensal termina com sucesso, sem publicar. A chave existe só como segredo do ambiente: o workflow a grava num arquivo temporário com `umask 077` e o apaga no fim, mesmo quando um passo falha; o workflow roda só por `workflow_dispatch` e `schedule`, nunca em `pull_request`, e tem `permissions: {}` no topo, `contents: write` só nos jobs que publicam.

**Release do agente (#1154).** O agente tem versão e release próprias ([versão do agente](workflow.md#versão-do-agente-1154)): o workflow "Versão do agente" (`.github/workflows/agent-release.yml`) cria a GitHub Release `agent-v<versão>`, nunca marcada como a mais recente, com:

| Asset | O que é |
|---|---|
| `skeleton-deployment-agent-<versão>.agent.skapp` | [Pacote do próprio agente](#atualizar-o-agente): o wheel do agente e, por alvo da receita, o lock com hashes das dependências do agente (`agent_requirements` da receita, cortadas do lock do alvo) e os wheels delas. |
| `skeleton-agent-index.json` | Índice do agente assinado e acumulado; `artifact` é `agent-v<versão>/<asset>`. |
| `SHA256SUMS` | SHA-256 de cada asset. |

É daí que o agente busca a si mesmo nas fontes GitHub (o release `agent-v*` publicado mais novo) e de onde se baixa o pacote do agente para enviar em "Enviar pacote". O mesmo build roda localmente, com a chave do publicador ou uma efêmera (o job build do CI ensaia a versão que seria publicada):

```sh
.venv/bin/python tools/release_artifacts.py agent --ephemeral-key --version 1.0.0 --tag agent-v1.0.0 --out /tmp/agent
.venv/bin/python tools/release_artifacts.py agent --version <versão> --tag agent-v<versão> \
  --publisher <publisher> --private-key /caminho/privado/release.key --out /tmp/agent \
  [--previous-index skeleton-agent-index.json] [--notes notas.md] [--security]
```

**Num fork.** Gere a sua própria chave, configure o ambiente `release` com o seu `RELEASE_PUBLISHER` (um id diferente do publicador oficial) e divulgue a sua chave pública. As instalações que seguem o fork aprovam essa chave em `approved_publishers`; a chave do repositório original não assina os releases do fork. **Rotação:** se a chave for perdida ou vazar, gere outra, publique com outro id de publicador e peça aos operadores que troquem a entrada em `approved_publishers`. O agendamento mensal é desligado pelo GitHub em repositórios sem atividade por 60 dias: a validade de 120 dias dá margem, mas confira que o workflow continua rodando.

O projeto derivado instala o wheel fixado em ambiente isolado e mantém um lock final com hashes para core, apps e dependências. O Dockerfile do template constrói esse wheel em stage separado, instala dependências dos locks com `--require-hashes`, instala o wheel já produzido sem resolver dependências e copia apenas os arquivos de projeto para o runtime. Não sobra uma cópia `skeleton/` em `/app` ocultando a distribuição instalada. A imagem do agente para releases gerenciados usa o lock final offline e wheels aprovados do release.

### Cutover de uma cópia do core

Faça backup e ensaie em clone offline antes de qualquer cutover. Identifique um release base **assinado e conhecido**; não use o HEAD corrente como evidência de equivalência de um projeto histórico. O **trust store** (lista de chaves confiáveis) é um JSON privado `publisher-key-id -> caminho PEM público` aprovado pelo operador. Ele contém referências a chaves públicas, não a chave privada de assinatura; uma chave fornecida pelo pacote não estabelece confiança. Em todos os comandos (`package …`, `skeleton-core adopt|adoption-plan`, `adopt_core_distribution`) um caminho PEM relativo é resolvido a partir da pasta do próprio trust store, nunca do artefato nem do diretório corrente (#255). Os limites de artefato são: 4096 membros no artefato externo, 32768 membros em cada wheel e 65536 na soma das wheels de um artefato ou wheelhouse; um membro corrompido falha com `PackageError`. A verificação lê o arquivo com `O_NOFOLLOW` e por isso exige Linux ou macOS; em outro sistema ela recusa com uma mensagem clara, em vez de abrir sem a proteção.

```sh
skeleton-core adoption-plan --project-root /srv/projeto \
  --base-release /srv/artefatos/core-base.skapp \
  --trust-store /srv/privado/publishers.json
# Instale antes o wheel base verificado num virtualenv externo à cópia skeleton/.
# Converta customizações em applications/ e overlays de config sob revisão.
skeleton-core adopt --project-root /srv/projeto \
  --base-release /srv/artefatos/core-base.skapp \
  --trust-store /srv/privado/publishers.json --backup-root /srv/backups/core-adoption
```

**Resultado do plano:** `adoption-plan` compara cada arquivo da cópia com o inventário real do wheel no release verificado e lista adicionados/removidos/alterados. Qualquer diferença classifica a cópia como `fork` (derivação local modificada) e bloqueia sobrescrita/remoção. Sem base conhecida, não há promessa de upgrade automático.

**Condições para aplicar:** `adopt` exige uma distribuição instalada externa com versão **e todos os hashes** idênticos. Origem e backup devem estar no mesmo filesystem para mover a cópia inteira de `skeleton` por rename atômico. O backup conserva migrations históricas; `applications`, `config`, `manage.py`, dados e arquivos retidos não são alterados.

O comando Django `adopt_core_distribution` só produz o plano por padrão; o corte exige `--apply --backup-root ...`. Execute offline, com workers/jobs parados, e reinicie o processo no ambiente novo. Checks, migrations e smokes em clone com os mesmos IDs/dados continuam sendo critérios de aceite; não são efeitos implícitos de `adopt`.

### Inventário, manutenção e confirmação

**Custo do `/inventory`** (#281, #1164). A conferência de drift que a página de atualizações mostra é informativa e nunca roda na requisição: um laço do agente refaz o hash do release ativo ao subir, quando o release ativo muda (adoção, fim de operação, recuperação) e antes de o resultado completar `drift_check_interval` segundos (padrão 300, renovado a 80% dele). `GET /inventory` só lê o último resultado e devolve `drift_checked_at`, o instante dele; sem resultado ainda (logo depois da partida ou da troca de release), `drift_checked_at` vem `null` e o laço é acordado. Com `drift_check_interval` em `0`, o laço fica desligado e cada chamada refaz o hash, como antes. Um ponteiro ativo divergente nunca é guardado. Prévia, execução, `finish`, recuperação e a partida do daemon continuam conferindo o release inteiro, sem cache.

**Leituras sem trabalho repetido** (#1164). `GET /updates/status` guarda a avaliação das fontes em memória pela chave das entradas (o release ativo, cada fonte e o arquivo da sua cópia verificada, os publicadores confiáveis e a configuração do agente), verifica cada índice uma vez por avaliação e reavalia quando qualquer entrada muda ou quando o primeiro índice usado vence; a assinatura nunca deixa de ser conferida numa cópia nova. `GET /cluster` responde o retrato que o laço de coordenação monta a cada tique (5 s, ou antes num aviso do barramento), sem consultar o PostgreSQL nem esperar a trava do coordenador, com `checked_at` do retrato; antes do primeiro tique, só o que o nó sabe de si, com `checked_at` nulo. Cada `GET` do socket de controle deixa no log do agente uma linha `agent.request` com a rota (identificadores viram `{id}`) e a duração em milissegundos, nada mais. A lista traz as 50 operações escritas mais recentemente, em ordem de criação, e só esses arquivos do journal são lidos; uma operação antiga recuperada hoje aparece nela. A recusa por operação pendente lê um índice derivado (`operations-index.json`), que se reconstrói sozinho quando um arquivo do journal muda.

**Quem chama o agente** (#1165). As páginas de `/platform/` nunca chamam o socket para se desenhar: o que vem do agente chega em painéis adiados ([páginas que não esperam o agente](updates.md#páginas-que-não-esperam-o-agente)), e o aviso de atualização do menu é lido do cache, que o job `system.update_notice` renova a cada 5 minutos no worker. Por isso o worker também monta o socket e recebe `SKELETON_AGENT_SOCKET`, e o cache precisa ser o Redis compartilhado com o web.

Estes três registros respondem a perguntas distintas:

| Registro | Pergunta respondida | Limite |
|---|---|---|
| Geração | “Qual estado global este plano espera substituir?” É o número de estado do deployment, não a versão SemVer da app. | Uma geração antiga invalida o plano, mesmo que a versão pareça compatível. |
| Inventário | “Quais componentes, arquivos e históricos pertencem a este release?” É o JSON privado que orienta o startup. | Editá-lo não instala código nem prova que os workers carregaram os bytes declarados. |
| Journal | “O que a operação tentou, confirmou e precisa recuperar?” É o registro durável externo ao banco da aplicação. | Sobrevive ao restore do banco; não recria escritas de negócio perdidas. |

**Staging** é a preparação isolada de um novo release antes de ativá-lo. O release ativo permanece congelado; pacotes aprovados reconstituem o novo ambiente, em vez de mesclar código antigo e novo. Os detalhes a seguir explicam como o inventário determina o startup e como os probes confirmam o código realmente carregado.

`SKELETON_DEPLOYMENT_INVENTORY` aponta para o JSON privado gerado pelo agente antes do startup. Ele declara geração, core, apps installed/project-local/schema_retained, snapshots de schema e arquivos históricos de migrations. Settings não consultam banco para decidir `INSTALLED_APPS`: só apps `installed` são agregadas ao overlay; apps locais continuam em `PROJECT_APPS` e precisam ter manifesto/caminho coerentes com o inventário. Apps `schema_retained` não têm modelos, registry, menus ou URLs ativos. Os snapshots retidos ficam em `SKELETON_RETAINED_SCHEMA_PATHS`, preferencialmente com `path` e SHA-256.

Somente o profile `migrate` adiciona os arquivos históricos: packages isolados `archive_<label>` com `__init__.py` sem código, migrations originais byte-exact e nenhum `models.py`/`apps.py`. Um AppConfig técnico preserva o label original sem importar models/ready de negócio; `MIGRATION_MODULES` aponta para as migrations reais. O agente aprova o grafo oficial e os imports históricos antes de permitir retirada. Não existe placeholder para simular migration aplicada.

`SKELETON_MAINTENANCE_MARKER` é um arquivo externo controlado pelo operador/agente. Sua existência faz as requests de aplicação e admin responderem 503 antes de sessão/autenticação/contexto/DB, com a [resposta de manutenção](maintenance.md#a-resposta): página HTML no navegador e `{"code": "maintenance", ...}` na API, com `Retry-After: 60` (#446). A aplicação não tem outro modo de manutenção: a manutenção planejada é feita na infraestrutura ([manutenção](maintenance.md), #674). O marcador não libera uma view de status dependente do banco durante migrations. Live/ready mantêm seu contrato atual; `/health/release/` é GET/HEAD, valida Host, não consulta DB e informa somente geração, versão/origem e digest do core. Para um release gerenciado, cada worker confere uma vez no startup os hashes de `core.files` contra o wheel efetivamente carregado: versão/origem ou bytes divergentes retornam 503 `release_mismatch`, não sucesso por eco do inventário. Esses probes são internos e devem ficar restritos na rede/proxy.

A base source explicitamente adotada pode ser confirmada para recuperação somente com origem, versão e hashes iguais à base assinada; todo release preparado pelo agente usa origem `installed`. Staging não copia apps gerenciadas antigas para fazer merge: reconstitui seus arquivos a partir dos pacotes verificados. Só diretórios da nova cópia de projeto recebem permissão de escrita para preparação; o release ativo congelado permanece intacto.

O canal de controle independente usa `SKELETON_AGENT_SOCKET` e `SKELETON_AGENT_TOKEN_FILE`; o token/socket de API do agente não são o socket Docker nem credenciais de migration. `SKELETON_PACKAGE_MAX_BYTES` limita o upload web (default 128 MiB). O agente fornece status autenticado e limitado por operação durante manutenção; o web não recebe shell, escrita no release ativo ou credencial owner.

Nos arquivos Compose do repositório, a credencial owner fica só no serviço `agent` (`SKELETON_MIGRATION_DATABASE_URL`), que migra com ela; o inicializador ainda tira `MIGRATION_DATABASE_URL` do ambiente de cada serviço. Inventário, marcador e socket ficam nos volumes `releases` e `control`, que os serviços de aplicação montam só para leitura. Secrets e estado mutável permanecem fora dos builds/releases.

### O que o agente verifica e o que a release valida (#1144)

O agente lê todo pacote (de app, do core, de release e de suíte) com o **envelope estável** da biblioteca de protocolo (`skeleton_protocol/envelope.py`): assinatura e publicador, identidade, relações, inventário de arquivos e dependências Python, que não mudam dentro de um major. Campos que ele não conhece são mantidos, e não recusados. O que muda de uma versão do núcleo para outra fica com a **release que vai rodar o pacote**: a validação completa de cada manifesto e de cada pacote do plano (documentos exigidos e ponto de entrada da app inclusive), a resolução do conjunto de componentes, as apps first-party que o núcleo oferece (`SKELETON_BUNDLED_APPS` e as bibliotecas) e as bibliotecas retidas.

Ao montar o release, depois de instalar o virtualenv dele pelo lock, o agente roda nele `python -m skeleton.system.packages plan-check --input <pedido> --output <resposta>` (perfil `build`, sem settings do Django). Nenhum código da release roda antes de o agente verificar a assinatura e o publicador de todos os pacotes do plano. O pedido leva os manifestos do conjunto, os caminhos dos pacotes do plano, as chaves públicas dos publicadores deste nó, os nomes optados, o alvo da resolução e o inventário anterior. A resposta é um documento fechado, com no máximo 4 MiB: só veredictos, códigos públicos, identidades e versões, sem mensagem de pacote nem caminho que o pedido não trazia. Uma resposta ausente, malformada, grande demais, com campo a mais ou com código que o agente não conhece falha fechado com `plan_check_invalid` (502). As recusas da release saem com os códigos de sempre: `package_verification_failed` para manifesto ou pacote inválido, `unknown_bundled_app` para um nome desconhecido em `SKELETON_BUNDLED_APPS` e `dependency_unsatisfied` ou `target_runtime_incompatible` para a resolução.

As checagens feitas antes de existir o release (a prévia do plano e o catálogo) continuam com o código do agente e com o mapa de apps first-party do núcleo instalado ao lado dele; sem esse núcleo, o agente pergunta ao `plan-check` da release ativa. A release alvo decide de novo ao ser montada. Releases do núcleo anteriores a 0.21.0 não têm `plan-check`: o agente decide com o código que leva, como antes, e por isso exige o agente da linha correspondente.

## Agente independente de deployment

A versão do agente é a de `deployment_agent/pyproject.toml`: própria, gravada só pelo workflow "Versão do agente" e com a major do protocolo de implantação que ele executa ([versão do agente](workflow.md#versão-do-agente-1154)). O agente não depende do núcleo (#1152): o wheel dele leva uma cópia da biblioteca de protocolo (`skeleton_protocol`) e só depende de `packaging` e `cryptography`. O CI constrói o wheel do agente, instala-o sozinho num virtualenv limpo, confere que `import skeleton` falha e executa `skeleton-deployment-agent --help` (#309); os pins de execução dele coincidem com o lock auditado. O agente é um processo à parte, que **não** roda dentro do Gunicorn: ele roda no serviço `agent` dos arquivos Compose, cuja imagem é o alvo `agent` do `Dockerfile` (o wheel do agente, o do core, o cliente PostgreSQL com `pg_dump`, `pg_restore` e `psql` e a chave do publicador oficial). O entrypoint não exige inicializar Django, e a atualização do core gerenciado não muda essa imagem: o próprio agente se atualiza no volume `agent_code` ([atualizar o agente nos containers](#atualizar-o-agente-nos-containers-772)).

O executável é `skeleton-deployment-agent --config /agent/private/agent.json <comando>`; no checkout de desenvolvimento, o equivalente é `.venv/bin/python -m deployment_agent --config /caminho/agent.json <comando>`. Os comandos online falam com o daemon `serve` e rodam dentro do container em execução. `recover`, `prune`, `journal` e `agent-rollback` também rodam pelo daemon de pé, num `docker exec` no container `agent` que já está rodando, sem container avulso nem arquivo Compose (#1005): a API de controle tem `POST /recover` (conferido na hora e executado numa thread, como o `submit`; a CLI acompanha até a etapa final `restored`, `aborted`, `ready` ou `recovery_failed`), `GET /journal`, `POST /prune` e `POST /agent/rollback` (troca `current` para a versão anterior e reinicia o agente com o código 75, que o iniciador sobe na versão de antes). Num cluster, `recover`, `journal` e `prune` vão para o primário pelo barramento; `agent-rollback` fica sempre no próprio nó. Com `--offline`, esses comandos rodam sem o daemon, como antes, e recusam com `agent_running` enquanto ele está de pé (#1002). Os exemplos deste guia rodam no container do agente que já está de pé, pelo iniciador (que escolhe a versão certa do agente, [comandos do agente nos containers](#atualizar-o-agente-nos-containers-772)), sem arquivo Compose:

```sh
# O container do agente que está rodando, achado pelo rótulo (também no Coolify, onde o arquivo
# Compose do disco pode apontar para imagens antigas). Com vários projetos no servidor, acrescente
# --filter label=com.docker.compose.project=<projeto> (no Coolify, o uuid do recurso).
AGENT_CONTAINER=$(docker ps -q --filter label=com.docker.compose.service=agent)
AGENT="docker exec -i $AGENT_CONTAINER python -m deployment_agent.entry --config /agent/private/agent.json"
$AGENT journal
$AGENT prune
```

Um arquivo citado num comando (um `.skapp` para `upload`, por exemplo) precisa estar num caminho que o container `agent` enxergue, como um volume ou bind montado nele; pela tela, "Enviar pacote" dispensa isso.

### Diretórios, secrets e configuração mínima

Ninguém escreve a configuração do agente à mão: na [primeira partida](#primeira-partida-pelo-agente-containers), o container `agent` a grava a partir das próprias variáveis, e a cada partida seguinte confere de novo o que veio delas (#1237). Os arquivos privados ficam no volume `agent_private` (`/agent/private`, 0700): `agent.json`, `runtime.env`, `migration.env` e `build.env`, todos 0600. O estado do agente (journal, planos, uploads, backups e logs) fica em `agent_state` (`/agent/state`, 0700), os releases em `releases`, e o socket, o token, o marcador e os pedidos aos serviços em `control`. Os serviços de aplicação montam `releases` e `control` só para leitura e nunca montam `agent_private`, `agent_state` ou `agent_code`. O token de controle (`/control/agent.token`, 0640) é gerado uma vez, com 32 bytes aleatórios; não use a chave de assinatura de publisher como token de controle. Num nó só, o `agent.json` gerado tem esta forma (mais os caminhos de `python`, `pg_dump`, `pg_restore` e `psql` da imagem):

```json
{
  "backend": "directory",
  "storage_root": "/agent/state",
  "releases_root": "/releases",
  "project_root": "/opt/project",
  "active_link": "/releases/current",
  "socket_path": "/control/agent.sock",
  "token_file": "/control/agent.token",
  "runtime_env_file": "/agent/private/runtime.env",
  "migration_env_file": "/agent/private/migration.env",
  "build_env_file": "/agent/private/build.env",
  "requirements_lock": "/agent/private/project-requirements.lock",
  "wheelhouse": "/agent/private/wheelhouse",
  "maintenance_marker": "/control/maintenance",
  "project_paths": ["manage.py", "config", "applications", "examples"],
  "approved_publishers": {"skeleton": "/opt/agent/publishers/skeleton.pub.pem"},
  "service_control": {"control_root": "/control/services", "state_root": "/control-state"},
  "health_urls": ["http://web:8000/health/live/", "http://web:8000/health/ready/"],
  "health_host": "app.example.org",
  "agent_root": "/agent/code",
  "catalogue_sources": [{"id": "official", "github": "alaorneto/skeleton", "publisher": "skeleton"}],
  "recovery_paths": []
}
```

Todos os paths são absolutos; publisher IDs precisam corresponder aos manifests/índices assinados. `backend` aceita só `directory` (`compose` é recusado com `unsupported_backend`), e `service_control` é obrigatório (`missing_service_control`): é por ele que o agente para e reinicia os [serviços de aplicação](#serviços-em-containers-sem-socket-docker). Uma chave `commands` gravada por uma versão anterior do `bootstrap.py` é ignorada na partida, com o aviso estruturado `legacy_config_key_ignored` no log, nunca recusada: um container antigo sobe com a imagem nova sem editar o arquivo. `project_paths` (variável `SKELETON_AGENT_PROJECT_PATHS`) é uma allowlist dos overlays da imagem preservados em cada release: inclua `templates` ou assets locais usados pelo derivado. Não inclua `.`, core, virtualenv, dados, secrets ou metadata gerada. O core selecionado vem de um [pacote de release](#pacote-de-release) assinado, que traz o lock e os wheels do core para o alvo do servidor; o `requirements_lock` gerado começa vazio e o `wheelhouse` só precisa das dependências do projeto (ambiente do publicador, abaixo). Não use `pip` online no release: um wheel faltante bloqueia o preview.

**Ajustes pela tela (#1238).** Cinco chaves do `agent.json` podem ser mudadas em "Ajustes do agente", nas Atualizações da plataforma: `auto_rollback`, `backup` (modo, `restore_point` e a confirmação do backup contínuo), `recovery_paths`, `update_check_interval` (0 desliga; senão de 900 s a 7 dias) e `rehearsal_max_bytes` (1 MB a 1 TB). O agente guarda o que a tela muda em `settings.json` (0600, no `storage_root`) e nunca reescreve o `agent.json`: na partida, `Config.load` sobrepõe cada valor da tela ao do arquivo depois de conferi-lo, e um valor que não passa fica de fora (`agent.settings_ignored`) sem impedir a partida. `GET /settings` diz, para cada chave, o valor em uso e a origem (`screen`, `file` ou `default`); `POST /settings/set` (`{"key", "value", "revision", "actor_id"}`) recusa chave fora da lista (`setting_not_editable`), valor inválido com o código do motivo e revisão diferente da lida (`settings_conflict`), aplica a mudança à configuração em uso (vale na operação seguinte, sem reiniciar) e guarda no histórico a chave, o valor anterior, o novo, quem e quando; `value: null` devolve a chave ao arquivo. Uma pasta recuperável precisa de caminho absoluto e normalizado, fora das pastas do sistema, do armazenamento e do código do agente, das versões e do projeto (`recovery_path_forbidden`), porque a restauração escreve nela. Num cluster, o pedido vai ao primário, que executa as operações; cada nó guarda os próprios ajustes, então confira-os depois de transferir o primário. O evento `agent.setting_changed` leva só o nome da chave.

**Mudanças de configuração (#1237).** Mudar uma variável do serviço `agent` e reiniciá-lo basta: a cada partida o agente calcula de novo `agent.json` e os arquivos de ambiente e regrava o que veio do ambiente e mudou. Ele guarda em `config-origin.json` (0600, ao lado) o SHA-256 do que o ambiente escreveu por último; uma chave ou arquivo cujo conteúdo não é esse foi editado à mão e fica como está. Num `agent.json` anterior a #1237, sem esse registro, as chaves que diferem do ambiente contam como editadas à mão, e os arquivos de ambiente, que ninguém escreve à mão, seguem o ambiente. Uma chave que o ambiente deixou de dar sai, se ninguém a mudou; `python` e `agent_root` têm regra própria e nunca são regravados. Antes de valer, o resultado passa pela mesma conferência da configuração do agente; uma variável ausente ou inválida, ou um resultado recusado, mantém os arquivos anteriores, e o cartão do agente diz qual variável. O evento `agent.config_reconciled` e o registro `config-reconcile.json`, lido pelo inventário (`config_reconcile`), levam só nomes de chaves e arquivos, nunca valores. Os serviços de aplicação recebem as variáveis do próprio container, e a infraestrutura os recria ao mudá-las; os arquivos do agente servem aos comandos dele (verificações, migrations, backup).

Para mudar uma chave que não vem do ambiente, edite o `agent.json` no volume `agent_private` (num container avulso do serviço `agent`) e recrie o serviço; a partida seguinte a mantém. Chaves opcionais das atualizações (#491), com o padrão e o efeito:

| Chave | Padrão | Efeito |
|---|---|---|
| `allow_version_jumps` | `false` | Emergência: deixa o core pular linhas minor (`version_jump_forbidden`). |
| `project_requirements_lock` | ausente | Lock das dependências só do projeto, somado ao do publicador. |
| `agent_root` | ausente | Liga a auto-atualização do agente (`current`, `versions/`, `state.json`); a configuração gerada a grava quando o volume `agent_code` existe ([atualizar o agente nos containers](#atualizar-o-agente-nos-containers-772)). |
| `agent_publishers` | `[]` | Publicadores aprovados que podem fornecer o agente além do do core instalado. |
| `platform_publishers` | `true` | Deixa o administrador da plataforma cadastrar publicadores de **aplicativos** na aba "Publicadores" ([publicadores confiáveis](updates.md#publicadores-confiáveis)); `false` deixa a lista só para leitura e faz o agente ignorar os cadastrados. |
| `github` | `api_url` `https://api.github.com`, `download_hosts` `[".githubusercontent.com"]` | Host da API, hosts de download e `token_file`, o token **padrão opcional** das fontes privadas sem token próprio ([repositórios privados](updates.md#repositórios-privados)). |
| `catalogue_sources[].github` | — | Fonte GitHub `dono/nome`, com `publisher` obrigatório e `private` opcional. |
| `update_check_interval` | `21600` | Segundos entre as consultas automáticas às fontes; `0` desliga. |

Exemplo das chaves opcionais (acrescente ao JSON acima só o que usar; os caminhos são fictícios):

```json
{
  "agent_publishers": [],
  "project_requirements_lock": "/agent/private/project-requirements.txt",
  "github": {"token_file": "/agent/private/github-token"},
  "update_check_interval": 21600
}
```

**Chaves opcionais** (#246). A forma é conferida na partida do agente, com um código por chave: `recovery_paths` (lista de caminhos absolutos, `invalid_recovery_path`), `smoke_token_file` (caminho absoluto, `invalid_smoke_token_path`), `python`, `pg_dump`, `pg_restore` e `psql` (caminhos absolutos, `invalid_tool_path`), `socket_gid` (inteiro não negativo, `invalid_socket_gid`), `status_http` (`port` de 1 a 65535, `public_url` `http`/`https`, `host` `127.0.0.1` ou `::1`; `insecure_status_listener`), `catalogue_sources` (lista de objetos com `id`, `invalid_catalogue_sources`) e `command_timeout`, `health_timeout`, `catalogue_timeout`, `max_upload_bytes`, `minimum_free_bytes` (número positivo, `invalid_numeric_setting`), e `auto_rollback` (booleano, padrão `true`, `invalid_auto_rollback`; [rollback automático](#rollback-automático-999)). Uma instalação com chave opcional malformada, que antes subia, passa a ser recusada na partida com o código específico.

**Ambiente do publicador (#495).** Quando o core chega num [pacote de release](#pacote-de-release) que traz o alvo deste servidor, o lock e os wheels das dependências do core vêm do publicador, não do `requirements_lock` nem do `wheelhouse` do operador: o agente registra em `environments/<digest do core>.json` (no armazenamento privado, 0600) de qual pacote de release enviado tirá-los, e a cada montagem revalida a assinatura desse pacote em `uploads/` e lê os membros do snapshot verificado; nada fica extraído entre operações. A chave opcional `project_requirements_lock` (caminho absoluto, `invalid_config_path`) é o lock com hashes das dependências **só do projeto derivado**: ele é somado ao do publicador; uma distribuição que o publicador já fixa em outra versão falha com 409 `dependency_version_conflict`. Os wheels dessas dependências continuam no `wheelhouse`. Sem pacote de release, ou com um pacote que não traz o alvo deste servidor, valem o `requirements_lock` e o `wheelhouse` como antes.

**Auto-atualização do agente (#497).** A chave opcional `agent_root` (caminho absoluto de um diretório existente, `invalid_agent_root`) liga a auto-atualização; sem ela, o agente vem só da imagem. `agent_publishers` (lista de ids, todos em `approved_publishers`; senão `invalid_agent_publishers`) lista os publicadores autorizados a fornecer o agente **além** do publicador do core instalado. Nos containers, `agent_root` é o volume `agent_code` (`/agent/code`), montado só no serviço `agent` e gravável só pelo usuário dele: é o código do processo que guarda a credencial owner.

```
<agent_root>/
  current -> versions/0.6.0-1a2b3c4d5e6f      link simbólico relativo
  state.json                                  {"current", "previous", "version", "release", "switched_at"}
  versions/<versão>-<12 primeiros caracteres do digest do pacote de release>/
    venv/  wheels/  requirements.lock  READY
```

Depois de trocar o link, o agente sai com o código 75, o `restart: unless-stopped` do Compose sobe o container de novo e o iniciador da imagem roda a versão de `current` quando ela é mais nova que a da imagem ([atualizar o agente nos containers](#atualizar-o-agente-nos-containers-772)).

**Nota de migração.** Quem mantém dependências do projeto no `requirements_lock` deve movê-las para `project_requirements_lock` **antes** do primeiro pacote de release: com o ambiente do publicador, o `requirements_lock` deixa de ser lido para o core, e essas dependências apareceriam em "Dependências que deixam de ser instaladas" na prévia.

Cada env é texto `KEY=value`, uma variável por linha, com aspas opcionais; não use `export`, interpolação `$VAR`, substituições ou `source`. A primeira partida grava os três arquivos a partir de `SKELETON_RUNTIME_DATABASE_URL` e `SKELETON_MIGRATION_DATABASE_URL`, com esta **estrutura** (os valores de credenciais vêm do provisionamento PostgreSQL anterior):

```dotenv
# runtime.env — somente runtime
DJANGO_SETTINGS_MODULE=config.settings.production
DATABASE_URL=postgres://skeleton_runtime:SENHA_RUNTIME@db.example.internal:5432/skeleton
```

```dotenv
# migration.env — nunca entregue ao web
DJANGO_SETTINGS_MODULE=config.settings.migrate
MIGRATION_DATABASE_URL=postgres://skeleton_owner:SENHA_OWNER@db.example.internal:5432/skeleton
```

```dotenv
# build.env — sem credenciais do banco
DJANGO_SETTINGS_MODULE=config.settings.build
```

Os caminhos da instância (`SKELETON_INSTANCE_DB`, `SKELETON_INSTANCE_KEY_FILE`), as chaves de funcionalidade e, num cluster, as chaves do modo cluster entram quando definidos no container ([primeira partida](#primeira-partida-pelo-agente-containers)). O resto da configuração do web (segredos, hosts, cache, email) vem da [configuração da instância](#configuração-da-instância-143), não desses arquivos.

DSNs runtime e owner apontam para o **mesmo banco** com roles diferentes. URL-encode caracteres especiais de credenciais. Arquivos Fernet/SSO/uploads permanecem externos; monte-os somente leitura quando necessário, e preserve as chaves antigas. O agente monta ambientes sem herdar env do seu daemon e injeta paths de release/inventário/static/archives; `MIGRATION_DATABASE_URL` em runtime ou build é rejeitada. DSNs que não sejam PostgreSQL são recusados (`unsupported_database`); sem `DATABASE_URL` no arquivo runtime, o agente lê a URL efetiva do SQLite da instância pelos caminhos `SKELETON_INSTANCE_DB` e `SKELETON_INSTANCE_KEY_FILE` desse arquivo (#148).

Opcionalmente acrescente `"smoke_token_file": "/agent/private/smoke.token"` (um token ASCII de pelo menos 32 caracteres, gerado por exemplo com `openssl rand -hex 32` com `umask 077`, entregue também ao `web` em `SKELETON_DEPLOYMENT_SMOKE_TOKEN_FILE`) e URLs exatas da aplicação/login em `health_urls`. Em produção use URLs HTTPS do proxy (com trust de cabeçalhos corretamente provisionado), pois login HTTP redireciona. O token permite somente GET/HEAD dos paths explicitamente listados em `SKELETON_DEPLOYMENT_SMOKE_PATHS` durante manutenção; não autentica um usuário. Live/ready/release continuam internos. O smoke de login autenticado/SSO precisa de verificação operacional separada; uma página login 200 não prova autenticação.

### Apps first-party

**Feed do calendário:** o link de assinatura (`/me/apps/skeleton_calendar/feed/<token>.ics`) leva o token no caminho, porque clientes de calendário não enviam cabeçalhos. O link de um calendário só (`/me/apps/skeleton_calendar/calendar-feed/<token>.ics`, #669) também. Configure o proxy para **não registrar** esses caminhos (ou redigir o segmento depois de `feed/` e de `calendar-feed/`), como faria com uma senha: quem lê o log lê os calendários da pessoa, ou o calendário do link, até o token expirar ou ser revogado em `/profile/tokens/`. O Django não registra o caminho no log de requisições do núcleo além do status.

As apps first-party (`skeleton/contrib`) vêm no wheel do núcleo e não passam por `.skapp`. A app de Suporte (`helpcenter`, #1284; o ícone Ajuda, a base de conhecimento e a busca) é uma app (`bundled_app`): entra com `SKELETON_BUNDLED_APPS=helpcenter`, não tem tabelas e é ativa por padrão (#1327): na primeira instalação nasce oferecida a todas as organizações e o job `system.default_apps` a liga em cada organização que nunca a ligou nem desligou ([ativas por padrão](extending.md#apps-first-party-ativas-por-padrão)). Numa instância que já a tinha instalada, a liberação continua como a plataforma deixou: para oferecê-la a todas, mude-a para "Todas as organizações" em Plataforma → Apps. A app Chamados (`support`, #1285) também é app: entram com `SKELETON_BUNDLED_APPS=support`, têm tabelas (desligados depois de migrar, ficam retidos e conferidos pelo `retained_schema.json` do wheel) e são o canal de suporte da plataforma. O calendário e o livro contábil são **bibliotecas** (#792): não têm disponibilidade nem ativação próprias e ficam efetivas numa organização enquanto uma app efetiva ali depende delas ([extensão](extending.md#apps-first-party-do-núcleo-skeletoncontrib)). Uma biblioteca é **instalada sozinha** quando uma app instalada depende dela (#793): o startup lê as dependências das apps do inventário do agente, de `SKELETON_DEV_APPS` e de `PROJECT_APPS` e põe em `INSTALLED_APPS` as bibliotecas exigidas, com as de que elas dependem. O opt-in explícito continua valendo:

| Passo | O que fazer | Resultado |
|---|---|---|
| Instalar | Instale a app que depende da biblioteca (pelo agente ou em `PROJECT_APPS`) e rode `manage.py migrate`; ou, para instalar sem app que a use, `SKELETON_BUNDLED_APPS=calendar` (ou `calendar,ledger`) no ambiente ou em `/platform/instance/` e reinício | Depois do `migrate`, `ComponentInstallation` registra a biblioteca com `kind=bundled` e `state=bundled`. Nenhuma disponibilidade nem ativação é criada: ela fica efetiva onde uma app que a usa está efetiva |
| Retirar com dados | Pelo agente, remova a última app que a usa: o inventário passa a listar a biblioteca em `retained_libraries` e o startup a trata como retida. Instalada por opt-in ou por `PROJECT_APPS`: tire o nome de `SKELETON_BUNDLED_APPS` (ou a app de `PROJECT_APPS`), ponha em `SKELETON_BUNDLED_RETAINED`, reinicie e rode `manage.py sync_bundled_apps` | O estado vira `schema_retained`; as tabelas ficam, validadas pelo snapshot congelado do wheel. Nada é apagado |
| Reinstalar | Instale de novo uma app que dependa dela (ou volte o nome para `SKELETON_BUNDLED_APPS` e tire de `SKELETON_BUNDLED_RETAINED`), reinicie e rode `migrate` | O estado volta a `bundled` com os mesmos UUIDs e registros; a biblioteca fica efetiva de novo onde a app está efetiva |

**Retirar o Suporte ou os Chamados** (`bundled_app`). O procedimento é o mesmo das bibliotecas instaladas por opt-in, também para o `helpcenter`, que não tem tabelas ([#1518](https://github.com/alaorneto/skeleton/issues/1518)):

1. Tire o nome de `SKELETON_BUNDLED_APPS` e ponha em `SKELETON_BUNDLED_RETAINED`, no ambiente ou em `/platform/instance/`.
2. Reinicie e rode `manage.py sync_bundled_apps` (um `migrate` também sincroniza).

A app fica `schema_retained` e é desativada nas organizações em que estava ativa. Para reinstalar, volte o nome para `SKELETON_BUNDLED_APPS`, tire-o de `SKELETON_BUNDLED_RETAINED`, reinicie e rode `migrate`. A reinstalação não religa a app onde ela foi desativada, nem mesmo uma ativa por padrão como o Suporte: cada organização a ativa de novo na página de apps.

`check_skeleton_schema` aponta `bundled_divergence` quando a app sai de `SKELETON_BUNDLED_APPS` sem entrar em `SKELETON_BUNDLED_RETAINED` (as tabelas ficariam sem classificação), quando volta sem `sync_bundled_apps` ou quando está instalada sem registro (falta `migrate`). Um nome fora do mapa fixo, ou o mesmo nome nas duas listas, para o startup.

**Livro contábil** (#517). É instalado com a app que o usa (ou com `ledger` em `SKELETON_BUNDLED_APPS`), seguido de `migrate`; fica efetivo onde essa app está ativa, sem liberação nem ativação próprias. O job diário `ledger.recurrences` gera os títulos recorrentes e precisa do worker e do agendador. Retirá-lo (pela remoção da última app que o usa, ou com `SKELETON_BUNDLED_RETAINED=ledger` e `sync_bundled_apps`) preserva livros, lançamentos selados, títulos e baixas (os selos e o guard continuam valendo nas tabelas retidas); reinstalar devolve os mesmos registros. Nada do livro é apagado pela retirada.

**Apps em desenvolvimento** (#518). `SKELETON_DEV_APPS` carrega apps de um checkout local e só existe nos perfis de desenvolvimento e teste: os perfis de produção, migração, build e setup param o startup quando a variável não está vazia. Em produção uma app só entra por pacote assinado instalado pelo agente, ou em `PROJECT_APPS`; não defina a variável no ambiente de uma instalação.

**Apps gerenciadas que dependem de uma first-party** (#254). A dependência (`"org.skeleton.calendar": ">=0.46.0,<0.47.0"`) é satisfeita na versão do core. Uma biblioteca sempre a satisfaz: o plano do agente, o startup e o `package doctor` a tratam como fornecida pelo wheel, e o runtime a instala com a app (#793). Uma `bundled_app` só quando está em `SKELETON_BUNDLED_APPS`: o agente lê a variável do arquivo de ambiente runtime (ou do SQLite da instância) e recusa o plano com `dependency_unsatisfied` quando ela falta; um nome fora do mapa é `unknown_bundled_app`. A ordem segue a dependência:

- **Instalar:** a app dependente num plano só; a biblioteca entra com ela. Uma `bundled_app` vem antes (nome em `SKELETON_BUNDLED_APPS`, reinício, `migrate`).
- **Retirar:** o plano de remoção da última app que usa uma biblioteca grava a biblioteca em `retained_libraries` do inventário (schema retido, dados preservados). Tirar uma `bundled_app` com um dependente instalado faz o startup parar com `Invalid private deployment inventory` (falha fechada).
- **Core novo com first-party nova:** o agente usa o mapa de first-party do `skeleton` instalado no ambiente dele. Num `core_update` que traz uma first-party nova, uma app do mesmo plano que dependa dela é recusada (`missing_dependency`); atualize o core e o agente primeiro e instale a app num segundo plano.
- **Antes de empacotar:** `package doctor <app> --inventory inventory.json` resolve contra o alvo, com as bibliotecas sempre fornecidas; `--bundled-app <nome>` (repetível) acrescenta uma `bundled_app` instalada no alvo; um nome desconhecido é `bundled_app_unknown`.

### Supervisor e primeira adoção

O agente não tem comandos de supervisor nem `sudo`: ele para e reinicia `web`, `worker` e `scheduler` só pelos [arquivos de controle](#serviços-em-containers-sem-socket-docker), e o container de cada serviço é supervisionado pela política de reinício do Compose (`restart: unless-stopped`). O serviço `agent` nunca está entre os serviços drenados ou reiniciados por uma operação. O marker HTTP sozinho não bloqueia produtores externos: um worker ativo durante as migrations escreveria com o código antigo, por isso o agente para `worker` e `scheduler` antes do backup e das migrations ([worker de jobs e agendador](#worker-de-jobs-e-agendador)).

A primeira adoção é a [primeira partida](#primeira-partida-pelo-agente-containers): o agente instala a geração 0 de um release publicado e assinado, sem core instalado à mão nem inventário inicial escrito pelo operador. A recuperação é **offline**: pare o serviço `agent` antes de executá-la ([backup, crash e recuperação](#backup-crash-e-recuperação)).

### Sincronização de diretório LDAP

Para organizações com login LDAP (#33), agende `manage.py sync_directory --all --max-deactivations <N>`: como um job periódico do agendador, quando houver um, ou num cron do host que rode o comando no container `web` (`docker compose exec web python manage.py ...`), com o mesmo ambiente e a mesma chave `IDENTITY_PROVIDER_ENCRYPTION_KEYS` do `web`. Rode antes `--dry-run --format json` para conferir o efeito. Um código de saída diferente de zero indica que alguma organização abortou (diretório vazio, erro de busca ou limite de desativações) sem gravar; o relatório traz só contagens e UUIDs ([autenticação](authentication-sso.md#sincronização-do-diretório-33)). Exemplo de crontab diário do host, no diretório do projeto Compose:

```sh
30 3 * * * cd /caminho/do/projeto && docker compose exec -T web python manage.py sync_directory --all --max-deactivations 50
```

### Reverificação de domínios

Organizações que admitem por domínio de email verificado (#28), e as que servem o endereço próprio num domínio comprovado (#488), dependem do registro TXT continuar publicado; o mesmo comando reverifica os dois. Agende `manage.py verify_domains --recheck` uma vez por dia, como a [sincronização de diretório](#sincronização-de-diretório-ldap): um job periódico do agendador, quando houver um, ou um cron do host com `docker compose exec -T web python manage.py verify_domains --recheck`. O comando consulta o DNS fora das transações (3 s por domínio) e imprime só contagens; três falhas seguidas suspendem a admissão por aquele domínio ([autenticação](authentication-sso.md#domínio-de-email-verificado)).

### Worker de jobs e agendador

O worker (`manage.py run_worker`) e o agendador de periódicos (`manage.py run_scheduler`) são os serviços `worker` e `scheduler` dos arquivos Compose, com a mesma imagem, ambiente e volumes do `web` (#40). Notificações por email e push, antivírus de anexos, cota, webhooks, consumidores de eventos e as retenções dependem deles.

| Momento | O que o agente faz |
|---|---|
| `drain` (antes do backup e das migrations) | Pede `stop` ao `web` e depois a `worker` e `scheduler`. O SIGTERM termina o job atual e sai sem reivindicar outro; dê ao worker um `--grace` do inicializador (e um `stop_grace_period` do container) maior que o `timeout_s` dos seus jobs |
| `start` (depois do cutover) | Pede `restart` ao `web` no release novo e depois a `worker` e `scheduler`: o worker sobe com o código do release novo |

### Primeira partida pelo agente (containers)

Num deployment em container, ninguém instala o core à mão (#652): na primeira partida, o agente instala uma **release publicada**. A imagem do agente é o alvo `agent` do `Dockerfile` (mesmo Python e bibliotecas do runtime, cliente PostgreSQL 18, o agente em `/opt/agent` e os arquivos do projeto em `/opt/project`), e o comando dela é `python -m deployment_agent.entry`, que roda o agente do volume `agent_code` quando uma auto-atualização pôs ali um mais novo, senão o da imagem ([atualizar o agente nos containers](#atualizar-o-agente-nos-containers-772)), e segue em `deployment_agent.bootstrap`:

1. **Configuração**, escrita uma vez a partir das variáveis do container (um `agent.json` existente nunca é sobrescrito; só ganha `agent_root` quando ainda não tem e o volume `agent_code` existe, #772): `agent.json`, `runtime.env`, `migration.env` e `build.env` em `SKELETON_AGENT_PRIVATE` (0600) e o token de controle em `<SKELETON_CONTROL>/agent.token` (0640, gerado uma vez). Obrigatórias: `SKELETON_RUNTIME_DATABASE_URL` e `SKELETON_MIGRATION_DATABASE_URL` (só neste container). O publicador é o oficial, cuja chave pública está versionada em `deploy/release/publishers/skeleton.pub.pem` e vai na imagem do agente: `SKELETON_AGENT_PUBLISHER` (padrão `skeleton`), `SKELETON_AGENT_PUBLISHER_KEY` (padrão `/opt/agent/publishers/skeleton.pub.pem`, caminho absoluto de um PEM) e `SKELETON_AGENT_SOURCE` (padrão `alaorneto/skeleton`, fixado nesse publicador; `none` deixa sem fonte GitHub); um fork troca as três ([usar um fork](updates.md#usar-um-fork)). Opcionais: `SKELETON_CORE_VERSION` (a versão a instalar; padrão a mais nova publicada), `SKELETON_AGENT_RELEASE_FILE` (um pacote de release local, sem rede), `SKELETON_HEALTH_URL`, `SKELETON_PUBLIC_HOST`, os caminhos da instância e as chaves de funcionalidade: `SKELETON_BUNDLED_APPS` e `SKELETON_ENABLE_EXAMPLE_APP`, que mudam as apps instaladas, vão para todo perfil; `SKELETON_BILLING_ENABLED` vai só para o runtime, onde está o keyring da cobrança (no build e nas migrations o check `skeleton.E037` recusaria). `SKELETON_AGENT_CODE` (padrão `/agent/code`, o volume `agent_code`; `none` desliga) vira `agent_root` quando o diretório existe. Falta ou valor inseguro: `missing_bootstrap_variable`, `invalid_bootstrap_path`, `invalid_bootstrap_value`. A configuração gerada usa o backend diretório com o `service_control` de [serviços em containers](#serviços-em-containers-sem-socket-docker).
2. **Instalação inicial** (`install_initial`, também `skeleton-deployment-agent --config … bootstrap [--release-file F] [--version V] [--source S]`), só quando ainda não há release ativo: o pacote de release vem do arquivo ou da fonte (a versão fixada ou a mais nova publicada), é verificado contra `approved_publishers` antes de qualquer extração e precisa trazer o alvo deste servidor (`release_package_required`, `release_target_unavailable`, `package_verification_failed`). O agente monta a geração 0 a partir de `project_root` com o core, o lock e os wheels do pacote; aplica as migrations e o catálogo com o owner; confere o schema; espelha o inventário no banco (`sync_deployment_state`); congela o release; e só então troca o ponteiro ativo. Antes do setup a instância não tem configuração runtime, então essa conferência usa o perfil migration, como a migração do próprio setup.
3. **`serve`**, em toda partida. Com release ativo, a partida não reinstala nada.

Uma partida interrompida não deixa ponteiro ativo: a próxima remove o release parcial (`0-bootstrap-*`) e recomeça (as migrations são idempotentes). Os containers de aplicação esperam (`waiting`) até haver o release e sobem sozinhos.

Com `SKELETON_SETUP_SCHEMA=agent` no web, a etapa "Tabelas do banco" do setup não pede a credencial owner: o agente já migrou, e a etapa só confere o schema com a role de aplicação (`check_deployed_schema`).

### Serviços em containers sem socket Docker

Em containers (Compose, Coolify), o agente controla `web`, `worker` e `scheduler` sem acesso ao Docker (#651): o socket Docker equivale a root no host, e o Coolify gera o próprio projeto Compose, que desfaria o que o agente recriasse. Cada container de aplicação parte pelo **inicializador** `python -m deployment_agent.launcher` (biblioteca padrão apenas), e os dois lados conversam por arquivos em volumes compartilhados:

| Arquivo | Quem grava | Conteúdo |
|---|---|---|
| `<control_root>/<serviço>/request.json` | só o agente (o container monta só leitura) | `{"id", "action", "release", "operation"}`, com `action` `stop` ou `restart`, gravado de forma atômica |
| `<state_root>/<serviço>/state.json` | só o inicializador daquele serviço (o agente monta só leitura) | `{"id", "state", "release", "pid", "heartbeat_at"}`: o último pedido aplicado, o estado `running`, `stopped`, `waiting` (sem release ativo), `failed` (com `reason`) ou `exited` e o sinal de vida (#1003) |

O inicializador resolve o ponteiro do release ativo e recusa um que saia da raiz de releases (`active_release_outside_root`) ou que não tenha `.venv` (`active_release_incomplete`); executa o comando em sessão própria (`start_new_session=True` em POSIX) com o virtualenv e o ambiente que o agente dá a um release (`SKELETON_PROJECT_ROOT`, `SKELETON_DEPLOYMENT_INVENTORY`, `STATIC_ROOT`, `PYTHONPATH`), trocando `{release}`, `{venv}` e `{python}` no comando, e tira `MIGRATION_DATABASE_URL` do ambiente do processo filho. Falha de execução (`OSError` ao subir o processo) é registrada e publicada como `failed` (`exec_failed`). Com `--wait-for-agent` (cluster, #681), ele não inicia o release do ponteiro por conta própria na partida inicial do container: publica `waiting` (`reason: agent`) até o agente local pedir `restart`, o que o agente faz depois de conferir que o nó roda o release do cluster. O `state.json` persiste também `wanted` (`running`/`stopped`): após queda e reinício do container sob `--wait-for-agent` (#916), se o último pedido aplicado coincide com o `request.json` de `restart` e `wanted` era `running`, o inicializador retoma o serviço sozinho; além disso, o seguidor reconcilia serviços em `waiting (agent)` fora de manutenção a cada heartbeat. Sem release ativo, espera (`waiting`) e sobe assim que houver um. Cada pedido é aplicado uma vez só (pelo `id`): `stop` manda SIGTERM ao grupo de processos (`os.killpg` em POSIX, sem órfãos), espera `--grace` segundos (depois SIGKILL no grupo) e fica parado, também depois de o container reiniciar; `restart` para o filho e sobe o release que o ponteiro indica agora. Um pedido malformado vai para o log e é ignorado. Um filho que termina sozinho encerra o inicializador com o código dele, e vale a política de reinício do container.

```sh
python -m deployment_agent.launcher --service worker --control /control/services --state /control-state \
  --releases-root /releases --active /releases/current --grace 300 \
  -- {python} manage.py run_worker --queues default
```

No agente, a chave obrigatória `service_control` (`control_root` e `state_root` absolutos e diferentes, `timeout` positivo em segundos; senão `invalid_service_control`) é o único caminho do ciclo de vida dos serviços. Os passos de uma operação gravam um pedido por serviço e só seguem quando todos confirmaram, sempre com o mesmo mapeamento:

| Passo | Pedido | Recusa |
|---|---|---|
| `drain` e `stop` | `stop` ao `web` | `drain_failed`, `stop_failed` |
| `restart` | `restart` ao `web`, no release novo | `restart_failed` |
| `worker_stop` | `stop` a `worker` e `scheduler` | `worker_stop_failed` |
| `worker_restart` | `restart` a `worker` e `scheduler`, no release novo | `worker_restart_failed` |

**Serviço fora do ar (#1003).** Uma thread do inicializador regrava o `state.json` com `heartbeat_at` (segundos do relógio) a cada 5 s, também enquanto espera o filho parar. Quando o último sinal tem mais de 20 s (ou, sem `state.json`, depois de 20 s de espera), o container do serviço não está rodando, e o agente não espera o prazo inteiro: um `stop` conta como feito (o pedido fica em `request.json` e o inicializador o aplica quando o container subir), e um `restart` falha na hora com `service_not_running`. Um serviço vivo e lento continua com o prazo inteiro, e um inicializador anterior, sem `heartbeat_at`, também. Nos arquivos Compose, `worker` e `scheduler` dependem só de `agent: service_started` (no sandbox, também do PostgreSQL e do Redis), nunca da saúde do `web`, que fica parado de propósito durante a manutenção: um *Redeploy* nessa hora sobe os dois. O `stop_grace_period` de cada serviço fica acima do `--grace` do inicializador (45 s para `web` e `scheduler`, 330 s para o `worker`), e o healthcheck do `agent` conecta no socket de controle, em vez de só conferir que o arquivo existe.

O subcomando `control` faz o mesmo pedido à mão (`skeleton-deployment-agent --config /agent/private/agent.json control stop worker scheduler`, ou `control restart web --release <release>`) e falha com `service_control_timeout`, `service_control_failed` ou `service_not_running`; sem `service_control`, `service_control_not_configured`. Nenhum passo executa linha de comando vinda da configuração ou do pacote.

Ninguém recebe privilégio Docker: o agente só pede parar e reiniciar os serviços de aplicação, e o container de aplicação só lê o volume de releases e o próprio diretório de controle.

**Recuperação manual** (agente indisponível, com o operador conduzindo): pare o worker e o agendador **antes** de `migrate` e suba-os depois do restart do web:

```sh
docker compose stop worker scheduler
# migrate, sync_table_catalog, check_skeleton_schema, restart do web
docker compose start worker scheduler
```

Um worker que morreu no meio de um job deixa o lease vencer: o próximo worker recoloca o job na fila uma vez (`lease_expired`). Para conferir a fila, use `manage.py check_jobs`:

```sh
python manage.py check_jobs --max-lag 300 --max-dead 0 --require-worker
```

O comando imprime só contagens (`due`, atraso do job vencido mais antigo, `dead`, workers vivos e sem heartbeat) e sai com 1 quando o atraso passa de `--max-lag` segundos, quando há mais jobs esgotados que `--max-dead` ou quando `--require-worker` não encontra worker com heartbeat recente. Use-o num probe do container; o `compose.yaml` o usa como healthcheck do `worker`.

A tela `/platform/jobs/` mostra a fila e os jobs esgotados; veja [jobs](jobs.md#operar-a-fila-platformjobs). A retenção dos jobs (`SKELETON_JOB_SUCCEEDED_RETENTION_DAYS`, padrão 7, e `SKELETON_JOB_DEAD_RETENTION_DAYS`, padrão 30) roda como job periódico global.

Ao receber `SIGTERM` (ou `SIGINT`), o agente para de aceitar requisições, espera a operação em curso chegar ao estado final e sai (#280). Os tratadores são instalados antes de o socket de controle existir: um sinal recebido enquanto ele é criado também leva a essa parada ordenada, sem deixar o socket no disco (#616). O `stop_grace_period` do serviço `agent` (30 min nos arquivos Compose) precisa ser pelo menos o `command_timeout` configurado (padrão 1800 s). Se o Docker matar o processo antes, a operação aparece como `interrupted` na próxima partida, com a manutenção ativa, e segue o procedimento de recuperação. O socket nasce no máximo `0660` (a `umask` é restringida só durante a criação), e um cabeçalho `Authorization` com qualquer byte responde 401, nunca 500.

O socket é `0660`, no grupo do processo do agente; use `socket_gid` numérico se o grupo web for diferente. Só o grupo de controle pode ler o token e atravessar o diretório do socket. O status independente é opcional:

```json
{
  "status_http": {
    "host": "127.0.0.1",
    "port": 9081,
    "public_url": "https://app.example.org/deployment-status"
  }
}
```

Esses campos são adicionados ao JSON principal. O proxy encaminha **somente** `/deployment-status/` ao listener local, não ao Django; não registra query strings/tickets. Links `status_url` são read-only, vinculados a uma operação e expiram em cinco minutos. A API de controle Unix renova links; `revoke-status-tickets` revoga todos os tickets antigos. O listener não tem endpoints de execução/recuperação.

**Página de manutenção nos containers (#1006).** Durante uma atualização, o agente para o serviço `web`, mas o container continua de pé com o inicializador. Com `--maintenance-bind 0.0.0.0:8000` (o mesmo endereço do `--bind` do gunicorn, ligado nos dois arquivos Compose), o inicializador responde nessa porta enquanto o serviço está parado ou esperando: qualquer caminho recebe 503 com `Retry-After: 30` e uma página de manutenção em HTML simples (sem script, recarrega a cada 15 s), e `/deployment-status/` devolve o andamento em JSON. Assim, quem abre o site vê a página de manutenção em vez do 503 do proxy, e o proxy não precisa de rota nova. O conteúdo vem de `status.json`, que o agente regrava a cada etapa em `service_control.control_root` (montado só leitura nos containers de aplicação): a etapa, o estado da operação, o rollback automático em andamento ou feito (#999) e o horário, nunca o código do erro, um caminho ou um segredo. A página traduz isso numa frase (atualização em andamento, voltando sozinha para a versão anterior, desfeita, concluída ou esperando uma decisão do administrador da plataforma) e traz o link "Sou administrador" para o [console de resgate](#console-de-resgate-1228); o motivo da falha fica no `journal`, na tela de atualizações e no console. O listener não registra requisições e solta a porta antes de o inicializador subir o gunicorn. Ele só aceita `GET`, `HEAD` e `POST` (qualquer outro método responde 501), e um `POST` fora de `/deployment-rescue/` recebe a mesma página 503, sem que o corpo seja lido. O `status_http` acima continua opcional e é independente disso.

**O console de resgate pelo inicializador (#1229).** Com o serviço web parado, o inicializador repassa `GET` e `POST` de `/deployment-rescue/` ao agente (`deployment_agent/rescue_proxy.py`, só biblioteca padrão, copiado para `/opt/launcher` na imagem): fala com o socket de `SKELETON_AGENT_SOCKET` usando o token de `SKELETON_AGENT_TOKEN_FILE`, que o container web já monta só para leitura. Ele aceita apenas formulário `application/x-www-form-urlencoded` de até 64 KiB, envia ao agente só o cookie do console e se a requisição chegou por https (`X-Forwarded-Proto`), e devolve do agente só o status (200, 303, 403, 404 ou 503), `Location`, `Set-Cookie`, a `Content-Security-Policy` e o HTML, com `Cache-Control: no-store`. Não decide nada, não guarda nada e não conhece as ações: tudo isso fica no agente, que pode ser trocado por um corrigido sem imagem nova. Sem resposta do agente, mostra um aviso 503. Uma imagem anterior a este recurso não tem o repasse nem o link.

### Upload, plano aprovado e execução

**Pré-requisitos:** agente inicializado e ativo, pacote assinado por chave aprovada, geração conhecida e armazenamento privado para respostas. **Procedimento:** enviar artefato → examinar o plano → aprovar o vínculo exato de ID/digest/geração → acompanhar a operação. O digest é o resumo criptográfico que identifica bytes; copiar só a versão ou o nome do arquivo não identifica o pacote.

Com o daemon `serve` ativo, os demais comandos online usam sua API autenticada, dentro do container `agent` (`$AGENT` e `$CONFIG` como em [agente independente de deployment](#agente-independente-de-deployment)). Salve as respostas em diretório privado externo ao release; não edite um plano aprovado:

```sh
AGENT_CONTAINER=$(docker ps -q --filter label=com.docker.compose.service=agent)
AGENT="docker exec -i $AGENT_CONTAINER python -m deployment_agent.entry"  # The agent the daemon runs (#990).
CONFIG=/agent/private/agent.json
$AGENT --config "$CONFIG" inventory
# /import: um diretório montado só leitura no serviço agent, com o pacote a enviar.
$AGENT --config "$CONFIG" upload /import/notes-1.0.0.skapp
# Use o digest retornado por upload, não o hash de manifest.json.
$AGENT --config "$CONFIG" preview install --artifact "$ARTIFACT_DIGEST"
# Leia files/resources/migrations/impact e registre id, digest e generation do plano.
# OPERATION_UUID, ACTOR_UUID e REQUEST_UUID são UUIDs reais do operador/solicitação.
$AGENT --config "$CONFIG" submit --plan-id "$PLAN_UUID" \
  --plan-digest "$PLAN_DIGEST" --generation "$GENERATION" \
  --operation-id "$OPERATION_UUID" --actor-id "$ACTOR_UUID" --request-id "$REQUEST_UUID"
$AGENT --config "$CONFIG" operation "$OPERATION_UUID"
$AGENT --config "$CONFIG" journal
```

`submit` apenas entrega uma solicitação assíncrona. **Sucesso final** exige `state=succeeded`, `stage=ready` e geração/core reais em `/health/release/`; exit code de envio ou estado `queued` não bastam.

O vínculo aprovado reúne `plan_id`, `plan_digest`, `generation`, `operation_id`, `actor_id` e `request_id`. Reenviar exatamente esse vínculo retorna a mesma operação; trocar valores conflita. Se a confirmação de recebimento se perder, consulte o status da operação. Um reenvio explícito deve conservar os seis valores originais, sem novo preview, nova aprovação ou substituição pela geração atual. Na interface, o reenvio mantém o `request_id` lógico da aprovação; a nova request HTTP tem seu próprio identificador na auditoria. Sem vínculo original durável, consulte status/journal e falhe fechado: não invente outra aprovação. O reenvio aparece para uma entrega que falhou (`submission_failed`) e também para uma aprovação que ficou `approved`/`awaiting_agent` por mais de 2 minutos sem retorno do agente; uma aprovação recente não pode ser reenviada. A falha de entrega fica no log como `deployment.submission_failed`, só com o UUID da operação, a classe do erro e, quando o agente recusou, o código da recusa (`reason_code`, do vocabulário fechado do agente, como `recovery_or_operation_pending` ou `stale_approval`), que a página da operação também mostra como código para o suporte (#1338). O web espera o agente no máximo 10 s nas leituras de estado (`inventory`, status da operação, ticket de acompanhamento) e 30 s na entrega do plano aprovado; upload, preview e catálogo usam o prazo do cliente, e a consulta do plano em preparação usa os mesmos 10 s das leituras. A página da operação consulta o agente sem travar a linha e só a trava para gravar o estado reconciliado (#250).

Um plano/geração antigo é rejeitado para uma nova submissão. O preview prepara ambiente isolado e carrega o grafo Django real, mas não aplica migrations. Hashes e estado das migrations são novamente conferidos na execução e após drenar os escritores.

**A prévia é assíncrona (#298).** `POST /preview` faz só as conferências rápidas (formato, alvos, journal, ponteiro ativo, deriva dos arquivos, preflight, regras por ação e dependências) e responde em poucos segundos com `{"id": "<uuid>", "state": "preparing"}`. A cópia do projeto, a extração dos pacotes, o virtualenv, o `pip install`, os checks, e o `collectstatic` rodam numa thread do agente, que toma o lock de novo e repete as conferências antes de começar. `GET /plans/<uuid>` responde `preparing`, `ready` (com o plano) ou `failed` (com `error` e, nos problemas de dependência, `details`); nunca devolve inventário, hashes dos arquivos nem o release anterior. Os erros de dependência continuam síncronos: `POST /preview` responde 409 `dependency_unsatisfied` com `details`, e a tela de sugestões é a mesma. Enquanto um plano está `preparing`, outra prévia, `submit` e `prune` recebem 409 `recovery_or_operation_pending`; `submit` de um plano `preparing` ou `failed` recebe 409 `plan_not_ready`. Uma preparação que falha remove o release parcial. Se o agente reiniciar no meio dela, o plano vira `failed` com `agent_interrupted` e o release parcial é apagado, sem marcador de manutenção: a preparação não toca o release ativo. Planos gravados antes desta versão, sem `state`, valem como prontos.

Na tela, "Conferir a atualização" leva a uma página que acompanha a prévia (sem JavaScript, por `<meta http-equiv="refresh">`) e só lê o estado. Quando o plano fica pronto, a mesma página oferece "Aprovar e iniciar" e "Guardar para depois" (POST, com autenticação recente): os dois criam o `DeploymentOperation` ou reabrem o que já existe para o plano, e só o primeiro o envia ao agente, preso ao digest que a página mostrou; um digest diferente é recusado ([#1492](https://github.com/alaorneto/skeleton/issues/1492)). A CLI `preview` consulta o plano a cada 2 s e imprime o plano final; uma falha sai no stderr com código 1.

**Planos que não rodam (#821).** Um `DeploymentOperation` em `preview` (na tela, "Aguardando aprovação") que nunca vai ser aprovado é encerrado sem passar pelo agente, num destes estados:

- `superseded` ("Substituída"): `record_preview` gravou um plano novo que muda os mesmos componentes. O escopo de um plano são os componentes dos pacotes pedidos (`plan["artifacts"]`, o núcleo em `core_update`) e as apps retiradas (`plan["app_ids"]`), nunca `plan["components"]`, que é o inventário-alvo inteiro.
- `stale` ("Vencida"): a instalação mudou desde a prévia. Isso acontece quando um plano gravado é de geração mais nova ou quando `reconcile_operation` vê uma operação chegar a `succeeded`; as prévias de geração anterior são vencidas. A tela da operação também compara a geração com a do inventário e não oferece aprovação a uma prévia vencida, sem gravar nada no GET.
- `discarded` ("Descartada"): o operador descartou (`discard_preview`, POST `updates/operations/<id>/discard/` com CSRF, autenticação recente, `updates.operate` e a revisão da linha; revisão velha ou estado diferente de `preview` recebem `ConcurrentUpdate`).

A mudança de estado sai na auditoria pelos triggers, como qualquer escrita do `DeploymentOperation`. O arquivo do plano no agente continua sendo podado pelo `prune`. O histórico e a visão geral escondem esses três estados por padrão.

O link do canal de acompanhamento de um plano aguardando aprovação é pedido ao agente só no clique, por POST em `updates/operations/<id>/status-link/` (CSRF, autenticação recente, `updates.operate`), que redireciona ao endereço do ticket. Abrir a página não emite ticket (#823).

**Compatibilidade:** o agente precisa estar na linha do núcleo de destino ou acima: a prévia recusa com `agent_update_required`, e o [guia de atualização](updates.md#atualizar-o-agente) mostra como atualizá-lo. Um núcleo novo com agente antigo de antes da prévia assíncrona recusa a prévia com "Deployment agent is older than this core."; um núcleo antigo com agente novo trata `{id, state}` como resposta inválida e mostra o erro, sem efeito colateral.

```sh
$AGENT --config "$CONFIG" preview update --artifact "$NEW_APP_DIGEST"
$AGENT --config "$CONFIG" preview uninstall --app-id notes
$AGENT --config "$CONFIG" preview reinstall --artifact "$REINSTALL_DIGEST"
$AGENT --config "$CONFIG" preview core_update --artifact "$NEW_CORE_DIGEST"
# Para atualização conjunta, repita --artifact; para retirada conjunta, --app-id.
# Cada preview exige novo submit com seu próprio id/digest/generation.
$AGENT --config "$CONFIG" check-updates
$AGENT --config "$CONFIG" fetch-release notes 1.1.0 platform-stable
```

IDs de app são os `app_id` dos manifests, não labels Django.

**Digest divergente aceito (#1139).** Quando o pacote baixado de uma fonte não tem o digest do índice, `POST /catalog/fetch` (e o download de um `plan-set`) verifica o pacote inteiro sem guardá-lo: assinatura e publicador (`package_verification_failed`), quem pode assinar o tipo (`publisher_not_allowed_for_kind`) e identidade com o índice (`catalogue_artifact_identity_conflict`) recusam como antes, sem opção. Um pacote verificado responde 409 `catalogue_artifact_hash_conflict` com `details` `[{code, component, version, publisher, expected_digest, found_digest, size, source_id, overridable: true}]`. A nova tentativa leva `accept_digest` (o digest encontrado) e `actor_id` no corpo de `/catalog/fetch`: o agente baixa de novo, recalcula o digest e só guarda o pacote se ele for igual ao aceito; outro digest volta ao mesmo 409 com o novo valor, sem instalar nada. Em `POST /plan-set`, o campo opcional `accept_digests` (`[{component_id, version, digest}]`, até 32, sempre com `actor_id`; outra forma é `invalid_set_request`) vale só para o download do mesmo componente e versão, e `GET /plans/<id>` o devolve em `request.accept_digests`. O aceite fica em `digest-overrides.json` no armazenamento privado do agente (os digests guardados, inclusive o do core dentro de um pacote de release, com quem aceitou, quando e os dois digests, e um histórico das últimas 200 aceitações) e a entrada do componente no inventário ganha `digest_override = {expected, accepted, actor_sysid, at}`; uma versão nova do componente a remove. Num cluster, os seguidores recebem o pacote pela origem registrada no primário com o digest aceito, como qualquer outro. `POST /agent/update` recusa um pacote de release aceito assim (`agent_update_digest_not_indexed`). Um agente anterior a esta versão recusa o campo novo (`invalid_catalogue_selection`) e continua recusando o digest divergente.

**Dependências entre apps.** Antes de copiar o projeto ou extrair qualquer pacote, a prévia resolve o conjunto resultante: inventário atual, mais os pacotes do plano, menos as apps em retirada. As falhas têm códigos próprios e vêm com detalhes (`details`: app, dependência, faixa exigida, versão encontrada), que o admin mostra em linguagem do operador:

| Código | Quando | O que fazer |
|---|---|---|
| `dependency_unsatisfied` | Falta uma dependência, a versão ficou fora da faixa de uma app instalada, há ciclo ou conflito. | Incluir a dependência no plano, escolher outra versão ou ajustar o manifesto. |
| `installed_dependents` | A retirada deixaria apps instaladas sem uma dependência. | Retirar os dependentes no mesmo plano ou manter a app. |
| `not_installed_use_install` | Um `update` não atualiza nenhuma app instalada. | Usar `install`. |
| `target_runtime_incompatible` | `compatibility` não aceita o core, o Python ou o Django do alvo. | Publicar um release compatível. |
| `instance_requirements_unmet` | Falta na instância algo que uma app do alvo exige ([requisitos e configuração](#requisitos-e-configuração-1545-1546)). | Definir o que falta e conferir de novo. |

Um `update` pode trazer apps novas junto, desde que atualize ao menos uma app instalada. É assim que uma dependência nova entra num plano de atualização.

Para uma dependência faltante ou fora da faixa, a prévia sugere releases compatíveis dos catálogos já verificados por `check-updates`: a faixa exigida e o ambiente-alvo filtram as entradas, e as mais novas vêm primeiro. Nada é baixado sem escolha do operador. No admin, as sugestões marcadas ("Incluir selecionados no plano", #1155) são baixadas uma a uma pelo mesmo caminho de `fetch-release`, e uma única prévia é refeita com todas elas; uma dependência instalada fora da faixa é uma atualização e troca a ação para `update` (um plano `core_update` continua `core_update`). O plano resultante passa pela confirmação normal.

**Suítes no inventário (#1140).** O inventário ganha a seção opcional `suites`: `{<suite_id>: {version, digest, publisher, name, description, documentation_root, configuration, icon, compatibility, dependencies, conflicts, members: {required, optional}, origin}}` (`digest` é o do `.sksuite`; `digest_override` como nas apps, #1139; `members` na ordem do manifesto da suíte, com os opcionais escolhidos; `icon` é a geometria reconstruída do ícone assinado, nunca o arquivo original, #1149), e cada entrada de app membro leva `suite_id`. O núcleo registra cada suíte no `SuiteManifest` ao iniciar e `sync_deployment_state` grava a linha `kind=suite` de `ComponentInstallation` e o `suite_id` dos membros (#1149). Só uma diretiva de suíte do plano escreve a seção: instalar ou atualizar confere que cada membro (obrigatório ou opcional escolhido) está no alvo na versão e no digest que o `.sksuite` fixa (`suite_member_missing`, `suite_member_digest_mismatch`, `suite_member_not_declared`) e que um membro que deixa a suíte foi retirado ou mantido avulso (`suite_member_dropped`); remover exige todos os membros retirados (`suite_member_kept`). Fora disso, um pacote ou uma retirada de membro sem a diretiva da sua suíte é recusado com 409 `suite_member` (`details`: `suite_id`, `name`, `component`) em `/preview`, `/plan-set` e no release, antes de qualquer plano. `POST /preview` com o digest de um `.sksuite` entre os pacotes (ação `install` ou `update`) vira o plano da suíte com os membros enviados. O plano pronto lista em `suites` o que faz com cada suíte (`operation` `install`, `update` ou `uninstall`, versões, membros e os mantidos avulsos), dentro do digest aprovado. Os seguidores de um cluster recebem as diretivas em `release_inputs.suites` e baixam o `.sksuite` como os outros pacotes. O startup lê a seção (`DeploymentInventory.suites`) e recusa um inventário em que um membro e a suíte não se apontem (falha fechada).

**Plano escolhido no catálogo (#1091).** `POST /plan-set` (CLI `preview-set`) prepara um plano a partir de uma escolha, nunca de um conjunto: o corpo é fechado, com `kind` e só os identificadores daquele tipo (textos de até 128 caracteres; outro campo responde `unknown_fields`, outra forma `invalid_set_request`). `core_step` (`version`, `source_id`, `scope` `required` ou `all`) precisa ser o primeiro passo do caminho atual do core (`set_step_not_first`) e leva o core com as `apps` do passo, ou com `apps_all` (`set_unavailable` quando esse conjunto não fecha), numa ação `core_update`; `app_install` (`component_id`, `version`, `source_id`) instala a app com as dependências (`already_installed_or_wrong_action` para uma app já instalada); `apps_update_all` usa `apps_update_all` (`nothing_to_update` quando vazio); `suite_install` (`suite_id`, `version`, `source_id`, opcional `optional`: os membros opcionais escolhidos) instala ou completa a suíte; `suite_update` (os mesmos, mais `keep`: membros que a versão nova deixa e ficam avulsos) move a suíte instalada e todos os membros para a versão nova (`suite_not_installed`, `downgrade_forbidden`); `suite_uninstall` (`suite_id`) retira todos os membros numa ação `uninstall` (`installed_dependents` quando algo de fora depende de um deles ou da suíte). Numa suíte de um índice v4 (#1148), o plano guarda `request.suites` e a thread de preparação baixa e confere primeiro cada `.sksuite` (assinatura, publicador, membros e digests fixados) e depois confere cada pacote de membro contra ele (`suite_member_digest_mismatch`, `suite_member_not_declared`, `suite_member_version_mismatch`, `suite_member_extra`); cada suíte vira uma diretiva em `request.suite_plan` (`{suite_id, artifact, optional, keep}`, ou `{suite_id, remove: true}`), e os membros que saem vão em `request.app_ids`. No resolvedor, uma suíte assinada é um componente do conjunto que depende de cada membro na versão exata (#1140): `apps_update_all` e `core_step` movem a suíte inteira, as mudanças trazem `kind` (`app` ou `suite`) e uma dependência declarada de uma suíte a puxa para o plano. `POST /upload` aceita também um `.sksuite` (verificado e guardado como os outros pacotes). Sem conjunto, a resposta é 409 `set_unsatisfiable` com os problemas do resolvedor em `details`; uma seleção que não existe no cache é `invalid_catalogue_selection`. O agente recalcula tudo a partir dos índices verificados no cache, recusa um core acima da linha do agente (`agent_update_required`) antes de baixar qualquer coisa e grava o plano `preparing` com `request.fetch` (`{component_id, version, source_id}` de cada pacote), `request.set` (a escolha e as mudanças) e `progress` (`{fetched, total}`). A thread de preparação baixa cada pacote por `fetch_release` (mesmas verificações de assinatura, digest e identidade; um pacote já em `uploads/` não é baixado de novo), atualiza `progress` e só então faz a prévia completa, igual à de `/preview`; uma falha de download deixa o plano `failed` com o código. `GET /plans/<id>` expõe `request.fetch`, `request.set` e `progress`. Num cluster, o pedido feito a um seguidor é executado pelo primário, como `/preview`. Na prévia manual, uma app que o core alvo não roda mais (`incompatible_platform`) recebe sugestões das versões dela que rodam, e incluí-las no plano mantém a ação `core_update`.

O inventário grava as apps em ordem de dependência e registra em `runtime` as versões de Python e Django do alvo. `check-updates` usa essas versões, e não as do processo do agente, para marcar releases como `incompatible`.

**Pacote de release no upload (#495).** `upload` (POST `/uploads`) aceita também um pacote de release. O agente o verifica inteiro (assinatura, inventário, locks e o core embutido, com o mesmo publicador e versão), guarda o pacote e o pacote do core que veio dentro em `uploads/` (0400; reenviar o mesmo arquivo devolve a mesma resposta) e, quando o pacote traz o alvo deste servidor, registra o ambiente do publicador. A resposta é `{"digest", "kind": "release", "manifest", "core": {"digest", "manifest"}, "target", "agent": {"version"}}`; `target` é `null` quando o pacote não traz a plataforma do servidor (ou o agente não consegue determiná-la). O plano usa o `core.digest`, como qualquer pacote de core; na tela, enviar um pacote de release abre "Preparar plano" já com a ação "Atualizar núcleo". Um pacote de componente responde como antes, mais `kind`. O mesmo core com outro conjunto de dependências é recusado com 409 `release_environment_conflict` (o publicador publica outra versão); um pacote não verificável responde `package_verification_failed` e nada fica guardado. O plano traz `dropped_dependencies`: as distribuições do `requirements.lock` do release ativo que o release novo deixa de instalar, mostradas na prévia como "Dependências que deixam de ser instaladas".

**Uma linha por vez (#493).** O agente recusa atualizar o core pulando uma linha minor, qualquer que seja o `from_versions` que o publicador declarou: de `0.5.2`, a prévia de um `core_update` para `0.7.0` falha com 409 `version_jump_forbidden`, mesmo que o pacote aceite `>=0.1.0`. A regra é do lado de quem instala, vem depois de `unsupported_core_upgrade` e `downgrade_forbidden` e vale só para o core; apps seguem só o `from_versions` delas. Correções podem ser puladas: de `0.5.2` para `0.6.4` passa direto; de `0.9.x` o próximo passo é `1.0.x`. A chave `allow_version_jumps: true` do arquivo do agente desliga a regra numa emergência (padrão `false`; um valor que não seja booleano recusa a configuração com `invalid_boolean_setting`); ela não existe na tela nem numa requisição.

**Caminho de atualização.** `check-updates` (POST `/catalog/check`) devolve, além de `sources` e `releases`, a chave `paths`: para o core e para cada app instalada que não seja `project-local`, `{component_id, kind, installed, latest, steps, blocked}`. `steps` é a sequência de versões a aplicar, um passo (prévia, confirmação, manutenção, backup, migrations e cutover) por vez: em cada ponto o agente escolhe a maior versão compatível que aceita a versão alcançada (e, no core, que está na mesma linha ou na seguinte). `blocked` diz por que o caminho não chega a `latest`: `missing_intermediate_release` (falta um release de uma linha intermediária), `incompatible_runtime` (nenhuma versão mais nova serve ao runtime) ou, no core, `apps_incompatible` (#1090: um núcleo mais novo é alcançável, mas falta versão compatível de alguma app instalada; `blocking` traz `{version, problems}` com até 64 problemas do resolvedor, como `no_compatible_release`). No core, cada passo (e cada passo de `targets`) traz também `apps`, as mudanças mínimas das apps para aquela versão (`{component_id, version, action, installed, source_id, digest}`, `action` `update` ou `install`), e `apps_all`, as versões mais novas compatíveis (`null` quando esse conjunto não fecha); o estado das apps avança passo a passo. A resposta traz ainda `apps_update_all` (`{apps, problems}`: o conjunto mais novo das apps instaladas compatível com o núcleo instalado) e `suites` (as suítes dos índices v3 e v4, uma por fonte e `suite_id`, na versão mais nova que instala: `{suite_id, version, source_id, name, description, notes, state, members, extra, problems}`, com `state` `installed`, `partial`, `available` ou `incompatible`). Para o resultado sem consultar a rede, `update-status` (GET `/updates/status`) lê a última consulta (`checked_at` e `sources`, `null` e `[]` antes da primeira) e recalcula `releases` e `paths` contra o inventário atual, a partir dos índices já verificados no cache, que são verificados de novo a cada leitura: um cache adulterado ou vencido não oferece nada e não derruba as outras fontes.

**Passo a passo pela tela (#500, #822).** "Atualizações da plataforma" mostra a última consulta (`update-status`, sem rede) e, para o core, a versão instalada, a mais nova e a lista ordenada de passos do caminho; só o primeiro passo tem botão (os seguintes aparecem como "Depois: versão <versão>"): "Conferir a atualização" (no primeiro cartão) e "Conferir só o necessário" (POST `updates/set/`, `kind=core_step` com `scope` `all` ou `required`, #1092). `updates/set/` exige `updates.operate`, autenticação recente e CSRF, aceita só `kind` e os identificadores daquele tipo (formulário fechado) e devolve a prévia do plano que o agente prepara por `/plan-set`; num passo do core, o pacote do core é buscado antes, sozinho, para que um passo que exige agente novo o atualize primeiro e, depois da espera, peça o mesmo conjunto. "Atualizações de aplicativos" mostra o mesmo para cada app, além das apps publicadas que a instância ainda não tem. "Verificar agora" consulta as fontes de novo e volta à área que pediu; o GET antigo de `updates/available/` redireciona à área da plataforma. Um bloqueio aparece em texto: `missing_intermediate_release` ("Falta publicar uma versão intermediária") ou `incompatible_runtime` (nenhuma versão mais nova serve ao Python ou ao núcleo desta instalação); com passos e bloqueio, o caminho para no último passo possível. As versões do núcleo publicadas ficam em "Detalhes técnicos", recolhido, e o agente recusa o que estiver fora do caminho (`version_jump_forbidden`, mostrado em texto). Preparar um passo do core que exige um agente de linha mais nova atualiza o agente primeiro quando `agent_root` está configurado e segue sozinho, pela página de espera, para o plano do núcleo (#773); sem `agent_root`, mostra "Atualize o agente primeiro" com as instruções do leiaute (#775), e depois do reinício o passo é preparado de novo. Ao fim de uma operação bem-sucedida, a página da operação mostra, em "Depois desta", o próximo passo (ou que não há mais atualizações pendentes). Cada passo continua sendo uma operação completa: prévia, confirmação, manutenção, backup, migrations e cutover; não há aplicação automática. Buscar de novo uma versão que já está em `uploads/` não baixa nada: os bytes guardados passam pela mesma verificação do upload.

Na listagem, uma entrada do **core** é comparada só com o core instalado (`compatibility.skeleton`) e com o Python do runtime: o release do core traz o próprio Django, então a faixa `compatibility.django` dele não é comparada com o Django instalado hoje. A prévia continua conferindo tudo contra o runtime alvo. As entradas de apps seguem comparando as três faixas.

```sh
$AGENT --config "$CONFIG" update-status
```

Retirada não usa `migrate zero`: preserva schema, AppInstallation/configuração, ACLs/auditoria e o pacote assinado. As migrations históricas são copiadas byte-exact para archives sem modelos/rotas/hooks; apenas migrator carrega os labels. Preview rejeita imports de negócio retirado, histórico alterado e qualquer migration histórica retida ainda não aplicada. Reinstalação confere identidade/histórico/schema e deixa reativação organizacional explícita. Downgrade é recusado.

Atualização/reinstalação não transforma configuração de tenants: mudança incompatível de `runtime.configuration_fields` é bloqueada com `configuration_upgrade_requires_review`; `runtime.default_enabled` é ignorado em todo núcleo publicado (0.1.0 em diante). Publique um release com contrato compatível ou realize primeiro procedimento de evolução versionada revisado; o agente não substitui configuração persistida por defaults novos nem ativa organizações silenciosamente.

`catalogue_sources` é uma lista opcional de fontes fixas do operador, por exemplo `{"id":"platform-stable","path":"/agent/private/catalog/index.json","channels":["stable"]}` ou `{"id":"platform-stable","url":"https://releases.example.org/index.json","channels":["stable"]}`. O índice é assinado, não expirado e monotônico; download HTTPS fica na mesma origem, sem redirects. Sem fontes configuradas a consulta retorna listas vazias, não uma alegação de atualização. Estados `available`, `incompatible`, `current` e source `unavailable` são distintos. Cada fonte tem no máximo uma de `path`, `url` ou `github` (duas juntas são `invalid_catalogue_sources` na carga; nenhuma deixa a fonte `unavailable` com `invalid_catalogue_source` na consulta).

**Fonte GitHub (#498).** `{"id": "skeleton", "github": "alaorneto/skeleton", "publisher": "skeleton", "channels": ["stable"], "private": false}` lê o índice `skeleton-index.json` do release mais recente do repositório (o oficial ou um fork) e baixa os pacotes pela API. `publisher` é obrigatório, tem de estar em `approved_publishers` e fica **fixado** na fonte: um índice assinado por outro publicador, mesmo aprovado para outra coisa, deixa a fonte `unavailable` com `catalogue_publisher_mismatch`. A integridade não depende do GitHub: o índice é assinado e cada entrada fixa o SHA-256 e a assinatura do pacote; um repositório comprometido sem a chave do publicador não instala nada. A seção opcional `github` da configuração ajusta a API e o download:

```json
"github": {"api_url": "https://api.github.com", "download_hosts": [".githubusercontent.com"], "token_file": "/agent/private/github-token"}
```

`api_url` é HTTPS, sem usuário, senha, query nem fragmento; `download_hosts` é a lista de hosts para onde o download de um asset pode redirecionar (uma entrada com `.` na frente é sufixo); `token_file` é o arquivo privado (0600, do usuário do agente) com um token de escopo mínimo — leitura de conteúdo só dos repositórios consultados — usado só pelas fontes com `"private": true` e só nas requisições ao host de `api_url`. Ele é opcional e serve de **padrão**: uma fonte privada cadastrada na plataforma pode ter o próprio token (#1043, abaixo), que tem prioridade. Erros de forma: `invalid_github_settings`; uma fonte `private` do arquivo do agente sem `token_file` é `invalid_catalogue_sources`. Um token que o GitHub recusa (401, ou 403 sem limite de requisições) deixa a fonte indisponível com `github_token_rejected`. O cache de uma fonte GitHub é chaveado pelo repositório e pelo publicador, não pelo id: o piso de geração acompanha o repositório, e remover e recadastrar a fonte não o zera. No índice de uma fonte GitHub, `artifact` é sempre `<tag>/<asset>`; outra forma é `catalogue_artifact_path_rejected`.

Uma consulta custa duas requisições por fonte GitHub (o release mais recente e o índice) e um download mais duas; sem token, o GitHub limita a 60 requisições por hora por IP, e o agente não tenta de novo sozinho. Códigos novos: `github_release_not_found` (404 do release), `github_rate_limited` (403 ou 429 por limite), `github_token_missing`, `github_asset_url_rejected` (URL de asset fora do prefixo da API do repositório, ou redirecionamento que não é HTTPS, porta 443 e host da lista, ou um segundo redirecionamento), `source_index_missing` (o release ainda não tem o índice: logo depois de publicar, o workflow de artefatos leva alguns minutos) e `github_asset_missing`; o resto é `catalogue_unavailable`. GitHub Enterprise Server funciona pelas mesmas chaves, mas não é testado.

**Fontes cadastradas na tela (#499).** As fontes têm duas origens: o arquivo do agente (`catalogue_sources`, qualquer tipo) e o passo "Fontes" de `/platform/updates/`, onde quem tem `updates.operate` cadastra e remove repositórios do GitHub (`dono/nome`), escolhendo o publicador entre os aprovados: os ids de `approved_publishers` e os publicadores de aplicativos cadastrados na aba "Publicadores" (#1042). A tela de fontes escolhe só **onde procurar**: ela nunca cadastra `api_url`, hosts de download, caminho nem URL, e as fontes do arquivo aparecem como somente leitura (sem o caminho nem a URL). O agente guarda as cadastradas em `sources.json` no armazenamento privado (0600, escrita atômica sob o lock de deployment), com um histórico das últimas 100 alterações (ator, data, ação), e as consulta depois das do arquivo. Cada escrita guarda também `sources.valid.json` (#1235, o mesmo vale para `publishers.json`): quando a lista deixa de validar, a página continua abrindo com as fontes do arquivo e oferece **Restaurar a última versão válida** (`POST /sources/restore`, `POST /publishers/restore`), que põe o arquivo inválido em `quarantine/` e volta à cópia; sem cópia, a lista recomeça vazia. As recusas têm códigos próprios: `invalid_source`, `source_id_reserved` (id de uma fonte do arquivo), `publisher_not_approved`, `github_token_missing` (repositório privado sem token próprio nem `github.token_file`), `invalid_github_token`, `too_many_sources` (limite de 16) e `source_not_found`.

**Token de leitura por fonte (#1043).** Uma fonte privada cadastrada na tela pode ter o próprio token, num campo só de escrita do cadastro e da edição. O agente o grava em `source-tokens/<id>` (0600, diretório 0700, escrita atômica sob o lock de deployment) e o usa só para aquela fonte, na leitura do índice e no download dos pacotes, sempre só no host de `api_url`; sem ele, vale `github.token_file`. `sources.json` guarda apenas quando o token mudou e por quem (`tokens`), e o histórico marca `"token": "replaced"` ou `"removed"`, nunca o valor; remover a fonte apaga o arquivo do token, que é segredo e não registro da instância. `POST /sources/set` aceita `token` (só no envio) e `remove_token`; o valor nunca volta em resposta, erro, log, journal, histórico nem auditoria (o web registra só o evento `deployment.source_token_changed`, com a fonte e se o token foi trocado ou removido). `POST /sources/probe` lê na hora o release mais recente e o índice de uma fonte, com o token dela, sem guardar nada, e responde `{id, state, error_code}`: é o teste que a tela faz ao salvar uma fonte privada.

**O token no cluster.** Um seguidor repassa ao primário pelo barramento os pedidos que o web dele recebe; o de `POST /sources/set` com `token` sai do seguidor **cifrado** para a chave X25519 do primário (troca efêmera, HKDF-SHA256 e ChaCha20-Poly1305, ligado ao id da fonte), que o primário guarda em `storage_root/transport.key` (0600, compartilhado pelos candidatos) e publica, só a metade pública, na tabela `skeleton_deploy.transport_key` (versão 7 do esquema de coordenação) ao assumir a trava. Sem essa chave publicada, o seguidor recusa com `token_transport_unavailable` em vez de repassar o token; um token que o primário não consegue abrir é `token_transport_failed`. Os pacotes de uma fonte privada cadastrada na tela não são registrados como origem GitHub para os outros nós, e sim como blob do barramento: o primário os baixa com o token da fonte, e cada seguidor confere o SHA-256 e a assinatura com os próprios publicadores, sem nunca precisar do token. As fontes privadas do arquivo do agente continuam como antes: cada nó usa o próprio `github.token_file`. Um `sources.json` corrompido ou com um id repetido falha fechado com `invalid_managed_sources` (a consulta para até o operador corrigir ou apagar a entrada no arquivo). Uma fonte cujo publicador deixou de ser aprovado (retirado na aba "Publicadores" ou do arquivo) continua listada, marcada `publisher_not_approved`, e nunca é lida; as outras fontes seguem funcionando (#1042). Remover uma fonte não apaga o cache do índice: o piso de geração do repositório sobrevive a recadastrá-lo. Para seguir um **fork** do núcleo: o operador inclui a chave pública do publicador do fork em `approved_publishers`, e então a tela aceita o repositório do fork com esse publicador. Para instalar os **aplicativos de outro publicador**, basta o cadastro dele na aba "Publicadores" (abaixo). `skeleton-deployment-agent --config ... sources` lista as fontes pelo shell; a API é `GET /sources`, `POST /sources/set` e `POST /sources/remove`.

**Publicadores do núcleo e de aplicativos (#1042).** Há duas âncoras de confiança, com alcances diferentes ([publicadores confiáveis](updates.md#publicadores-confiáveis)):

| | Publicadores do arquivo do agente | Publicadores de aplicativos cadastrados na plataforma |
|---|---|---|
| Onde ficam | `approved_publishers` no `agent.json` (e a imagem, na primeira partida) | `publishers.json` em `storage_root` (0600, escrita atômica sob o lock de deployment) |
| Quem muda | O operador do servidor, editando o arquivo e recriando o serviço | Quem tem `updates.operate`, com autenticação recente, na aba "Publicadores" de `/platform/updates/` |
| O que assinam | Núcleo, pacote de release, agente (com `agent_publishers`) e aplicativos | Só pacotes e entradas de índice `kind: app` |

O pacote do núcleo e o de release rodam com a credencial owner do banco: por isso só um publicador do arquivo os assina. Um pacote `core` ou `release` assinado por um publicador cadastrado na plataforma é recusado com `publisher_not_allowed_for_kind` no envio, na busca da fonte (`fetch-release`) e na prévia; as entradas de núcleo de um índice assinado por ele são ignoradas. Um aplicativo instalado roda com os privilégios de app do núcleo, como qualquer outro.

O cadastro recebe o id (o alfabeto dos ids de publicador, até 64 caracteres) e a chave pública Ed25519 em PEM. A tela calcula e mostra a impressão digital SHA-256 da chave (o SHA-256 da chave pública em DER, o mesmo que `openssl pkey -pubin -in chave.pub.pem -outform DER | sha256sum` imprime) e só envia ao agente depois da confirmação explícita; o agente recalcula e recusa outra (`publisher_fingerprint_mismatch`). As recusas: `invalid_publisher` (id fora do padrão), `publisher_id_reserved` (id do `agent.json`, que a tela nunca cadastra, troca nem retira), `publisher_key_private` (um PEM privado, recusado já na página e nunca repetido nela), `publisher_key_not_ed25519`, `invalid_publisher_key`, `publisher_exists` (para trocar a chave, retire e cadastre de novo), `too_many_publishers` (limite de 16), `publisher_not_found` e `platform_publishers_disabled`. `publishers.json` guarda a chave pública, a impressão digital, quem cadastrou e quando, e um histórico das últimas 100 mudanças (ator, data, id e impressão digital, nunca a chave); a tela mostra esse histórico e cada mudança registra também o evento `deployment.publisher_added` ou `deployment.publisher_removed` no log de segurança, com o ator, o id e a impressão digital. Um `publishers.json` corrompido não derruba nada: o agente aceita só os publicadores do arquivo e a tela mostra `invalid_managed_publishers`. Um id que o operador passe a incluir em `approved_publishers` prevalece sobre o cadastrado.

Retirar um publicador não desinstala nada: os aplicativos dele continuam rodando, mas não recebem atualização até ele ser cadastrado de novo, e as fontes que o usam ficam indisponíveis com o motivo. Em instalações endurecidas, `"platform_publishers": false` no `agent.json` desliga o cadastro: a tela mostra a lista só para leitura e o agente ignora `publishers.json` e recusa o cadastro. Para voltar atrás sem a tela, desligue a chave e reinicie o agente.

Num cluster, o primário espelha os publicadores cadastrados no barramento (tabela `skeleton_deploy.publisher`, versão 6 do esquema de coordenação: id, chave pública e impressão digital, nada secreto) a cada mudança e ao assumir a trava; os candidatos leem o `publishers.json` do `storage_root` compartilhado e cada seguidor copia o espelho para o próprio `publishers.json` antes de verificar um pacote. Cada nó continua aplicando o próprio `platform_publishers`. Pelo shell, `skeleton-deployment-agent --config ... publishers` lista os publicadores; a API é `GET /publishers`, `POST /publishers/add` e `POST /publishers/remove`.

#### Conselho do agente (#1242)

`GET /updates/advice` diz às telas o que dá para fazer agora, para que a decisão fique no agente, que se atualiza sozinho, e não no web, que só muda com uma versão nova do núcleo. A resposta tem formato fechado e versionado: `format` (1; uma tela que não conhece o número trata o conselho como indisponível), `state` (`needs_recovery` quando há operação a recuperar ou o portão de manutenção fechado; `busy` com operação ou preparação em andamento; `agent_first` quando um agente mais novo deve entrar antes de qualquer plano; senão `idle`), `operation_id`, `agent` (`version`, `protocol`, `self_update`), `agent_first` (`{version, source_id, package, security}`, com `package` `agent` para o pacote do próprio agente da mesma major ou `release` para a release do núcleo mais nova quando o agente é de transição, ou `null`), `paths` (os caminhos de `/updates/status`, com passos, apps obrigatórias e opcionais e versões puladas, só de índices verificados), `blocks` (`{component_id ou source_id, code}`) e `actions` (`prepare`, `update_agent`, `recover`, `upload_package`, `check_sources`, cada uma com `requires`: `recent_authentication`, `self_update`, `image_update` ou `rescue_console`). Com uma operação a recuperar, a única ação é `recover`; ocupado, nenhuma; um catálogo ilegível vira um bloqueio, nunca uma falha. A resposta fica 30 segundos em memória e é recalculada antes quando o catálogo, o release ativo, o journal, as preparações ou o marcador de manutenção mudam. A tela descarta o que não reconhece (outro formato, estado, ação ou requisito) e, sem conselho, segue o cálculo antigo, guardado só para agentes anteriores (`skeleton/web/platform/updates_paths.py`).

**Consulta periódica e aviso (#501).** O agente consulta as fontes sozinho a cada `update_check_interval` segundos (padrão `21600`, 6 horas; `0` desliga; número não negativo, senão `invalid_numeric_setting`). A primeira consulta acontece 120 segundos depois de o agente subir, para que um agente em laço de reinício não martele a rede, e a consulta é pulada sem tocar na rede quando não há fontes, quando o deployment não foi inicializado e durante manutenção, operação ou preparação de plano. Ela só atualiza os índices em cache: nada é baixado nem aplicado. Para fontes GitHub sem token, não use intervalo menor que 1 hora (o limite é de 60 requisições por hora por IP). Nas páginas de `/platform/`, quem tem `updates.operate` vê uma faixa ("Há uma versão nova do núcleo…", "Há atualizações para N apps…") com o link "Ver o passo a passo", e a visão geral mostra o mesmo resumo ou "Tudo atualizado"; nas páginas de atualização a faixa não aparece. O resumo vem de `GET /updates/status` (prazo de 2 segundos) e fica 5 minutos no cache do Django (1 minuto depois de uma falha): o atraso máximo do aviso é o intervalo do agente mais 5 minutos. "Verificar agora" e o fim de uma operação recalculam o aviso. Agente indisponível ou lento só esconde a faixa; nenhuma página cai por causa dela.

**Saída de rede do agente.** O agente só contata o host de `api_url` (padrão `api.github.com`), os hosts de `download_hosts` no download (padrão `*.githubusercontent.com`) e os hosts das fontes `url`. Libere só esses no firewall de saída. O redirecionamento do download é seguido à mão, uma vez, numa requisição nova sem `Authorization`; a URL assinada do redirecionamento e o token nunca aparecem em erro, log, journal ou resposta.

API equivalente pelo socket (todas as chamadas exigem `Authorization: Bearer <token>`; POST JSON usa `Content-Type: application/json` e Content-Length):

| Método/path | Corpo |
|---|---|
| GET `/inventory` | nenhum |
| GET `/operations/<uuid>` | nenhum; inclui status_url quando habilitado e `steps`, as etapas por que a operação passou (`stage` e `at`, só esses campos). O campo é opcional: a tela mostra as etapas sem hora quando ele falta |
| POST `/uploads` | bytes `.skapp`, `application/octet-stream` |
| POST `/preview` | `{"action":"install","artifacts":["<sha256>"],"app_ids":[]}`; responde `{"id":"<uuid>","state":"preparing"}` |
| GET `/plans/<uuid>` | nenhum; `state` `preparing`, `ready` (com `plan`) ou `failed` (com `error`/`details`) |
| POST `/submit` | `{"plan_id":"<uuid>","plan_digest":"<sha256>","generation":0,"operation_id":"<uuid>","actor_id":"<uuid>","request_id":"<uuid>"}`. Espera até 20 s pela trava do diário (uma preparação ou operação terminando as últimas gravações) antes de recusar com `deployment_busy`; o plano só fica `ready` depois de congelado, a última gravação sob a trava (#1338). |
| POST `/status-ticket` | `{"operation_id":"<uuid>"}`; permite emitir link antes de submit |
| POST `/catalog/check` | `{}` |
| GET `/updates/status` | nenhum; última consulta e `paths` recalculado, sem rede |
| GET `/updates/advice` | nenhum; o que dá para fazer agora, em formato fechado ([conselho do agente](#conselho-do-agente-1242)) |
| POST `/agent/update` | `{"release":"<sha256 do pacote de release>","actor_id":"<uuid>"}`; responde `{"state":"restarting"}` e o agente sai com 75; num cluster, `{"state":"rolling"}`, e o primário reinicia depois dos outros nós (#689) |
| POST `/catalog/fetch` | `{"component_id":"notes","version":"1.1.0","source_id":"platform-stable"}`; opcionalmente `accept_digest` e `actor_id` (#1139) |
| POST `/sources/set` | `{"id":"acme-apps","github":"acme/apps","publisher":"acme","channels":["stable"],"private":true,"token":"<só no envio>","actor_id":"<uuid>"}`; `remove_token: true` remove o token da fonte |
| POST `/sources/probe` | `{"id":"acme-apps"}`; responde `{id, state, error_code}` sem guardar nada |
| GET `/publishers` | nenhum; publicadores do arquivo e cadastrados, com origem, impressão digital, fontes que os usam e histórico (nunca o caminho da chave) |
| POST `/publishers/add` | `{"id":"acme","public_key":"-----BEGIN PUBLIC KEY-----…","fingerprint":"<sha256 confirmado>","actor_id":"<uuid>"}` |
| POST `/publishers/remove` | `{"id":"acme","actor_id":"<uuid>"}` |
| POST `/agent/restart` | `{}`; responde `{"state":"restarting"}` e o agente sai com 75 (#1231). Recusado com operação na fila ou em andamento ou plano em preparação (`recovery_or_operation_pending`) e com tarefa em curso (`deployment_busy`); aceito com operação `failed`/`interrupted` e a manutenção ligada |
| POST `/agent/rollback` | `{}`; volta o agente à versão anterior do volume e reinicia, com as mesmas recusas de `/agent/restart` e `agent_rollback_unavailable` sem versão anterior pronta |
| POST `/rescue/exchange` | Uma requisição do [console de resgate](#console-de-resgate-1228): `{"method":"GET"\|"POST","path":"/deployment-rescue/…","form":{…},"cookie":"<cookie do console>","secure":true}`; responde `{"status", "headers": {"Location", "Set-Cookie"}, "html"}` |
| POST `/rescue/ticket` | `{"operation_id":"<uuid>","actor_id":"<uuid>"}`; o cookie do console para quem aprovou essa operação (`{name, value, path, max_age}`), aceito também antes de a operação chegar ao journal e recusado com `rescue_ticket_unavailable` quando ela já terminou |
| GET `/rescue/codes` | nenhum; os códigos válidos (`id`, criação e validade, nunca o valor nem o hash), os últimos eventos do console, `limit` e `days` |
| POST `/rescue/codes/add` | `{"actor_id":"<uuid>"}`; responde `{id, code, created_at, expires_at}`: o código só existe nesta resposta |
| POST `/rescue/codes/revoke` | `{"id":"<8 hex>","actor_id":"<uuid>"}` |
| POST `/rescue/sessions/revoke` | `{"actor_id":"<uuid>"}`; encerra todas as sessões do console (nova época); os códigos não usados continuam valendo |
| GET `/diagnostics` | nenhum; as verificações deste nó (#1233): `{"checked_at", "checks": [{check, code, severity, remedy, data}]}`, só códigos e números |
| GET `/repairs` | nenhum; os últimos reparos (#1234): tipo, quem pediu (`actor_id`), quando e o resultado (`done` ou o código da recusa) |
| GET `/repairs/prune` | nenhum; o que a limpeza apagaria: tipo, nome e tamanho de cada item, nunca o caminho |
| POST `/repairs/prune`, `/repairs/restart-services`, `/repairs/release` | `{"actor_id":"<uuid>"}`; conferido na hora e executado numa thread, responde `{"state":"started"}`; o resultado vai para `GET /repairs`. `/repairs/restart-services` fica sempre no próprio nó |
| GET `/settings` | nenhum; os ajustes operacionais (#1238): `{revision, settings: [{key, value, origin}], history}` |
| POST `/settings/set` | `{"key","value","revision","actor_id"}`; só as chaves da lista fechada, com CAS (`settings_conflict`); `value: null` devolve a chave ao `agent.json` |
| POST `/cluster/forget` | `{"node_id","actor_id"}`; só um nó sem sinal há 5 minutos ou mais (`node_recently_seen`), nunca o primário; recusado com operação pendente (`cluster_busy`) |
| POST `/cluster/handover` | `{"node_id","actor_id"}`; um candidato vivo, no mesmo release e geração do primário (`handover_target_behind`) e sem problema informado |
| POST `/repairs/cancel-preparation` | `{"actor_id":"<uuid>"}` e, opcionalmente, `plan_id`; sem ele, o plano em preparação (há um por vez). `plan_not_preparing` quando não há |

Não existe API HTTP de `initialize`; `POST /recover`, `GET /journal` e `POST /prune` estão descritos no início de [Agente independente de deployment](#agente-independente-de-deployment). Para curl, de um container que monte o volume `control`, provisione arquivo privado `control-header` com a linha `Authorization: Bearer ...` (0600), evitando token em argv/history:

```sh
curl --unix-socket /control/agent.sock \
  --header @/agent/private/control-header http://localhost/inventory
curl --unix-socket /control/agent.sock \
  --header @/agent/private/control-header \
  --header 'Content-Type: application/octet-stream' \
  --data-binary @/import/notes-1.0.0.skapp http://localhost/uploads
curl --unix-socket /control/agent.sock \
  --header @/agent/private/control-header --header 'Content-Type: application/json' \
  --data-binary @/agent/private/preview-request.json http://localhost/preview
```

### Documento de implantação e protocolo (#1143)

Cada release do núcleo diz ao agente o que executar num **documento de implantação**: `skeleton/system/packaging/deployment.json`, dentro do wheel do núcleo. A assinatura do pacote do núcleo cobre o documento pelo digest do wheel, e o manifesto do pacote de release não muda, o que mantém a [regra de compatibilidade de formato](#atualizar-o-agente). O documento tem três campos, num schema fechado (`skeleton/system/packaging/deployment.py`):

- `protocol`: o protocolo de implantação exigido, `MAJOR.MINOR` (hoje `1.0`). O agente declara o protocolo que executa (`agent.protocol` em `GET /inventory`) e aceita qualquer release da mesma major com minor menor ou igual.
- `migration_mode`: `atomic` quando a release tem `migrate_atomic` ([migrations numa transação](#migrations-numa-transação-1000)), ou `one_by_one`.
- `phases`: as etapas de `pre_migrate`, `migrate`, `post_migrate` e `runtime_checks`, nessa ordem. Cada etapa é `{"command", "args", "stage", "failure_code", "role"}`: um comando de gestão da própria release com argumentos literais (sem shell, caminho, marcador, `--settings` nem `--pythonpath`), o estágio que o journal grava quando ela termina (só `migrated`, no `migrate`, e `runtime_checked`, na última verificação), o código da falha e a role do banco. A role `owner` só vale na fase `migrate`; `migrate` roda exatamente uma vez, nessa fase, como owner.

O agente lê o documento pela sonda da release preparada (que também lista os comandos que a release tem), confere tudo na prévia e grava o resultado no plano (`deployment`, coberto pelo digest aprovado). Antes de qualquer manutenção, recusa com 409:

- `deployment_document_invalid`: documento fora do schema;
- `deployment_protocol_unsupported`: protocolo fora da faixa do agente; os `details` trazem `required_protocol` e `supported`;
- `deployment_command_missing`: comando que a release não tem;
- `deployment_document_changed`: a release mudou depois da aprovação.

Na execução, roda as etapas fase a fase com o perfil da role (`migration` para `owner`, `runtime` para o resto), grava cada estágio e, na falha, encerra com o `failure_code` da etapa e faz o [rollback automático](#rollback-automático-999) como antes. O `migrate` vira `migrate_atomic` quando o plano usa a transação única. Ordem das fases, backup, journal, cutover, saúde e rollback continuam do agente. Num patch sem migrations em cluster (rolling), rodam todas as etapas menos o próprio `migrate`. Os seguidores não executam etapas: o primário as executa uma vez para o cluster.

Uma release sem o documento (anterior a 0.21.0) segue a **receita legada** de `deployment_agent/recipe.py`, idêntica ao que o agente fazia antes: as condições por versão do núcleo (`upgrade_app_activation` desde 0.1.0, `check_application_configuration` desde 0.2.0, `migrate_atomic` desde 0.13.0) ficam só nela. Um plano preparado por um agente anterior, sem `deployment`, também roda a receita legada. A decisão e as alternativas estão no [ADR 0001](adr/0001-protocolo-de-implantacao.md).

### Atualizar o agente

O agente informa a própria versão em `GET /inventory` (`agent.version`, `null` quando roda de um checkout de código, e `agent.self_update`, verdadeiro com `agent_root`), e o cartão "Agente de deployment" de "Atualizações da plataforma" a mostra. O agente informa também o protocolo de implantação que executa (`agent.protocol`, de `deployment_agent/recipe.py`). **Um agente por major (#1145):** a prévia de uma release com o [documento de implantação](#documento-de-implantação-e-protocolo-1143) é recusada com 409 `agent_update_required` só quando o agente não executa o protocolo do documento (`details`: `{"code": "agent_protocol_unsupported", "component", "required_protocol", "supported"}`), qualquer que seja a linha do núcleo; um documento fora do schema recusa com `deployment_document_invalid`. O pacote buscado ou enviado diz à tela, em `agent.protocol` (`required`, `agent`, `supported`), se o agente precisa ser atualizado antes. Uma release sem o documento (anterior a 0.21.0) mantém a regra de linhas: a prévia de um `core_update` para uma linha acima da do agente é recusada com 409 `agent_update_required` (os `details` dizem a versão do agente e a linha exigida); diferença só de patch não bloqueia, e um agente de versão desconhecida não é travado.

A publicação mantém a promessa: `tools/release_artifacts.py build` recusa a release cujo protocolo esteja acima do protocolo da primeira release da major do núcleo, declarado em `protocols` de `deploy/release/recipe.json` (`{"0": "1.0"}`). Um protocolo novo, portanto, só chega numa major nova do núcleo; dentro da major, um agente mais novo é patch opcional (recomendado quando o catálogo marca a release com `security`).

**Agente de transição primeiro (#1209).** Enquanto o núcleo estiver na major 0, o pacote de release leva o agente de transição, montado do mesmo código-fonte. Só ele com certeza aceita os pacotes daquela release, porque uma regra mudada dentro do mesmo protocolo, como as de wheels da 0.22.0, já faz um agente anterior recusar a release. Por isso, quando o pacote buscado traz um agente de transição mais novo que o instalado (`agent.update_required` e versão do agente com major 0), a tela atualiza o agente antes do núcleo mesmo com `agent.protocol.supported`: em "Conferir a atualização", o cartão do núcleo avisa, e a página segue sozinha para o plano. Sem pacote no índice do agente, o cartão do agente de transição oferece a release mais nova do núcleo. Um agente `1.x` segue a regra acima.

- **Pela tela.** Ao enviar (ou buscar) um pacote de release que traz um agente mais novo, a tela oferece "Atualizar agente" (POST com CSRF, `updates.operate` e autenticação recente; só o digest do pacote segue pelo socket, para `POST /agent/update` com `{"release", "actor_id"}`). O agente, sob o lock de deployment e sem operação pendente, revalida o pacote, exige que ele traga o agente (`release_without_agent`), que o publicador seja o do core instalado ou um de `agent_publishers` (403 `agent_publisher_not_allowed`), que a versão seja maior (`agent_already_current`, `agent_downgrade_forbidden`) e que haja alvo para o interpretador do próprio agente (`agent_target_unavailable`). Monta `versions/<nome>` sem rede (`pip install --no-index --only-binary=:all: --require-hashes` do lock do alvo mais o core e o agente, `pip check`) e roda `selfcheck` do agente novo com a mesma configuração; qualquer falha apaga o diretório parcial, mantém o agente atual e responde `agent_build_failed` (a saída do pip fica fora da resposta, da tela e do journal). Depois troca `current` atomicamente (`os.replace`), registra o evento em `agent-updates/` no armazenamento privado, responde `{"state": "restarting", "version"}` e sai com 75. **Continuação automática (#773):** quando o pedido parte de "Conferir a atualização" (um passo do núcleo de linha acima da do agente) ou do botão do plano, a sessão guarda só identificadores (`platform.updates.agent_continuation`: o digest do pacote, a versão esperada, o passo do catálogo ou o digest do core e o início) e a tela vai para `/platform/updates/agent/wait/`. Essa página só lê o agente (`GET /inventory` e `GET /cluster`), se recarrega a cada 5 s e, com o agente (e, num cluster, todo nó vivo) na versão esperada, apaga a continuação e mostra o plano do núcleo: com um passo do catálogo, `POST /catalog/fetch` de novo, que reaproveita o pacote em `uploads/` e o revalida no agente novo. Passados 30 minutos, a continuação é apagada e a página diz o que fazer (rollback). Sem `self_update`, nada é pedido ao agente e a tela mostra "Atualize o agente primeiro" com as instruções do leiaute (`agent.manual_update`, que é sempre `{"layout": "container"}`: uma imagem nova do agente, #775).
- **Pelo servidor.** Não há instalação do agente a partir de um arquivo: uma versão nova chega pela tela (no volume `agent_code`) ou por uma imagem nova. `agent-rollback` aponta `current` de volta para a versão anterior no volume (recusa com `agent_rollback_unavailable` quando não há anterior pronta); com o daemon de pé, o próprio agente reinicia na versão de antes (#1005). Com `--offline` (o daemon parado), o próximo passo é reiniciar o container do agente (`docker restart <container do agente>`). Downgrade só existe por esse comando.

**Pacote do próprio agente (#1153).** O agente também é publicado à parte do núcleo, num pacote assinado `kind: "agent"` (`skeleton_protocol/agent_package.py`): o wheel do agente (que leva a biblioteca de protocolo) e, por alvo (interpretador e plataforma), o lock com hashes e os wheels de `packaging`, `cryptography` e das dependências deles, sem núcleo. A versão do pacote é a do agente, com a major igual à major do protocolo que ele executa (o agente `1.x` executa o protocolo `1.x`; o manifesto que diverge é recusado). Só um publicador do `agent.json` assina um pacote do agente (`publisher_not_allowed_for_kind`, como o core e o pacote de release), e `POST /agent/update` aceita o digest de um pacote do agente com as mesmas regras do pacote de release: publicador do core instalado ou de `agent_publishers`, versão maior, alvo do interpretador do agente, virtualenv montado sem rede só com o agente e as dependências dele, `selfcheck`, troca de `current` e, num cluster, a versão-alvo seguida por cada nó.

O publicador lista os pacotes do agente num **índice do agente** assinado, separado do índice do núcleo (`skeleton-agent-index.json`, `{"index": {"agent_index": 1, "publisher", "generation", "expires_at", "entries": [{"version", "protocol", "security", "channel", "artifact", "digest", "signature", "notes"}]}, "signature"}`): um agente anterior ao índice do agente nunca o lê, e o índice do núcleo continua sem entradas de outro tipo. Ao atualizar as fontes, o agente lê o índice do agente de cada fonte cujo publicador é do `agent.json`: numa fonte GitHub, o ativo `skeleton-agent-index.json` do release publicado mais novo com tag `agent-v*` (rascunhos e pré-releases não contam); numa fonte por URL ou caminho, o arquivo ao lado do índice. O índice é opcional: sem ele, a fonte continua disponível e não oferece agente. Uma cópia verificada fica por fonte, com a geração que nunca volta, e é verificada de novo a cada leitura. `GET /updates/status` e `POST /catalog/check` trazem em `agents` as versões mais novas que a do agente (`version`, `protocol`, `security`, `patch` para a major de protocolo que o agente executa, `source_id`, `publisher`), e `POST /catalog/fetch` com `component_id: "skeleton-deployment-agent"` baixa o pacote, exige o digest e a assinatura do índice (`catalogue_artifact_digest_mismatch`; nunca aceita um digest divergente) e o guarda para `POST /agent/update`.

A tela oferece, no cartão "Agente de deployment", a versão mais nova do agente da mesma major de protocolo, como atualização opcional (recomendada quando o pacote diz `security`); uma major nova só é oferecida quando uma release do núcleo exige o protocolo dela: "Atualize o agente primeiro" busca e instala o pacote do agente que executa esse protocolo e volta ao plano do núcleo. Enviado em "Enviar pacote", um pacote do agente abre uma tela própria (versão, protocolo, agente instalado) com "Atualizar agente". Sem o núcleo ao lado, o agente pergunta à release ativa o mapa de apps first-party (`plan-check`, ou para uma release anterior a ele um teste no virtualenv dela, `deployment_agent/bundled_probe.py`) e mantém as bibliotecas retidas.

**Transição para o agente `1.0.0`.** Os agentes anteriores (`0.x`) seguem o número do núcleo e se atualizam pelo pacote de release, que continua trazendo um agente: o primeiro agente `1.0.0` chega a eles por um pacote do agente enviado à tela ou buscado no índice do agente (o publicador do core já é aceito). A partir dele, o agente muda só quando muda: uma release nova do núcleo com protocolo `1.x` que ele executa não pede agente novo.

**Regra de compatibilidade de formato.** O agente da linha N precisa conseguir validar o pacote de release da linha N+1 para se atualizar a partir dele. Por isso, um formato novo de manifesto, de pacote ou de índice só pode ser **emitido** a partir da linha seguinte àquela em que os leitores passaram a aceitá-lo. Limite aceito: se o agente novo não subir por um erro que o `selfcheck` não pegou, o container fica reiniciando até o iniciador voltar ao agente da imagem (depois de 3 partidas sem sucesso, abaixo); a volta explícita é `agent-rollback`, que reinicia o agente na versão anterior.

#### Atualizar o agente nos containers (#772)

Num container, só os volumes sobrevivem à recriação, e o agente que vem na imagem nunca muda. Por isso o serviço `agent` monta o volume `agent_code` em `/agent/code`, que a configuração gerada usa como `agent_root` (variável `SKELETON_AGENT_CODE`; `none` desliga). "Atualizar agente" monta `versions/<nome>` no volume, testa com `selfcheck`, troca `current` e sai com 75; o `restart: unless-stopped` do Compose sobe o container de novo. Uma instalação feita antes desta versão ganha `agent_root` no `agent.json` na primeira partida com a imagem nova (nenhuma outra chave muda); até lá, o agente dela não se atualiza sozinho, e a primeira atualização para esta versão é uma imagem nova (no Coolify, Redeploy).

O comando da imagem é o iniciador `python -m deployment_agent.entry`, que escolhe qual agente roda:

- o do volume, só quando ele está completo (`READY`, `state.json` legível, o Python do virtualenv), foi montado para o mesmo `major.minor` do Python da imagem e é **mais novo** que o agente da imagem;
- senão, o da imagem: uma imagem nova com agente mais novo vence o volume, e um volume quebrado nunca impede o agente de subir.

Cada partida do agente do volume conta em `/agent/code/boot.json`; quando o socket de controle sobe, a contagem volta a 0. Depois de 3 partidas da mesma versão sem chegar lá, o iniciador roda o agente da imagem e registra `agent.entry_fallback` no log, até outra versão virar a atual.

**Por que o agente novo não subiu (#1236).** Uma versão do volume que falha ao iniciar grava `/agent/code/boot-error.json` com a classe do erro e o código (`invalid_state`, `config_invalid`...), e o iniciador acrescenta o motivo quando desiste dela (`start_unconfirmed`: três partidas sem atender) ou não consegue executá-la (`exec_failed`). Só esse formato fechado (versão, classe, código, motivo e data), nunca mensagem, caminho ou segredo. O inventário leva o registro em `agent.boot_error`, e o cartão do agente diz por que a versão nova não ficou de pé. A partida que atende ou a troca seguinte apaga o arquivo.

**Conferência antes da troca.** O `selfcheck` do agente novo roda no virtualenv dele antes de o link `current` mudar e lê, com o código novo e sem escrever nada no armazenamento do agente, a configuração, cada operação e cada plano gravados pelo agente atual e o registro do release ativo, e abre um socket num diretório temporário. Um registro que o código novo não lê recusa a versão (`agent_selfcheck_failed`, com a causa em `cause`: `selfcheck_journal_unreadable`, `selfcheck_plans_unreadable`, `selfcheck_active_unreadable`, `selfcheck_socket_failed`, `config_invalid`); um arquivo que nem é JSON fica de fora, porque todo agente o põe em quarentena (#1235). Uma montagem que falha antes diz a causa no mesmo detalhe (`no_space`, `no_compatible_wheel`, `hash_mismatch`, `missing_dependency`, `venv_failed`, `timeout`, `command_failed`), tirada do erro e de sinais no log da etapa, e o log da montagem fica legível pela tela (`log_id`, #1232). Para forçar o agente da imagem, defina `SKELETON_AGENT_USE_IMAGE=1` no serviço `agent` e recrie-o; apagar o volume `agent_code` tem o mesmo efeito, de forma permanente.

**Um agente por nó (#1002).** O daemon segura, enquanto roda, uma trava `flock` em `agent.lock`, ao lado do socket de controle (o volume `control`, próprio de cada nó, nunca o `storage_root` que os candidatos dividem). Um segundo daemon no mesmo nó, por exemplo num container avulso com os mesmos volumes, sai com `agent_running` antes de tocar no socket ou no journal. Os comandos offline que escrevem (`initialize`, `bootstrap`, `recover`, `prune`, `revoke-status-tickets` e `agent-rollback`) seguram a mesma trava durante toda a execução: com o daemon de pé, recusam com `agent_running`, e enquanto um deles roda o daemon não sobe. `journal` só lê e roda sempre. O kernel solta a trava quando o processo termina, mesmo morto. Uma partida recusada por outro agente (`agent_running`, `agent_already_running`, ou `deployment_busy` depois de esperar até 2 minutos pela trava do journal em `reconcile_interrupted`) registra `agent.start_refused`, devolve a contagem que o iniciador fez em `boot.json` e sai com o código 76: só falhas reais do agente levam ao agente da imagem. Quando o iniciador cai para o agente da imagem, o inventário traz `agent.fallback` com a versão do volume que não subiu, e a tela de atualizações avisa; uma nova atualização do agente ou o `agent-rollback` devolve o nó a uma versão do volume.

O volume guarda o código do processo que tem a credencial owner: só o serviço `agent` o monta, nunca `web`, `worker` ou `scheduler`.

**Comandos do agente nos containers (#990).** Rode-os pelo mesmo iniciador, com os argumentos depois dele: `python -m deployment_agent.entry <argumentos>` executa `python -m deployment_agent <argumentos>` do agente que o daemon escolheria (o do volume, ou o da imagem quando ele não serve ou já falhou 3 partidas), e não conta como partida em `boot.json`. Chamar `skeleton-deployment-agent` direto roda sempre o agente da imagem, que depois de uma auto-atualização é uma versão antiga. Todos os comandos, inclusive `recover`, `prune`, `journal` e `agent-rollback` (#1005), rodam no container do agente que já está de pé, achado pelo rótulo, sem arquivo Compose:

```sh
# O container do agente que está rodando (no Coolify também: o rótulo vem do Compose que ele gerou).
AGENT_CONTAINER=$(docker ps -q --filter label=com.docker.compose.service=agent)
AGENT="docker exec -i $AGENT_CONTAINER python -m deployment_agent.entry --config /agent/private/agent.json"
$AGENT inventory
$AGENT journal
$AGENT recover "$OPERATION_UUID" restore
```

Só quando o daemon não sobe de jeito nenhum (o container reinicia sem parar), rode o comando com `--offline` num container avulso com os volumes e a rede do agente, a partir da imagem do próprio container, nunca de um arquivo Compose que pode apontar para imagens antigas: `docker run --rm --volumes-from "$AGENT_CONTAINER" --network "$(docker inspect -f '{{range $name, $value := .NetworkSettings.Networks}}{{$name}}{{end}}' "$AGENT_CONTAINER")" "$(docker inspect -f '{{.Image}}' "$AGENT_CONTAINER")" python -m deployment_agent.entry --config /agent/private/agent.json recover --offline "$OPERATION_UUID" restore`. Com o daemon de pé, um comando `--offline` recusa com `agent_running` (#1002).

### Agente em vários nós (#678)

Com vários nós de app, cada nó roda o próprio agente, e um deles é o **primário**: o único que migra, faz backup e decide as fases de uma atualização. Os outros são **seguidores**: preparam e trocam o release do próprio nó. A chave `cluster` do `agent.json` liga o modo; sem ela, o agente é o de sempre, de um nó só.

```json
{
  "cluster": {
    "node_id": "node-a",
    "role": "candidate",
    "preferred": true
  }
}
```

- `node_id`: nome estável do nó (`[a-z0-9-]`, até 40 caracteres).
- `role`: `candidate` (pode ser primário; tem o perfil `migration`, com a credencial owner) ou `follower` (nunca é primário; recusa ter `MIGRATION_DATABASE_URL` ou `backup_env_file`: `follower_has_owner`). O seguidor declara `coordination_env_file`, um arquivo 0600 com `COORDINATION_DATABASE_URL` da role `skeleton_agent` (sem ele, `missing_coordination_credentials`).
- `preferred`: o candidato que começa na primeira partida; os outros esperam 60 s antes de tentar.

**Coordenação no PostgreSQL.** O estado do cluster fica no schema `skeleton_deploy` do banco da instância, criado pelo `deploy/postgres/bootstrap.sql` (dono `skeleton_owner`) junto da role `skeleton_agent`. Os candidatos criam as tabelas na primeira partida; a role runtime e o web nunca leem o schema. Numa instalação existente, aplique o bootstrap de novo (ele é idempotente) antes de ligar o modo cluster.

**Como o primário é definido.** É o candidato que segura a trava de sessão do PostgreSQL do cluster (`pg_try_advisory_lock`), numa conexão direta (nunca pelo PgBouncer), e a **época** atual da linha única `skeleton_deploy."primary"`. O PostgreSQL só solta a trava quando a sessão do primário termina, então nunca há dois primários enquanto o primeiro está conectado. Cada passo que muda o banco (migrations, catálogo, sincronização do estado, troca do release) confere antes que a conexão da trava continua viva e que a época é a dele; um primário que travou, perdeu a trava e voltou recebe `not_primary` e não executa o passo. Na primeira partida de um cluster novo, só o candidato que pega a trava instala a geração 0.

**Como o primário é reatribuído.**

- **Planejado:** com o cluster ocioso, `skeleton-deployment-agent --config ... cluster handover --to node-b` pede ao primário que solte a trava; o candidato indicado a pega (os outros esperam 30 s para dar a vez a ele) e a época sobe. Com operação `queued`, `running` ou `interrupted`, recusa (`cluster_busy`); destino que não é candidato vivo ou que já é o primário, `handover_target_invalid`.
- **Perda do primário:** a sessão dele cai (as conexões usam keepalives de TCP, e a queda é notada em cerca de 30 s), a trava fica livre e o primeiro candidato que tentar (a cada 15 s) vira o primário com a época seguinte. Servir tráfego não depende do primário: perdê-lo só suspende atualizações e instalação de apps. Se havia operação em curso, o novo primário a marca `interrupted` e recusa prévias e execuções (`recovery_or_operation_pending`) até o operador escolher `recover ... abort|restore|complete`, como num nó só.
- Enquanto não é o primário, o agente responde `not_primary` a prévias e execuções.

**`storage_root` compartilhado entre candidatos.** O journal, os planos, os uploads e os backups ficam em `storage_root`. Com dois ou mais candidatos, ele precisa ser um diretório compartilhado só entre eles (NFS, EFS, CephFS), escrito só por quem segura a trava: é o que deixa o novo primário retomar o journal do antigo. Cada candidato deixa uma marca em `storage_root/.cluster/<node_id>`; um candidato que não vê a marca de outro candidato vivo não tenta a trava (`cluster_storage_not_shared`, em `cluster status`). `releases_root` continua local em cada nó. Com um só candidato, `storage_root` pode ser local, mas perder esse nó exige restaurar o `storage_root` de backup antes de outro nó virar candidato.

**Barramento no PostgreSQL (#933).** Os pedidos entre nós passam pelo mesmo schema `skeleton_deploy` (desde a versão 4 do esquema de coordenação, criado pelos candidatos): no seguidor, o socket responde sozinho `GET /inventory` e `GET /cluster` e transforma o resto (prévia, execução, envio de pacote, fontes, catálogo, operações, atualização do agente e reinício em rolagem) numa linha de `skeleton_deploy.request`, que o primário executa com as mesmas rotas do próprio socket numa thread dedicada e responde na mesma linha. O seguidor espera até 30 s, com no máximo 4 pedidos ao mesmo tempo (`too_many_forwarded_requests`, 503); sem primário, `no_primary` (503); primário com um agente anterior ao barramento (antes de 0.12.0) e mais antigo que o do seguidor, `primary_upgrading` (503) na hora, o que acontece durante a atualização do agente, quando os seguidores chegam antes do primário; sem resposta, `primary_unreachable` (503), e o pedido que ainda estava na fila é fechado para não rodar depois. A origem de uma execução aprovada em outro nó (`source: node:<id>`) vem da linha do pedido, nunca do corpo. Os bytes de um pacote enviado pela tela de um seguidor vão em pedaços de 1 MiB para `skeleton_deploy.blob` (com `blob_meta`), gravados numa transação só e conferidos de novo por tamanho e SHA-256 na leitura (`package_verification_failed`); acima de `max_upload_bytes`, `request_too_large` (413). `LISTEN/NOTIFY skeleton_deploy` acorda os outros agentes na hora, mas o aviso nunca leva dado (só `request`, `rollout`, `agent_target` ou `response:<uuid>`): quem recebe relê as tabelas, e um aviso perdido só espera a próxima releitura (1 s para a resposta de um pedido, 5 s para o laço de coordenação). O `LISTEN` precisa de uma sessão própria: use conexão direta ao PostgreSQL, nunca o PgBouncer em modo transação. Todos os seguidores entram como a mesma role `skeleton_agent` (com `SELECT, INSERT, UPDATE` em `request` e `SELECT, INSERT, DELETE` em `blob` e `blob_meta`): o banco não impede um seguidor de inserir um pedido com o `node_id` de outro, a mesma confiança que todos os nós já têm no banco, e o primário confere cada pedido como um do próprio socket. Em `replicated`, em que um servidor pode ser esquecido, essa confiança não basta: cada pedido e cada resposta levam uma prova feita com a chave do próprio nó (`deployment_agent/bus_proof.py`, #1531), e o primário recusa o pedido sem prova, o de um nó que não está admitido (`node_not_admitted`) e a cópia de um pedido anterior. O primário apaga pedidos respondidos e blobs de envio sem pedido com mais de 1 hora. Cada nó informa no sinal de vida o estado de web, worker e scheduler (`running`, `stopped`, `waiting` ou `failed` e o nome do release, lidos dos `state.json` dos iniciadores, nunca pid nem caminhos), que aparece em `cluster status` e em `GET /cluster`.

**Sem canal de rede entre os agentes (#938).** Não há porta, certificado, CA nem segredo entre os nós: tudo o que eles trocam passa pelo barramento acima, com a credencial de banco de cada papel. O `agent.json` de uma versão anterior ainda carrega as chaves do antigo canal (`cluster_url`, `listen`, `tls_cert`, `tls_key`, `tls_ca`, `secret_file`): o agente as ignora e registra `legacy_config_key_ignored` com o nome da chave, sem recusar a partida. Depois de atualizar, retire do ambiente do nó `SKELETON_CLUSTER_URL`, `SKELETON_CLUSTER_DIR`, `SKELETON_CLUSTER_BIND` e `SKELETON_CLUSTER_PORT`, feche a porta 9443 no firewall entre os nós e descarte a CA, os certificados e o segredo do canal.

**Atualização em vários nós (#681).** O primário executa a operação como num nó só e, em quatro pontos, anuncia uma fase na tabela `skeleton_deploy.rollout` e espera a resposta de cada nó que estava vivo quando a operação começou:

| Fase | O que cada seguidor faz | Se um nó falha ou não responde |
|---|---|---|
| `prepare` (antes de qualquer manutenção, até 30 min) | monta o release do plano ele mesmo: obtém cada pacote da origem e o confere sozinho, monta no mesmo caminho e só o mantém se o `owned_snapshot` bater, arquivo por arquivo, com o `owned-files.json` do plano (`prepared`); um pacote que este nó não aprova, uma origem inalcançável (`artifact_source_unreachable`) ou uma montagem divergente (`follower_release_mismatch`, e o release parcial é apagado) viram `failed:<código>` | a operação termina `failed` com `follower_prepare_failed` (o detalhe traz o nó e o motivo), sem marcador nem migration |
| `drain` (depois do drain do primário, até 10 min) | grava o próprio marcador de manutenção (`cluster_drain`) e para os serviços locais (`drained`) | `follower_drain_failed`: o primário volta sozinho à versão anterior ([rollback automático](#rollback-automático-999)) e anuncia `abort`; cada nó tira o marcador e volta a servir o release que tinha; nenhuma migration rodou, a operação termina `cancelled` e a próxima atualização pode começar |
| `cutover` (depois do commit e da liberação do tráfego do primário, até 15 min) | troca o ponteiro, reinicia os serviços e confere a saúde local (`healthy`) | o nó sai do pool (#1001): para os serviços, mantém o marcador e nunca volta ao release antigo contra o banco migrado; a operação termina `succeeded` com o nó em `out_of_pool` e o alerta `platform.operation_nodes_out` |
| `resume` | cada seguidor que trocou tira o marcador (`resumed`); um que não trocou o mantém | o nó entra em `out_of_pool`, como acima |
| `abort` (depois do rollback do primário, até 5 min) | tira o marcador e volta a servir o release que tinha (`aborted`) | o nó fica com o marcador e volta sozinho depois do `done` |

Toda operação termina com a fase `done`, e o primário só anuncia `abort` depois de o banco voltar a ser o de antes (restaurado ou nunca alterado). Um seguidor que ainda tem o próprio marcador (`cluster_drain`) quando a última rodada está concluída (`done` ou `abort`) volta ao pool sozinho (#1001): instala o release que o cluster roda (`skeleton_deploy."primary".release`), troca, inicia, confere a saúde e só então tira o marcador. Se falhar, para os serviços de novo, informa `out_of_pool` no sinal de vida (a página **Nós** mostra o motivo) e tenta outra vez a cada minuto.

**Falha ou perda do primário no cluster (#1001).** Uma falha do primário antes de o tráfego voltar segue o [rollback automático](#rollback-automático-999) também num cluster: o primário restaura o backup (ou volta sem restaurar, se a transação única das migrations foi desfeita) e só então manda os seguidores voltarem (`abort`). Um primário perdido no meio de uma operação libera a trava em cerca de 30 s, e o candidato que assume encontra a operação no journal, porque os candidatos dividem o `storage_root`: marca a operação como `interrupted` e faz o mesmo rollback, com o mesmo backup. Antes de decidir, confere se uma migration do primário anterior ainda está aberta no banco (uma partição de rede pode deixá-la viva na conexão dela): `migrate_atomic` segura a trava consultiva `MIGRATION_LOCK_KEY` durante toda a transação, e o novo primário espera (`migration_in_progress`) e tenta de novo a cada minuto. Uma operação que outro primário já concluiu no cluster (`done`) nunca é restaurada de novo (`cluster_settled_elsewhere`), porque os nós podem ter gravado depois. A rodada de uma operação que não está no journal deste primário é resolvida pelo `django_migrations` aprovado no plano (`base_applied`, versão 5 do esquema de coordenação): igual ao do banco, todos os nós voltam ao release anterior; diferente, todos continuam em manutenção (`previous_primary_holds_operation`) até o operador agir. Os alertas da plataforma contam cada desfecho: `platform.operation_failed` (inclusive para uma operação revertida sozinha) e `platform.operation_nodes_out`.

A montagem é reproduzível byte a byte entre nós com a mesma imagem e o mesmo `releases_root` ([#934](https://github.com/alaorneto/skeleton/issues/934)): o virtualenv instalado offline pelo lock com hashes e a saída estática comprimida do `collectstatic` dão o mesmo `owned_snapshot` em hosts com relógio, fuso, `umask`, `TMPDIR` e ordem de criação diferentes (`tests/integration/test_release_reproducible.py`). O que só o primário produz é o que exige o perfil `migration` (o grafo de migrations e a exportação da infraestrutura).

**Cada nó monta o próprio release (#935).** Ao aceitar um pacote, o primário grava no barramento de onde ele veio (`skeleton_deploy.artifact`: o asset de um release do GitHub, a URL de uma fonte ou, para um pacote enviado pela tela ou de uma fonte por caminho local, um blob), nunca com token, chave ou caminho; ao montar o release de um plano, grava as entradas dele (`skeleton_deploy.release_inputs`: os pacotes, os apps retirados, a geração de base, o `infrastructure.json` e o `inventory.json` que só a credencial owner produz e, num blob, o `owned-files.json`). Isso só diz onde buscar: a confiança fica em cada nó. Na fase `prepare`, o seguidor baixa cada pacote por conta própria (pela fonte do próprio `catalogue_sources` ou do espelho das fontes da tela em `skeleton_deploy.source`, que nunca guarda token, chave nem caminho, e com o token da própria configuração), confere o SHA-256 e passa os bytes pelo próprio `upload`, que confere a assinatura contra os **seus** `approved_publishers`: um pacote que o primário aceitou e este nó não aceita é recusado aqui. Então monta o release no mesmo caminho, sobre o release de base do plano (`follower_base_mismatch` se for outro), grava os dois arquivos do primário e compara o snapshot. O primário apaga as origens e os blobs que nenhum plano, estado ativo ou alvo de agente usa mais. Um nó que estava fora durante uma atualização, ou um nó novo, não tem o release de base (os arquivos do projeto e os apps retidos vêm dele): esse nó confere da mesma forma cada pacote do release e recebe do primário, pelo barramento, o tar do release congelado num blob (sob demanda, até 2 GiB), conferido arquivo por arquivo contra o `owned-files.json`. Os nós precisam da mesma imagem e do mesmo `releases_root` (os caminhos do virtualenv são absolutos). Um nó que estava fora durante uma atualização, ou um nó novo, vê na partida que o cluster roda outro release (`skeleton_deploy."primary".release`, que o primário publica a cada commit), instala esse release e só então inicia os serviços: nos containers de aplicação de um cluster, o inicializador roda com `--wait-for-agent` e não sobe o ponteiro sozinho, então um nó atrasado nunca serve código velho contra o banco migrado.

**Atualização nó a nó e reinício em rolagem (#682).** A prévia diz se o plano pode trocar o release nó a nó, sem janela (`rollout_mode: "rolling"`), ou precisa da janela (`"window"`, com `rollout_reason`): só um patch da mesma linha `major.minor`, sem nenhuma migration e sem app instalada ou removida, roda em rolagem, porque o release antigo e o novo servem o mesmo banco. O operador pode forçar a janela no envio (`mode: "window"`); forçar a rolagem num plano que não pode é recusado (`rolling_not_eligible`), e num nó só a janela vale sempre. Na rolagem, todos os nós recebem o release primeiro, os checks rodam uma vez no primário e cada nó, o primário primeiro, sai do balanceador, para, troca, sobe e confere a saúde antes do próximo: o agente grava o marcador de drenagem (`drain_marker` no `agent.json`; no web, a variável de bootstrap `SKELETON_DRAIN_MARKER`, com o mesmo arquivo), e com ele `/health/ready/` responde 503 `{"status": "draining"}` enquanto o resto continua atendendo; depois de `drain_grace` segundos (padrão 20, de 0 a 600) o nó para. O balanceador precisa checar `/health/ready/` com intervalo menor que `drain_grace`. Um nó que falha volta ao release que tinha e a operação termina `failed` com `rolling_node_failed` (o detalhe traz o nó); os nós já trocados ficam no release novo, que serve o mesmo banco, e `recover ... abort` devolve o primário ao anterior. `cluster restart` (CLI do primário, ou `POST /cluster/restart` da API de controle) reinicia os serviços nó a nó com o mesmo release, para aplicar uma configuração nova sem tirar o site do ar; com operação ou recuperação em curso, recusa com `cluster_busy`. O reinício não tem a fase `prepare`: a linha dele nasce em `restart`, e um nó só age quando `current_node` o nomeia (#1540).

**Versão dos agentes (#689, #1145).** Cada nó grava em `skeleton_deploy.node.agent_protocol` o protocolo de implantação do seu agente (coluna da versão 8 do schema; um nó de agente anterior a deixa vazia). Numa release com documento de implantação, uma operação só começa quando todo nó vivo executa o protocolo do plano, em qualquer versão do agente: senão o primário recusa com `agent_protocol_unsupported`, citando o nó, antes de qualquer fase. Numa release sem o documento (anterior a 0.21.0), todos os nós vivos precisam estar na mesma versão do agente: senão o primário recusa com `agent_versions_differ`. `POST /agent/update` num cluster (pedido em qualquer nó, encaminhado ao primário) confere o pacote como num nó só, grava a versão e o digest do pacote em `skeleton_deploy.agent_target` (só o primário, com a cerca da época) e responde `{"state": "rolling"}` sem reiniciar. Em segundo plano, o primário espera os outros nós vivos informarem a versão nova (até 15 min): se todos convergirem, monta a própria versão, troca `current`, registra o evento em `agent-updates/` e reinicia (75); se algum seguidor vivo não convergir no prazo, o primário aborta a própria troca e registra `agent_update_followers_timeout` em `cluster status` para evitar versões mistas. Em um único nó, após trocar `current`, o reinício ocorre mesmo se o cliente desconectar antes de receber a resposta. `cluster restart` e `agent-rollback` também operam sob `deployment_lock` (e `cluster restart` registra uma operação no journal). Cada outro nó, no laço de coordenação e fora de uma operação, compara o alvo com a própria versão: com `agent_root`, obtém o pacote da origem que o primário gravou no barramento ([#936](https://github.com/alaorneto/skeleton/issues/936): o release da fonte oficial ou da tela, baixado pelo próprio nó, ou um blob para um pacote enviado à mão), nunca do primário, confere o SHA-256, a assinatura, que o pacote é o do alvo e que o publicador é o do core instalado ou de `agent_publishers`, monta, troca e reinicia; uma falha fica no estado do nó (`cluster status`) e o mesmo alvo não é tentado de novo até o agente reiniciar. Sem `agent_root` (um container sem o volume `agent_code`), o nó não muda nada e o estado mostra `agent_update_manual`: atualize a imagem do agente nesse nó. Com o volume `agent_code` (#772), o nó segue a versão sozinho. Se o primário reiniciar e outro candidato assumir, o alvo continua gravado. A volta é `agent-rollback` em cada nó.

**Comandos.** `cluster status` mostra o primário, a época, a idade da última renovação e cada nó (papel, release ativo, fase, último sinal), sem segredos; `cluster forget <node_id>` remove um nó desativado (nunca o primário: `cannot_forget_primary`). A API de controle responde `GET /cluster` com o mesmo conteúdo (`{"mode": "single"}` num nó só).

### Backup, crash e recuperação

Esta seção é o backup que o agente faz antes de cada migration, para desfazer uma atualização. O backup de desastre, fora do servidor, os segredos a guardar e a recuperação de uma instância inteira estão em [backup e recuperação](backup-recovery.md).

**Backup** é a cópia consistente de banco e recursos necessários; **restore** é a reposição dessa cópia; **rollback** é retornar a um estado anterior. A restauração combina o esvaziamento do schema `skeleton` e a saída SQL do `pg_restore --no-owner` dentro de uma única transação do `psql --single-transaction --set ON_ERROR_STOP=1`, de modo que uma falha no meio desfaz tudo em vez de deixar o schema vazio. O schema nunca é apagado e recriado (#989): o owner do `deploy/postgres/bootstrap.sql` é dono dele, mas não tem `CREATE` no banco. O script (`deployment_agent/restore_sql.py`) remove as relações, rotinas, tipos e sequências do schema que nenhuma extensão possui, mantendo o OID e as permissões, deixa de fora o `CREATE SCHEMA` do dump e só aplica um parâmetro de sessão mais novo que o servidor (o `SET transaction_timeout` que o cliente 17+ escreve) onde o servidor o conhece. As linhas de dados (`COPY`) nunca são reescritas, e um objeto que o esvaziamento não cubra faz o `CREATE` do dump falhar e a transação desfazer tudo. Na primeira partida em containers (`bootstrap`), arquivos privados (`agent.json`, `.env`, lock) são gravados de forma atômica já em modo `0600` com `fsync`, diretórios parciais congelados (`0555`) têm as permissões restauradas antes da limpeza e uma queda entre o `cutover` e a escrita de `active.json` é recuperada de forma idempotente na partida seguinte. Só trocar arquivos ou o ponteiro de release não desfaz migrations ou escritas. A indisponibilidade planejada começa quando o tráfego é bloqueado e os escritores são drenados, e termina somente após verificar banco, release e workers.

**Conferência antes da manutenção** (#246). A prévia e o início da execução conferem, antes de criar o marcador de manutenção ou drenar o web, que cada caminho de `recovery_paths` existe, é absoluto e não é nem contém symlink (`invalid_recovery_path`, `recovery_path_symlink`), que `pg_dump`, `pg_restore` e `psql` são executáveis (`backup_tool_unavailable`) e que o `smoke_token_file` passa pela mesma regra de permissão do token de controle (`insecure_private_file`). Um erro desses termina a operação `failed` sem manutenção: corrija a configuração e submeta de novo. As conferências dentro do backup continuam como segunda barreira.

**Ensaio das migrations numa cópia dos dados (#1010).** Com um banco irmão configurado, a prévia de um plano com migrations executa essas migrations sobre uma cópia dos dados de produção antes de qualquer manutenção: `pg_dump --schema=skeleton` de produção (sem travar escritas), restore no banco irmão pelo mesmo caminho do restore real (uma transação, `restore_sql`), o `migrate` do release novo (`migrate_atomic` quando o plano usa a transação única) e `check_skeleton_schema` com a role runtime, os dois apontados só para o banco irmão. No fim, com sucesso ou falha, o schema do banco irmão é esvaziado: a cópia de dados pessoais nunca fica lá. O plano traz o resultado em `rehearsal`: `passed`, com `duration_s` e `dump_bytes`; `not_configured`; `not_needed` (sem migrations); ou `skipped`, com `reason: too_large`, quando as tabelas do schema passam de `rehearsal_max_bytes` (padrão 2 GiB). Um ensaio que falha recusa o plano com o código da etapa (`rehearsal_dump_failed`, `rehearsal_restore_failed`, `rehearsal_migration_failed`, `rehearsal_schema_failed`) e o log da operação, e nada é aprovado; `rehearsal_database_is_production` recusa uma configuração que aponte para o próprio banco de produção. O banco irmão é criado uma vez pelo administrador do PostgreSQL, no mesmo cluster (as roles são do cluster), com o mesmo `bootstrap.sql`:

```sh
psql -U postgres -c 'CREATE DATABASE skeleton_rehearsal'
psql -U postgres -d skeleton_rehearsal -f deploy/postgres/bootstrap.sql
```

Nos containers, defina no serviço `agent` `SKELETON_REHEARSAL_DATABASE_URL` (o owner no banco irmão) e `SKELETON_REHEARSAL_RUNTIME_DATABASE_URL` (a runtime no banco irmão); a partida grava o arquivo privado `rehearsal.env` e a chave `rehearsal_env_file` do `agent.json`. Fora deles, aponte `rehearsal_env_file` para um arquivo `0600` com `REHEARSAL_DATABASE_URL` e `REHEARSAL_RUNTIME_DATABASE_URL`. O ensaio lê toda a produção uma vez por prévia (carga de I/O) e leva o tempo das migrations sobre os dados reais.

**Banco, backup e disco antes da manutenção (#1007).** A prévia e o início da execução também conferem o banco com a credencial owner (`database_checks`), e a prévia grava o resultado no plano (`preflight`: versões, tamanho das tabelas do schema, espaço necessário e livre para o backup, relações e capacidade de travas, avisos). Recusam, antes de qualquer manutenção:

| Código | O que significa | Como corrigir |
| --- | --- | --- |
| `backup_client_older_than_server` | O `pg_dump` da imagem é de uma versão principal mais antiga que a do servidor: o backup ou o restore falhariam. | Use uma imagem do agente com cliente igual ou mais novo que o servidor. |
| `insufficient_backup_space` | O espaço livre em `storage_root` não cabe o backup: as tabelas do schema `skeleton` (com 10% de folga) mais os `recovery_paths`. | Libere espaço (`prune --backup-days`) ou aumente o volume. |
| `restore_lock_capacity` | O restore que desfaz uma operação com falha não cabe na tabela de travas do PostgreSQL ([o que é contado](#travas-da-restauração-1542)). | Aumente `max_locks_per_transaction` para o valor sugerido na recusa e reinicie o PostgreSQL. |
| `backup_rehearsal_failed` | O `pg_dump --schema-only` de teste com o owner falhou: conexão, privilégios ou versões. | Veja o log da operação. |
| `database_check_failed` | A consulta das conferências não respondeu. | Veja o log da operação. |

Um cliente mais novo que a versão cujos parâmetros de sessão o restore reescreve (hoje 18) entra no plano como aviso (`backup_client_newer_than_known`), sem recusar. Com backup externo (#683), não há conferência do `pg_dump` e o espaço conta só os `recovery_paths`. Depois do backup, o agente lê o arquivo inteiro (`pg_restore --file /dev/null`), e não só o índice: um dump truncado ou ilegível para a operação com `backup_invalid` antes das migrations. Depois da drenagem, a etapa `drained` registra em `open_sessions` quantas sessões da role runtime continuam abertas no banco; é informativo (um pooler mantém sessões ociosas), e o `lock_timeout` da transação única das migrations (#1000) limita uma que segure travas.

**Logs da operação** (#244). Cada comando que uma operação executa (backup, `migrate`, `pip`, pedidos aos serviços) grava a saída em `storage_root/logs/<operation_id>/NN-<código>.log`, com os últimos 256 KiB, e o evento `failed` do journal cita só o nome do arquivo (`"log": "03-migration_failed.log"`). Esses arquivos podem conter o que um comando imprimiu com a credencial owner no ambiente: o diretório é 0700 e os arquivos 0600, legíveis só pela conta do agente, e a página de status da operação nunca traz o conteúdo nem o nome. A preparação de um plano grava em `logs/<plano>/` e a montagem de um agente novo em `logs/<montagem>/` (o `log_id` do detalhe de `agent_build_failed`).

**Log na tela (#1232).** A regra da #244 cedeu num ponto só: `GET /operations/<id>/logs[/<NN>]` lista as etapas de uma operação, de um plano ou de uma montagem do agente (só `NN-<código>`, nunca o caminho) e devolve **o final** de uma etapa (os últimos 64 KiB, a partir de uma linha inteira), **redigido pelo agente antes de sair** (`deployment_agent/oplogs.py`): os valores dos arquivos de ambiente do agente (os de nome de segredo a partir de 3 caracteres, os demais a partir de 8 e que não sejam caminhos), o conteúdo dos arquivos de token (controle, GitHub, fontes privadas), as variáveis de ambiente do próprio agente com nome de segredo, credenciais em URL, cabeçalhos `Authorization`, tokens no formato do GitHub e atribuições `NOME_DE_SEGREDO=valor` viram `[REDACTED]`; caracteres de controle de terminal saem, e as raízes do agente (`releases_root`, `project_root`, `agent_root`, `storage_root`) viram `<releases>`, `<project>`, `<agent>` e `<storage>`. Se o agente não consegue ler a lista de segredos (um arquivo de ambiente ilegível), devolve só os nomes das etapas, sem texto. Um link plantado no diretório nunca é seguido. A web mostra o texto escapado, numa região adiada, só para quem tem `updates.operate` e autenticação recente, e registra cada leitura (`deployment.logs_read`, com o id da execução). O console de resgate mostra o final da última etapa da operação pendente. A redação cobre os segredos que o agente conhece; um segredo que um comando gerou e imprimiu sem estar em nenhum desses lugares não é reconhecido, por isso a leitura continua restrita a quem opera atualizações.

**Diagnóstico e reparos (#1233, #1234).** `GET /diagnostics` (`deployment_agent/diagnostics.py`) roda um conjunto fechado de verificações ao mesmo tempo, cada uma com prazo próprio (5 s; 20 s para o banco): espaço livre em `storage_root` e `releases_root` contra `minimum_free_bytes`, permissões do armazenamento privado e dos arquivos de ambiente, ponteiro ativo, o último resultado da verificação de desvio (#1164), marcador de manutenção sem operação que o encerre, arquivos em quarentena (#1235), prévia em preparação há mais de 15 minutos, o estado dos serviços escrito pelos inicializadores, a conexão owner, o cliente PostgreSQL e o espaço do backup (as mesmas conferências da prévia, só no primário), fontes que não responderam na última consulta, o agente da imagem em uso depois de uma versão que não ficou no ar, a última reconciliação do ambiente (#1237) e o cluster. Uma verificação que falha ou estoura o prazo vira `check_failed` ou `check_timeout` sem esconder as outras. Cada resultado traz gravidade (`ok`, `warning`, `error`) e um remédio de vocabulário fechado (`prune`, `repair_release`, `cancel_preparation`, `restart_services`, `rescue_console`, `agent_update`, `sources`, `nodes`, `retry`, `infrastructure`, `none`); `data` leva só inteiros. A tela Diagnóstico desenha cada código como frase e o remédio como ação; o console de resgate mostra os problemas das verificações rápidas (sem o banco).

Os reparos (`deployment_agent/repair.py`) ficam sob a trava do journal e são recusados com `recovery_or_operation_pending` enquanto uma operação está na fila ou em andamento, um plano está em preparação ou outra tarefa roda na thread do agente:

- **Limpeza**: o mesmo `prune` da CLI, listado antes (nome e tamanho) e confirmado na tela.
- **Cancelar a preparação**: o plano vira `failed` com `preparation_cancelled`, o comando que ele rodava é encerrado (`Backend.cancel`: os comandos passaram a rodar com `Popen`) e os seguintes da mesma preparação são recusados; a preparação nunca sobrescreve um plano cancelado.
- **Reiniciar os serviços**: web, worker e agendador do nó na versão em uso, com a saúde conferida quando a manutenção está desligada.
- **Reconstruir a versão em uso**: só num nó único (`repair_release_cluster`) e só quando há desvio (`release_intact` sem ele). O agente encontra o plano da operação que tornou a versão ativa, confere cada pacote guardado contra o digest (`stored_artifact_corrupted`), monta de novo sobre a mesma versão de origem e só troca se o resultado for idêntico, arquivo por arquivo, a `owned_files` (`repair_release_mismatch` e a cópia nova apagada, senão). A troca mantém a geração; a versão alterada fica até a próxima limpeza. Sem o plano ou a versão de origem, `repair_release_unavailable`: o caminho é uma nova atualização ou a restauração.

Cada reparo, aceito ou recusado, vai para `storage_root/repairs/` (tipo, `actor_id`, quando, resultado e números), listado por `GET /repairs`; não entra no journal de operações, que continua só com atualizações. Na web, cada pedido exige `updates.operate`, confirmação, CSRF e autenticação recente e gera `deployment.repair_requested`.

Antes de escolher recuperação, identifique no journal a primeira migration e a intenção de reabrir tráfego:

| Momento da falha | Ação segura e limite |
|---|---|
| Antes de iniciar migrations | `abort` pode verificar e reiniciar o release anterior. Não executar os outros caminhos em sequência. |
| Depois de iniciar migrations, ainda sem novas escritas | `restore` requer backup íntegro; alternativamente `complete` conclui somente o plano aprovado. Voltar só o código não basta. |
| Após intenção de liberar tráfego | Trate novas escritas como possíveis, mesmo sem confirmação de sucesso. Restore pode perdê-las; aprove antes um plano explícito de perda/reconciliação. |

**Resultado esperado:** recuperação confirmada por checks runtime e saúde do release, seguida da liberação controlada de tráfego. **Se falhar:** mantenha manutenção e evidências; não remova o marker manualmente, não habilite runtime privilegiado e não invente nós de migration.

**Barreira antes de recuperar:** confirme que o release/geração ativos ainda correspondem à origem ou ao destino da aprovação escolhida. Uma operação antiga não pode desfazer um deployment posterior: `operation_superseded` recusa esse caso antes de manutenção, drain ou restore. Se existir outra operação `queued`, `running` ou `interrupted`, resolva seu estado primeiro; `recovery_or_operation_pending` impede recuperar em paralelo. Não contorne essas recusas alterando inventário/journal nem escolhendo outra operação sem examinar seu vínculo.

Adicione `recovery_paths`, por exemplo `["/files","/agent/private/mfa-keys.json"]` (cada caminho montado no serviço `agent`), para recursos mutáveis/chaves que precisam acompanhar o DB. Eles devem existir, ser externos a releases e não conter symlinks. Pare todos os escritores antes do snapshot. Não inclua diretório de estado/journal do agente, o marker ou o próprio backup em `recovery_paths`.

**Backup externo (PITR, #683).** Com o banco crescendo, o dump do schema inteiro alonga a janela de manutenção. Quem tem backup contínuo do PostgreSQL (arquivamento de WAL com pgBackRest ou WAL-G, ou o serviço gerenciado) declara `"backup": {"mode": "external", "acknowledge_continuous_backup": true}` no `agent.json` (sem a confirmação, `external_backup_not_acknowledged`). Então o passo de backup não faz dump: com a owner, cria o ponto de restauração `skeleton-<operação>` (`pg_create_restore_point`) e registra o nome, o LSN e a hora no `backup.json` (`"kind": "external"`), além de copiar os `recovery_paths`. `pg_create_restore_point` exige superusuário ou o `GRANT EXECUTE ON FUNCTION pg_create_restore_point(text) TO skeleton_owner` dado pelo administrador do banco: sem ele, a conferência prévia recusa antes de qualquer manutenção (`restore_point_not_permitted`); `"restore_point": false` dispensa o ponto e confia só no relógio do PITR. Com backup externo, `recover <op> restore` recusa (`external_restore_required`) e informa o ponto, o LSN e a hora; depois de restaurar o banco até esse ponto pelo seu PITR, rode `recover <op> abort --external-restored`: o agente confere que as migrations aplicadas voltaram às do release anterior (senão, `external_restore_incomplete`) e só então reabre com ele. Com arquivos no S3, ligue o versionamento do bucket: os `recovery_paths` não cobrem o armazenamento de objetos.

Antes da primeira migration, o journal registra `backup` apontando para `agent-state/backups/.../backup.json`: PostgreSQL custom dump do schema `skeleton` inteiro (negócio, tabelas técnicas, migrations e auditoria; o agente recusa outro backend), hashes e snapshots exatos dos recursos. Extensões/roles PostgreSQL são provisionadas separadamente; dados fora de `skeleton` exigem procedimento offline específico. Um backup parcial de crash é preservado; uma nova tentativa usa outro diretório. Backup/journal/uploads/plans permanecem privados e fora do DB da aplicação. Nunca apague o release anterior, os artefatos aprovados ou esses snapshots enquanto houver recuperação/retention pendente.

#### Requisitos e configuração (#1545, #1546)

Uma app diz no manifesto o que a instância precisa ter ([`runtime.requirements`](extending.md#requisitos-da-instância)), e o agente confere isso em instalação, atualização, reinstalação e retirada. A pergunta é sempre sobre as apps que ficam instaladas no fim do plano: retirar uma app não cobra os requisitos dela, mas cobra os das que permanecem, porque os checks da versão nova cobrariam os mesmos depois. São duas conferências:

1. **Requisitos**, junto das dependências, antes de copiar o projeto ou baixar um wheel. Um requisito obrigatório ausente ou inválido recusa com 409 `instance_requirements_unmet`, e `details` traz por item `code` (`requirement_setting_missing`, `requirement_setting_invalid` ou `requirement_environment_missing`), `component` (as apps), `setting`, `level`, `state` e `reason`. O valor nunca aparece. O chaveiro `APP_SECRET_ENCRYPTION_KEYS` é cobrado de toda app com `secret_fields` ou `inbound_webhooks`, mesmo que o pacote seja anterior ao campo.
2. **Configuração**, com o release já preparado: o agente roda nele os checks de `check --deploy` com a configuração da instância. É o mesmo conjunto que decide depois das migrations; antes, um erro desses (o `skeleton.E066`, por exemplo) só aparecia com o banco já alterado e custava um rollback. Um erro recusa o plano com `configuration_checks_failed` e a mensagem e a orientação de cada check em `details` (`code` `configuration_error`, `component` com o identificador); se a versão nem consegue ler a configuração, `configuration_check_failed` e o log. Os checks que consultam o banco continuam depois das migrations, porque o resultado depende delas.

As duas se repetem no início da execução, antes do marcador de manutenção: a configuração pode ter mudado entre a prévia e a aprovação. O plano guarda o resultado em `requirements` (o que está atendido, o recomendado que falta e os segredos da app a informar depois de instalar), que a tela mostra em "O que os aplicativos pedem à instância".

De onde o agente lê: as configurações, do arquivo de ambiente da runtime e do arquivo da instância (`SKELETON_INSTANCE_DB`), com a mesma precedência da aplicação, e, quando uma falta ali, dos settings do próprio projeto, que podem dar o valor; as variáveis de ambiente que uma app declara, do ambiente do próprio agente. Por isso uma variável de app precisa estar definida **nos dois serviços**, no web e no agente. O agente entrega aos comandos da versão nova só as variáveis declaradas pelas apps dela.

#### Travas da restauração (#1542)

O restore é uma transação só, para ser tudo ou nada, e o PostgreSQL guarda até o commit uma trava por objeto tocado. Ele apaga o schema que as migrations deixaram e recria o do backup, então a conta soma três partes: o que o `DROP ... CASCADE` trava hoje (tabelas, índices, sequências, TOAST, constraints, políticas, gatilhos, rotinas e tipos, contados no catálogo), o que o dump recria e o que o plano acrescenta. Esta última vem das migrations pendentes: as relações novas do release preparado, cada uma com a mesma proporção de objetos das que já existem (no mínimo cinco). No schema do núcleo são cerca de sete travas por relação.

A capacidade é `max_locks_per_transaction` vezes o número de processos do servidor (`max_connections`, `max_prepared_transactions`, autovacuum, workers e WAL senders). O PostgreSQL costuma aceitar mais do que isso, da folga de memória compartilhada, mas não a garante. A recusa traz o total necessário, a capacidade e o valor sugerido, na prévia e de novo antes da manutenção, e o plano guarda os dois números em `preflight` (`locks_needed`, `lock_capacity`). Com backup externo o agente não restaura, e a conta não recusa. Uma atualização nó a nó também não restaura: ali a falta de travas é um aviso em `preflight.warnings` (`restore_lock_capacity`), e só recusa se a pessoa escolher a janela de manutenção.

Os arquivos Compose do repositório sobem o PostgreSQL com `max_locks_per_transaction=1024` (variável opcional `POSTGRES_MAX_LOCKS`), que custa perto de 45 MB de memória e comporta uma suíte grande. **Quem já instalou** passa a esse valor ao recriar o container do banco com o arquivo novo: avance o checkout, repita o `up -d` ou o *Deploy*, com o site fora do ar por alguns segundos. O volume dos dados não muda. Num PostgreSQL próprio ou gerenciado, use `ALTER SYSTEM SET max_locks_per_transaction = 1024` ou o painel do provedor e reinicie o banco: o parâmetro só é lido na partida.

**Nos arquivos Compose, o valor se muda por `POSTGRES_MAX_LOCKS`, não por `ALTER SYSTEM`.** O arquivo passa o parâmetro na linha de comando do servidor, que prevalece sobre `postgresql.auto.conf`: um `ALTER SYSTEM` feito antes deixa de valer, sem aviso. Quem já usava mais de 1024 define esse número em `POSTGRES_MAX_LOCKS` **antes** de recriar o container. Para conferir o valor em uso e de onde ele vem: `SELECT setting, source FROM pg_settings WHERE name = 'max_locks_per_transaction'`.

**Com réplica em streaming própria**, aumente primeiro na réplica e só depois no primário: um servidor em hot standby exige um valor igual ou maior que o do primário e, com um menor, não inicia ou pausa a aplicação do WAL.

#### Retenção e limpeza

O agente nunca apaga nada sozinho: a limpeza é uma decisão do operador (#245), pelo daemon de pé e ocioso (#1005):

```sh
$AGENT prune                       # só lista
$AGENT prune --plan-days 7 --apply # remove
$AGENT prune --backup-days 30 --apply
```

Sem `--apply`, nada muda. O comando é recusado com marcador de manutenção ou com operação `queued`, `running` ou `interrupted`. Candidatos: prévias não submetidas mais velhas que `--plan-days` (plano e release), e releases de operações `succeeded`, `restored` ou `cancelled` que não são a mais recente. Backups e logs de operação (`backups/<operação>`, `logs/<operação>`) só saem com `--backup-days`, e só de operações concluídas. Ficam sempre: o release ativo, o `release` e o `previous_release` da última operação `succeeded`, o `release`, o `previous_release` e o backup de toda operação `failed` que `recover` ainda aceitaria (uma operação superada por um deployment posterior deixa de proteger), o `project_root`, o journal (`operations/`) e os artefatos `uploads/`. Um release cujo caminho está fora de `releases_root` não é apagado e aparece em `skipped`.

#### Rollback automático (#999)

Uma atualização que falha antes de o tráfego voltar é revertida pelo próprio agente, sem comando do operador:

- **Antes das migrations** (preflight, drenagem, backup): o agente religa a versão anterior como estava (`abort`), sem tocar no banco. A operação termina `cancelled`/`aborted`.
- **Na transação única das migrations** ([migrations numa transação](#migrations-numa-transação-1000)): a falha desfaz todas as migrations pendentes. O agente confirma pelo `probe` que `django_migrations` é a mesma aprovada no plano e religa a versão anterior sem restaurar o backup (`abort`). A operação termina `cancelled`/`aborted`. Na dúvida (o `probe` falha ou lê outra coisa), segue o caso abaixo.
- **Depois do início das migrations** (`migration_started` até o `committed`, com migrations aplicadas uma a uma ou depois do `migrate`): o agente restaura o backup que fez antes de migrar, reinstala a infraestrutura de registros, confere o schema e religa a versão anterior (`restore`). A operação termina `restored`/`restored`.
- **Agente interrompido** (container morto, reinício do servidor): na partida seguinte, `reconcile_interrupted` marca a operação `interrupted` e o daemon, já servindo o socket, faz o mesmo rollback a partir da etapa registrada no journal.

Em todos os casos a operação guarda em `error` o motivo da falha original e em `rollback` o que foi feito (`abort` ou `restore`); o journal registra `auto_rollback_started`. Enquanto o agente decide o caminho de volta (o que pode levar alguns segundos, com o `probe`), a operação fica na etapa `failed` com estado `running`: o estado só vira `failed` quando não há rollback a fazer, de modo que quem acompanha a operação nunca lê como final uma falha que o rollback ainda vai desfazer. Se o próprio rollback falhar, a manutenção continua, a etapa vira `auto_rollback_failed` com o motivo em `rollback_error`, e um único `recover <operação> abort|restore` repete o mesmo caminho, a partir do mesmo backup. Uma restauração que começou e não terminou deixa o banco pela metade: daí em diante a volta é só por outra restauração, nunca por `abort` (#1493).

Ficam com o operador, como antes: depois de `committed` ou de `traffic_release_started` (pode haver escritas novas); com backup externo (PITR, #683); com `auto_rollback: false` no `agent.json`; ou quando a versão ativa já não é a de antes nem a de depois da operação (`operation_superseded`). Num cluster, o rollback roda só no primário e depois manda os seguidores voltarem ([falha ou perda do primário no cluster](#agente-em-vários-nós-678)).

#### Migrations numa transação (#1000)

Quando todas as migrations pendentes podem rodar numa transação, o agente usa `manage.py migrate_atomic` em vez de `migrate`: o mesmo `migrate` do Django dentro de um único `transaction.atomic()`, em que cada migration vira um savepoint. Uma falha em qualquer uma delas, ou a morte do agente no meio, desfaz todas, inclusive as linhas de `django_migrations`, e o banco fica exatamente como o backup o deixou. Entre uma migration e a seguinte, o comando devolve o que o commit da transação própria de cada uma devolveria: as variáveis do contexto (`skeleton.system`, `skeleton.source`, `skeleton.tenant_id` e as demais) voltam ao valor do início, para o contexto de sistema de uma não valer na outra, e as constraints adiadas são conferidas (`SET CONSTRAINTS ALL IMMEDIATE`) e adiadas de novo, para um `ALTER TABLE` seguinte não esbarrar em "pending trigger events". A sessão que migra recebe `lock_timeout` de 60 s (`--lock-timeout`): um bloqueio que não sai em 60 s falha a execução inteira, sem nada gravado.

O plano diz o modo em `migration_mode`, e a tela "O que muda" mostra a mesma informação:

| `migration_mode` | `migration_mode_reason` | Quando |
| --- | --- | --- |
| `atomic` | — | Todas as pendentes são atômicas e cabem na tabela de travas. |
| `one_by_one` | `non_atomic_migration` | Alguma pendente tem `atomic = False` (por exemplo, `CREATE INDEX CONCURRENTLY`, como `sk_audit.0005_audit_indexes`). |
| `one_by_one` | `core_without_atomic_migrate` | O núcleo do release é anterior a 0.13.0 e não traz o comando. |
| `one_by_one` | `lock_capacity` | A estimativa de travas (relações do schema mais 8 por operação) passa da metade da tabela de travas do PostgreSQL (`max_locks_per_transaction × (max_connections + max_prepared_transactions)`). Para usar a transação única, aumente `max_locks_per_transaction`. |
| `none` | — | Nenhuma migration pendente. |

No modo `one_by_one`, o `migrate` segue como sempre, uma transação por migration, e uma falha deixa o banco pela metade até o rollback restaurar o backup.

Falha/crash sob manutenção mantém o marker; ao reiniciar `serve`, queued/running/commit interrompidos tornam-se `interrupted` e o rollback automático tenta de novo. **Não remova o marker à mão para esconder divergência.**

#### Console de resgate (#1228)

O agente oferece um console de recuperação em HTML, que o web ou o inicializador repassam no endereço do site em `/deployment-rescue/` enquanto a manutenção está ligada ([guia de atualizações](updates.md#console-de-resgate), [o repasse pelo inicializador](#serviços-em-containers-sem-socket-docker), [o repasse pelo web](maintenance.md#a-resposta)). O socket continua só JSON: cada requisição do navegador vira um `POST /rescue/exchange`, e o agente responde o status, os cabeçalhos e a página. Tudo o que decide fica no agente (`deployment_agent/rescue.py`):

- **Páginas.** HTML sem script, com `Content-Security-Policy: default-src 'none'` e só o estilo próprio liberado por hash, `form-action 'self'` e `frame-ancestors 'none'`. Mostram o release ativo, a geração, o marcador, a operação pendente (etapa, código do erro, erro do rollback, últimos eventos) e as ações cabíveis; nunca um caminho, um segredo ou a saída de um comando.
- **Sessão.** Cookie `skeleton_rescue` (`HttpOnly`, `SameSite=Strict`, `Path=/deployment-rescue/`, `Secure` quando a requisição chegou por https), assinado por HMAC-SHA-256 com uma chave própria (`storage_root/rescue-signing.key`, 0600) e preso a uma época (`rescue-epoch`): `revoke-rescue-sessions`, ou "Encerrar sessões" na aba Resgate, avança a época e invalida todas. Dois tipos: `approver`, emitido por `POST /rescue/ticket` quando a plataforma registra a aprovação, vale 24 h e só para aquela operação enquanto ela estiver `queued`, `running`, `failed` ou `interrupted`; `code`, aberto por um código de resgate, vale 2 h. Cada sessão carrega o próprio token de CSRF, exigido em todo `POST` depois da entrada.
- **Códigos.** 150 bits de `secrets` em base32 (30 caracteres em 6 grupos de 5), uso único, 7 dias, no máximo 5 válidos; só o SHA-256 em `storage_root/rescue-codes.json` (0600). Um código errado é recusado e registrado, sem bloqueio de entrada.
- **Ações.** Conjunto fechado: `abort`, `restore` e `complete` (o mesmo `/recover` da tela, com os mesmos guardas; com tráfego liberado, exigem a confirmação digitada), `recheck` e `repoint` (saída do marcador `active_state_conflict`, só sem operação pendente), `agent_restart`, `agent_rollback` e `agent_update` (o agente mais novo e compatível das fontes já verificadas). O console só aceita a ação que o estado atual permite.
- **Registro.** Entradas, recusas e ações ficam em `storage_root/rescue-events/` (os 500 eventos mais recentes), com o tipo do evento, a ação, o resultado e o identificador de quem gerou ou aprovou; nunca o código nem o cookie. A aba Resgate mostra os últimos.
- **Cluster.** Os arquivos do console ficam no `storage_root` que os candidatos compartilham. Cada candidato responde o console localmente (`/rescue/*`, `/agent/restart` e `/agent/rollback` não seguem pelo barramento), e a ação de recuperação segue ao primário como qualquer `POST /recover`. Um nó não candidato responde `rescue_not_on_this_node`.

O inventário anuncia o recurso em `agent.features` (lista fechada, hoje `["rescue"]`) e, quando há uma versão anterior pronta no volume, `agent.previous`. Pelo servidor, `rescue-code` gera um código (impresso uma vez) e `revoke-rescue-sessions` encerra as sessões; os dois só escrevem os arquivos do console em `storage_root` e funcionam com o daemon de pé ou parado.

**Sair do `active_state_conflict` (#1231).** Ao subir, o agente fecha o portão com o marcador `{"stage": "active_state_conflict"}` quando o release em uso não é o registrado em `active.json` ou os arquivos dele mudaram. Sem operação pendente, `recheck` compara de novo e remove o marcador quando tudo confere; se não, responde `active_pointer_conflict` ou `local_file_drift` (com o número de arquivos, nunca os nomes). `repoint` exige o release registrado íntegro, faz o `cutover` para ele, reinicia os serviços, confere a saúde e só então remove o marcador; se a saúde falhar, a manutenção continua.

**Trocar o agente com a manutenção presa (#1231).** `POST /agent/update`, `/agent/rollback` e `/agent/restart` são aceitos com uma operação `failed` ou `interrupted` e o marcador ligado: um defeito do agente que prende a manutenção é corrigido instalando o agente novo. Só são recusados com operação `queued`/`running`, plano `preparing` ou tarefa em curso. Depois do reinício, o agente novo refaz a conferência da partida e retoma a volta automática de uma operação interrompida.

#### Roteiro de recuperação (#1008)

Com o site em manutenção, o caminho normal é o [console de resgate](#console-de-resgate-1228), no endereço do site, sem acesso ao servidor: ele mostra o mesmo que o journal e oferece as mesmas recuperações. O roteiro abaixo, pela CLI, continua valendo como alternativa e para o que o console não cobre.

Comece sempre pelo journal, no container do agente que está rodando (`$AGENT` como em [comandos do agente nos containers](#atualizar-o-agente-nos-containers-772)); a tela de atualizações mostra o mesmo, e a página da operação com falha oferece **Recuperar** ([guia de atualizações](updates.md#solução-de-problemas)):

```sh
$AGENT journal
$AGENT operation "$OPERATION_UUID"
```

1. **Rollback automático concluído** (`cancelled`/`aborted` ou `restored`/`restored`, com `rollback` e o `error` da falha): nada a fazer na instalação, que serve a versão anterior. Corrija a causa pelo `error` e pelo log da operação e atualize de novo. A plataforma recebe o alerta "Uma operação de atualização não terminou".
2. **Rollback automático que falhou** (`failed`/`auto_rollback_failed`, com `rollback_error`): a manutenção continua. Leia o log da etapa, corrija o que impediu a volta e repita o mesmo caminho, a partir do mesmo backup:

   ```sh
   $AGENT recover "$OPERATION_UUID" restore   # migrations já tinham começado
   $AGENT recover "$OPERATION_UUID" abort     # nenhuma migration rodou (ou a transação única foi desfeita)
   ```
3. **Falha depois de o tráfego voltar** (`traffic_released: true`, sem rollback automático): pode haver escritas novas. Ou conclua a atualização depois de corrigir a causa (`recover ... complete`, que reaplica só o que falta do plano aprovado, os checks, o cutover e a confirmação dos workers), ou volte ao backup aceitando perder o que foi gravado depois (`recover ... restore --acknowledge-new-writes`). Com backup externo (#683), restaure o PITR antes e use `recover ... abort --external-restored`.
4. **Nó fora do pool** (operação `succeeded` com `out_of_pool`, alerta "Atualização concluída; nós fora do pool"): nada a fazer na operação; o nó tenta se atualizar sozinho a cada minuto e volta ao pool quando consegue. A página **Nós** mostra o motivo (`out_of_pool`). Corrija o que impede o nó (disco, imagem, rede); um nó desativado de vez sai com `cluster forget <nó>` no primário.
5. **O daemon não sobe** (o container `agent` reinicia sem parar): veja o log do serviço. `agent.start_refused` diz que outro processo do agente opera o nó (um container avulso esquecido, #1002); `agent.entry_fallback`, que a versão do volume não subiu e o agente da imagem assumiu (aparece também na tela). Só nesse caso use o caminho `--offline` acima.
6. **Manutenção ligada sem operação pendente** (marcador `active_state_conflict`): use "Conferir de novo" ou "Repor o release ativo" no console de resgate ([sair do `active_state_conflict`](#console-de-resgate-1228)). Nunca remova o marcador à mão.
7. **O defeito está no agente** (a recuperação falha sempre do mesmo jeito): atualize ou reverta o agente pelo console de resgate, mesmo com a manutenção ligada, e repita a recuperação com o agente novo.

São alternativas, não três comandos em sequência. `abort` é recusado depois do início de migrations; `restore` exige backup íntegro. Restore PostgreSQL **esvazia o schema `skeleton`** (remove todos os objetos dele, com CASCADE), depois restaura o dump, reinstala a infraestrutura congelada e valida com runtime antes de abrir tráfego: isso também elimina objetos criados pela tentativa que não existiam no backup. Projetos com dados em outros schemas precisam de procedimento offline revisado e ensaiado; não presumir restauração exata fora do schema suportado. Restore de recursos substitui a árvore inteira, preservando a árvore deslocada como evidência.

Após intenção de liberar tráfego, `restore`/`abort` exigem `--acknowledge-new-writes`: essa flag registra decisão explícita do operador, **não** reconcilia escritas nem impede perda de dados. Só use depois de plano de perda/reconciliação aprovado. `complete` valida o grafo restante contra a aprovação; não permite comandos arbitrários nem cria nós fake. Se falhar novamente, manutenção/journal permanecem disponíveis para nova intervenção. Faça o smoke install → update → uninstall → reinstall → core_update e ensaie restore em clone com PostgreSQL runtime e com os containers reais; esta documentação não afirma que esses checks foram executados.
