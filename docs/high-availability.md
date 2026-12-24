# Alta disponibilidade

Este guia orienta quem opera uma instância distribuída em vários nós de aplicação, com PostgreSQL e Redis dedicados em um servidor de dados à parte. Ele reúne a arquitetura, as decisões operacionais e os roteiros de rotina e contingência, apontando para a referência detalhada de cada componente. **Este não é o ponto de partida:** uma instalação de produção começa em [um nó, configurado pelo setup](deployment.md#instalar-em-produção-1520), e os nós adicionais entram depois, se forem necessários ([crescer de um nó para vários](#roteiros)). Para avaliar o sistema, utilize `compose.sandbox.yaml` ([sandbox](deployment.md#sandbox-no-coolify-369)).

## Arquitetura

```
             Balanceador / proxy TLS (Host original; X-Forwarded-Proto substituído; checa /health/ready/)
                    |                         |                         |
            nó de app A               nó de app B               nó de app C
            agent (primário)          agent (seguidor)          agent (candidato)
            web, worker, scheduler    web, worker, scheduler    web, worker, scheduler
            releases/ local           releases/ local           releases/ local
                    \_________________________|_________________________/
                                              |
              servidor de dados (um projeto Compose por instância: deploy/data-server/)
              PostgreSQL da instância (+ réplica e failover)   Redis da instância (+ Sentinel)
              [opcional] PgBouncer em modo transação, só para a role runtime
              armazenamento de objetos compatível com S3 (anexos, temas, exportações)
```

| O quê | Onde fica | Por quê |
|---|---|---|
| Dados (usuários, negócio, auditoria, sessões, jobs) | PostgreSQL da instância | Fonte de verdade; o worker usa `SKIP LOCKED` e `worker_id` com sufixo aleatório por processo (evitando colisões em containers reiniciados com PID 1, com limpeza de heartbeats abandonados pela retenção), e o agendador cria apenas um job por janela, permitindo que vários nós executem ambos simultaneamente ([jobs](jobs.md)) |
| Rate limit, antirreuso de códigos TOTP e códigos de autorização OIDC | Redis da instância, com `SKELETON_CACHE_KEY_PREFIX` | Precisam ser compartilhados de forma consistente entre todos os nós |
| Anexos, pacotes de tema e exportações CSV | S3 privado ou volume compartilhado declarado com `SKELETON_FILES_SHARED=true` | Qualquer nó precisa ler arquivos gravados por outro (`skeleton.E048`) |
| Configuração da instância | Ambiente de cada nó, a partir do mesmo arquivo (modo cluster) | Um SQLite local por nó causaria divergência ([modo cluster](deployment.md#configuração-da-instância-143)) |
| Releases (código e virtualenv) | Local em cada nó, no mesmo caminho absoluto | Cada nó executa seu próprio processo e o agente instala o mesmo release em todos |
| Journal, planos, uploads e backups do agente | `storage_root`, compartilhado entre os candidatos | Permite que o candidato que assume leia o journal deixado pelo primário perdido |
| Estado do cluster de agentes | Schema `skeleton_deploy` no PostgreSQL da instância | Registra o primário atual, os nós conhecidos (com o estado dos serviços de cada um) e as fases de cada atualização |
| Pedidos entre agentes e pacotes enviados num seguidor | Barramento no mesmo schema (`request`, `blob`) com `LISTEN/NOTIFY` | Leva ao primário o que o web de um seguidor pede, sem porta nem certificado entre os nós ([barramento](deployment.md#agente-em-vários-nós-678)) |

Os caches por processo do núcleo (aparência, página inicial e domínios próprios) releem o PostgreSQL a cada 5 a 30 segundos, propagando alterações a todos os nós dentro desse prazo, sem necessidade de reinício.

## Servidor de dados

O arquivo `deploy/data-server/compose.yaml` sobe, para cada instância, um PostgreSQL (com o bootstrap endurecido, TLS obrigatório e `pg_hba` restrito à rede dos nós, com `DATA_CLIENT_CIDR` validado antes de gravar as regras), um Redis somente por TLS (`port 0`, `tls-port 6379`, usando os certificados de `DATA_TLS_DIR` e senha em arquivo `0600` fora da linha de comando, com `--maxmemory` em `volatile-lru`) e, pelo perfil `pooler`, um PgBouncer em modo transação exclusivo para a role runtime autenticado pelo verificador `SCRAM-SHA-256` sincronizado de `pg_authid` (sem senha em texto claro no `pgbouncer_userlist.txt`; veja [servidor de dados](deployment.md#provisionamento-postgresql)). Nos nós de aplicação, conecte ao Redis com `CACHE_URL=rediss://:<senha>@<host>:<porta>/0` e informe a CA privada via `?ssl_ca_certs=/caminho/ca.crt` ou `SKELETON_CACHE_SSL_CA_CERTS`. Instalações existentes que usavam `redis://` sem TLS precisam atualizar `DATA_TLS_DIR` (se ainda não compartilhado com o Redis) e migrar `CACHE_URL` para `rediss://`.

- **Sempre um cluster PostgreSQL por instância.** As roles do núcleo (`skeleton_owner`, `skeleton_runtime`, `skeleton_audit_writer` e `skeleton_agent`) têm nomes fixos e escopo global no cluster: colocar duas instâncias no mesmo cluster faria ambas compartilharem a role runtime e sua senha. O check `skeleton.W051` avisa quando a role runtime consegue conectar em outro banco do cluster. Um mesmo servidor de dados pode hospedar vários clusters, cada um em seu projeto Compose com portas, volumes e senhas separados.
- **O servidor de dados isolado não fornece alta disponibilidade.** Para o PostgreSQL, utilize serviço gerenciado ou réplica em streaming com failover (Patroni ou repmgr) e liste todos os hosts na URL: `postgres://...@db-a:5432,db-b:5432/skeleton?target_session_attrs=read-write&sslmode=verify-full` (omitir `target_session_attrs` dispara `skeleton.W050`). Para o Redis, use serviço gerenciado ou réplica com Sentinel atrás de um endereço estável (como um HAProxy encaminhando apenas ao nó com `role:master`), pois o cliente de cache do Django não fala o protocolo Sentinel.
- **Dimensionamento de conexões.** O total `nós × (workers × threads do Gunicorn + 3) + 1` precisa caber em `max_connections`: por nó, duas conexões do worker de jobs (uma só escuta o aviso de job enfileirado) e uma do scheduler, mais a do agente. O web usa por padrão 3 workers × 4 threads, ou seja, 12 conexões por nó ([workers e threads](deployment.md#workers-e-threads-do-web-1169)), e `skeleton.W061` avisa quando a conta de um nó não cabe. Acima desse limite, coloque o PgBouncer à frente da role runtime e ative `DATABASE_TRANSACTION_POOLER=true` nos nós; a role owner e os agentes conectam sempre diretamente ao PostgreSQL ([pooler](deployment.md#provisionamento-postgresql)). Atrás do pooler de transação o worker não abre a conexão de escuta (`LISTEN` precisa de sessão própria) e encontra os jobs pela consulta periódica, em até 1 segundo ([executar](jobs.md#executar-run_worker)).

## Nós de app

Cada nó executa o `compose.yaml` como projeto independente ([nó de app](deployment.md#settings-e-serviços)). O balanceador à frente deles deve:

- repassar o cabeçalho `Host` original e substituir `X-Forwarded-Proto` (com `DJANGO_TRUST_PROXY=true` e `DJANGO_TRUSTED_PROXY_COUNT` compatível; veja [proxy](deployment.md#settings-e-serviços));
- sondar `/health/ready/` em intervalo menor que o `drain_grace` do agente (padrão 20 s): a sonda responde `503` com `draining` antes de uma troca nó a nó e `503` se o banco cair; se o Redis cair, responde `200` com `{"degraded": ["cache"]}`, mantendo o nó em rotação para não derrubar todos os nós simultaneamente;
- dispensar afinidade de sessão (*sticky sessions*), pois as sessões são armazenadas no PostgreSQL.

## Configuração

Em modo cluster (`SKELETON_INSTANCE_MODE=cluster`), toda configuração vem exclusivamente do ambiente, idêntica em todos os nós: o setup não é exibido, `/platform/instance/` fica somente leitura e a CLI recusa alterações. O healthcheck do container (`python -m skeleton.api.healthcheck`) também respeita o modo cluster — nunca abre o SQLite local — e escolhe o primeiro host concreto de `DJANGO_ALLOWED_HOSTS`, recorrendo a `localhost` apenas se houver `*`.

Essa configuração sai da instância que o setup instalou em um nó: `manage.py instance export-env --output instancia.env` gera um arquivo `0600` com os segredos decifrados, que deve ser guardado no cofre de segredos ([crescer de um nó para vários](#roteiros)). Para alterar qualquer configuração posteriormente, edite o arquivo distribuído aos nós e execute um reinício em rolagem.

## Manutenção

A aplicação mantém apenas o portão do deploy, acionado pelo agente durante atualizações. Manutenções planejadas devem ser conduzidas no balanceador ou no Coolify, servindo uma página estática de manutenção com os serviços parados ([manutenção](maintenance.md)).

## O agente em vários nós

Cada nó executa seu próprio agente, e exatamente um deles assume como **primário** — o único autorizado a aplicar migrations ([agente em vários nós](deployment.md#agente-em-vários-nós-678)).

- **Candidato e seguidor:** candidatos possuem a credencial owner e podem assumir como primário; seguidores utilizam apenas a role `skeleton_agent` e nunca se tornam primários.
- **Eleição do primário:** torna-se primário o candidato que segura a trava de sessão do PostgreSQL para o cluster e a época atual na linha `skeleton_deploy."primary"`. Como o banco libera a trava apenas quando a sessão encerra, nunca há dois primários conectados ao mesmo tempo. O acesso às conexões do coordenador é serializado por lock entre threads, toda escrita cercada exige `rowcount == 1` (senão libera a liderança e recusa com `not_primary`/`stale_epoch`) e as esperas de fase (`wait`/`wait_node`) revalidam `assert_primary()` a cada iteração para abortar antes do timeout caso a liderança caia. Antes de cada etapa que modifica o banco (`migrate`, `sync_table_catalog`, `cutover` e commit), o primário reconfere a trava e a época; se tiver travado e perdido a liderança, recusa com `not_primary`. Um subprocesso `migrate` já em execução conclui sua própria transação sem ser encerrado em paralelo; o passo seguinte recusa e o novo primário marca a operação como `interrupted` e a reverte sozinho, depois de essa transação terminar ([falha ou perda do primário](deployment.md#agente-em-vários-nós-678)).
- **Reatribuição do primário:** com o cluster ocioso, use **Tornar primário** na página **Nós** (#1239), oferecido só num nó que pode assumir, ou `cluster handover --to <nó>` no servidor. Pela tela, o nó escolhido precisa estar vivo, ser candidato, estar no mesmo release e na mesma geração do primário (`handover_target_behind`) e não ter problema informado. Em caso de queda do primário, a trava é liberada em cerca de 30 s e outro candidato assume com a época seguinte — o tráfego de usuários não depende do primário. Se houver operação em curso durante a queda, o novo primário a marca como `interrupted` e a reverte sozinho, com o mesmo journal e o mesmo backup (os candidatos dividem o `storage_root`); só quando o rollback não se aplica ele aguarda o `recover` do operador.
- **Barramento entre agentes:** os agentes conversam só pelo PostgreSQL da instância, em tabelas do schema `skeleton_deploy` e com `LISTEN/NOTIFY` que apenas acorda quem espera (o aviso nunca leva dado), sem porta, certificado nem segredo entre os nós ([barramento](deployment.md#agente-em-vários-nós-678)). O seguidor encaminha ao primário, por esse barramento, as solicitações do web local; cada nó busca e confere os pacotes na origem e monta o próprio release, e um nó que entra no cluster recebe pelo banco o release congelado do primário. Em cada nó, o processo web fala exclusivamente com o socket Unix do agente local. Use conexão direta ao PostgreSQL para o agente, nunca o PgBouncer em modo transação.
- **Recuperação de serviços sob `--wait-for-agent`:** se um container de aplicação encerrar abruptamente (OOM ou SIGKILL) e reiniciar, o inicializador retoma o serviço sozinho quando o último pedido aplicado já era `restart` com `wanted="running"`. Em paralelo, o agente seguidor reconcilia serviços presos em `waiting (agent)` fora de manutenção a cada heartbeat (em até um ciclo). Cada serviço executa em seu próprio grupo de processos (`start_new_session=True`), encerrado via `os.killpg` sem deixar processos órfãos.
- **Atualização:** mudanças com migration entram em janela de manutenção coordenada em todos os nós (cada nó recebe e valida o release, todos param, o primário executa backup e migrations, todos trocam e validam saúde). Patches sem migration na mesma linha e com as mesmas apps trocam nó a nó, sem janela ([atualizações](updates.md#atualizar-um-cluster-de-vários-nós)). Os nós podem rodar versões diferentes do agente desde que todos executem o protocolo de implantação da release ([um agente por major](updates.md#atualizar-o-agente)).
- **Versão dos agentes:** o primário coordena a versão dos agentes em todo o cluster. "Atualizar agente" atualiza primeiro os demais nós e o primário por último (abortando a troca do primário com `agent_update_followers_timeout` se os seguidores vivos não convergirem no prazo), e nenhuma atualização de aplicação começa enquanto houver agentes em versões divergentes. Em containers com o volume `agent_code`, esse volume atua como `agent_root` e os nós seguem a nova versão automaticamente; sem o volume, o agente vem da imagem e precisa ser atualizado com uma imagem nova ([versão dos agentes](deployment.md#agente-em-vários-nós-678), [atualizar o agente nos containers](deployment.md#atualizar-o-agente-nos-containers-772)).
- **Backup:** veja o plano completo — o que copiar, como proteger segredos e roteiros de desastre — em [backup e recuperação](backup-recovery.md). Para bancos grandes, adote backup contínuo do PostgreSQL com `"backup": {"mode": "external", ...}`, fazendo o agente registrar um ponto de restauração em vez de gerar dump ([backup externo](deployment.md#backup-crash-e-recuperação)). Ative também o versionamento no bucket S3 dos anexos.

## Roteiros

**Instalação nova.** Comece por [um nó, pelo setup](deployment.md#instalar-em-produção-1520). Não há instalação que nasça com vários nós: eles entram depois, pelo roteiro seguinte, quando houver necessidade.

**Crescer de um nó para vários.** A instância instalada pelo setup vira o primeiro nó do cluster. O banco e o cache saem para o servidor de dados, os anexos vão para um lugar que todos os nós enxergam, e o nó continua com o mesmo release, as mesmas apps, contas e chaves. O setup não é refeito. Reserve uma janela: o site fica fora do ar do passo 4 ao 7.

O nome do projeto Compose tem de ser **o mesmo** antes e depois, porque é ele que liga o nó aos volumes do agente (`agent_state`, `releases` e os demais). Com outro nome, o nó nasceria vazio, sem as apps instaladas pela tela. No Coolify, isso significa manter o mesmo recurso e trocar só o *Docker Compose Location* para `/compose.yaml`.

1. Faça um [backup do nó](backup-recovery.md#backup-de-um-nó) e confirme em `/platform/updates/` que não há operação em andamento.
2. Emita o [certificado do servidor de dados](deployment.md#certificado-do-servidor-de-dados) e suba-o ([servidor de dados](deployment.md#provisionamento-postgresql)), com as mesmas senhas de `skeleton_owner` e `skeleton_runtime` da instância e uma senha nova em `SKELETON_AGENT_DB_PASSWORD`, usada pelos seguidores:

   ```sh
   docker compose -p <instância>-dados --env-file /srv/data/<instância>.env -f deploy/data-server/compose.yaml up -d --build --wait
   ```

3. Com o nó ainda no ar, [exporte a configuração](backup-recovery.md#configuração-da-instância) para `instancia.env` (`0600`) e ajuste nela três linhas. O resto, inclusive todas as chaves, fica como saiu:

   ```sh
   DATABASE_URL="postgres://skeleton_runtime:<senha>@<dados>:<porta>/skeleton?sslmode=verify-full&sslrootcert=/etc/skeleton/ca.crt"
   CACHE_URL="rediss://:<senha>@<dados>:<porta>/0?ssl_ca_certs=/etc/skeleton/ca.crt"
   SKELETON_FILES_SHARED="true"
   ```

4. Pare quem escreve e gere o dump; o PostgreSQL do nó continua no ar:

   ```sh
   um() { docker compose -p <instância> --env-file /srv/skeleton/<instância>.env -f compose.standalone.yaml "$@"; }
   um stop web worker scheduler agent
   um exec -T postgres pg_dump -U postgres -d skeleton --schema=skeleton --schema=skeleton_deploy --format=custom > skeleton.dump
   ```

5. Restaure no servidor de dados:

   ```sh
   dados() { docker compose -p <instância>-dados --env-file /srv/data/<instância>.env -f deploy/data-server/compose.yaml "$@"; }
   dados exec -T postgres psql -U postgres -d skeleton -v ON_ERROR_STOP=1 \
     -c 'DROP SCHEMA IF EXISTS skeleton CASCADE' -c 'DROP SCHEMA IF EXISTS skeleton_deploy CASCADE'
   dados exec -T postgres pg_restore -U postgres -d skeleton --exit-on-error < skeleton.dump
   ```

6. Copie os anexos do volume `files` para a pasta compartilhada (NFS, EFS ou CephFS) que todos os nós montam, preservando os donos (o processo é o uid 10001):

   ```sh
   docker run --rm -v <instância>_files:/from:ro -v /srv/shared/<instância>/files:/to alpine cp -a /from/. /to/
   chown 10001:10001 /srv/shared/<instância>/files
   ```

   Quem usa um release com o extra `[s3]` pode levá-los a um bucket, preservando os caminhos, e pôr as variáveis do [S3](files.md) no lugar de `SKELETON_FILES_SHARED`.

7. Escreva as variáveis do nó (`0600`) e suba-o com o `compose.yaml`, **no mesmo projeto**. O PostgreSQL e o Redis antigos deixam de rodar, mas os volumes deles ficam:

   ```sh
   # /srv/skeleton/no-a.env; as variáveis de aplicativos (SKELETON_BUNDLED_APPS e as outras) iguais às de antes
   SKELETON_NODE_ID=no-a
   SKELETON_CLUSTER_PREFERRED=true
   SKELETON_PUBLIC_HOST=app.example.com
   SKELETON_INSTANCE_ENV_FILE=/srv/skeleton/instancia.env
   SKELETON_CA_FILE=/srv/skeleton/ca.crt
   SKELETON_FILES_SOURCE=/srv/shared/<instância>/files
   SKELETON_RUNTIME_DATABASE_URL=postgres://skeleton_runtime:<senha>@<dados>:<porta>/skeleton?sslmode=verify-full&sslrootcert=/etc/skeleton/ca.crt
   SKELETON_MIGRATION_DATABASE_URL=postgres://skeleton_owner:<senha>@<dados>:<porta>/skeleton?sslmode=verify-full&sslrootcert=/etc/skeleton/ca.crt
   ```

   ```sh
   docker compose -p <instância> --env-file /srv/skeleton/no-a.env -f compose.yaml up -d --build --remove-orphans
   ```

   Num servidor sem painel, acrescente `-f compose.proxy.yaml` para continuar atendendo pelo mesmo endereço até o balanceador assumir.
8. Confira o login, um anexo antigo e a página de atualizações. A partir daqui, o nó está pronto para receber outros: siga **Adicionar um nó** e ponha o [balanceador](#nós-de-app) na frente.

*Resultado esperado:* `/health/release/` mostra a mesma geração e a mesma versão de antes, as contas entram com a mesma senha e o mesmo segundo fator, e `cluster status` mostra o nó como primário. *Se falhar:* os volumes `postgres_data`, `instance` e `files` da instalação continuam como estavam no passo 4. Para voltar, repita o `up` com o `compose.standalone.yaml` e o arquivo de variáveis de antes; o que foi gravado depois do passo 7 não volta junto. Apague esses volumes só depois de um backup completo do cluster.

**Trazer uma instalação de fora dos containers.** Essa forma de instalar deixou de ser suportada (#932). Pare os serviços antigos; gere `pg_dump --format=custom` com a role owner e restaure com `pg_restore` no PostgreSQL do servidor de dados (já provisionado pelo bootstrap); execute `manage.py instance export-env` na instalação antiga; copie os anexos para o volume compartilhado (ou o bucket S3, preservando os caminhos de chave); suba o primeiro nó apontado para o novo banco com a configuração exportada. Os volumes do agente nascem vazios: ele instala o release publicado, e as apps precisam ser reinstaladas na mesma versão antes de reabrir o site.

*Resultado esperado:* login e anexos antigos funcionam normalmente no novo nó. *Se falhar:* a instalação original permanece intacta e pode ser retomada.

**Adicionar um nó.** Entregue o arquivo de configuração, o `ca.crt` do servidor de dados (`SKELETON_CA_FILE`), a pasta compartilhada dos anexos e as variáveis do nó, com um `SKELETON_NODE_ID` próprio e a URL do banco da role do papel dele: num seguidor, `SKELETON_AGENT_ROLE=follower` e `SKELETON_COORDINATION_DATABASE_URL` com a role `skeleton_agent`, nunca a owner. Suba o `compose.yaml`. O agente instala o release ativo do cluster e somente então inicia os serviços. Inclua o nó no balanceador apenas depois que `/health/ready/` responder `200`.

*Resultado esperado:* `cluster status` e a página **Nós** mostram o nó vivo, com web, worker e scheduler no ar, e `/health/release/` exibe a mesma geração dos demais. *Se falhar:* o nó não sobe código antigo graças a `--wait-for-agent`; inspecione `docker compose logs agent` (verificando a conexão ao banco, `primary_unreachable` ou `follower_release_mismatch`) e corrija antes de colocá-lo em rotação.

*Remover um nó:* retire-o do balanceador e pare o projeto; depois de 5 minutos sem sinal, use **Esquecer** na página **Nós** (#1239), ou `cluster forget <nó>` no primário. A tela recusa um nó que deu sinal há menos de 5 minutos (`node_recently_seen`) e o primário (`cannot_forget_primary`): transfira a liderança antes. As duas ações vão ao primário pelo barramento (`POST /cluster/forget` e `POST /cluster/handover`), são recusadas com operação pendente (`cluster_busy`) e exigem `updates.operate`, confirmação e autenticação recente.

**Desfechos de uma atualização no cluster (#1001).** O que fazer em cada um está no [roteiro de recuperação](deployment.md#roteiro-de-recuperação-1008).
- *O primário falha antes de liberar o tráfego:* ele volta sozinho à versão anterior (restaurando o backup quando as migrations já tinham mudado o banco) e só então manda os seguidores voltarem a servir a versão que tinham. A operação termina `cancelled` ou `restored`, e a plataforma recebe o alerta "Uma operação de atualização não terminou".
- *Um seguidor falha ao trocar de versão:* o banco já está migrado, então nada é revertido. O primário e os outros nós servem a versão nova; o nó que falhou fica fora do pool, com os serviços parados e o marcador de manutenção, e nunca volta à versão antiga. A operação termina `succeeded` com o nó em `out_of_pool`, a plataforma recebe o alerta "Atualização concluída; nós fora do pool" e a página **Nós** mostra o motivo. O nó tenta se atualizar sozinho a cada minuto e volta ao pool quando consegue.
- *Um seguidor falha antes de qualquer parada (`prepare`):* a operação termina `failed` sem manutenção e sem migration; nada mudou.

**Perda do primário.** Sem operação em andamento, não há ação manual: outro candidato assume automaticamente (confirme em `cluster status`). Com operação em curso, o novo primário a encontra no journal compartilhado e a reverte sozinho, como o primário faria; enquanto uma migration do primário anterior ainda estiver aberta no banco, ele espera (`migration_in_progress` em `cluster status`). Só quando o rollback não se aplica (tráfego já liberado, backup externo, `auto_rollback: false`) a manutenção permanece e o operador age no novo primário: leia o journal (`journal`) e execute `recover <op> abort|restore|complete` ([recuperação](deployment.md#backup-crash-e-recuperação)). Caso o cluster tenha apenas um candidato, restaure `storage_root` do backup em outro nó e promova-o a candidato.

*Resultado esperado:* `cluster status` e a página **Nós** indicam o novo primário com a época seguinte e, após o `recover`, a operação termina em `ready`, `cancelled` ou `restored` sem marcador de manutenção. *Se falhar:* `cluster_storage_not_shared` indica que os candidatos não enxergam o mesmo `storage_root` (corrija a montagem compartilhada); `not_primary` no `recover` indica que o comando deve ser executado no nó apontado como primário em `cluster status`.

**Failover do PostgreSQL.** Com a URL listando todos os hosts e `target_session_attrs=read-write`, novas conexões direcionam-se ao novo primário, e conexões persistentes são testadas antes do reuso (`CONN_HEALTH_CHECKS`). Requisições em curso durante a virada falham uma vez. Como o agente mantém a trava em conexão própria, um candidato a retoma após o failover na época seguinte.

*Resultado esperado:* `/health/ready/` volta a responder `200` em segundos em todos os nós e `cluster status` apresenta um primário. *Se falhar:* mantendo-se em `503`, confirme se a URL inclui o novo primário e `target_session_attrs=read-write` (`skeleton.W050` sinaliza a omissão); se usar PgBouncer, aponte-o para o novo primário.

**Queda do Redis.** Usuários já autenticados continuam navegando normalmente, enquanto login, MFA e o provedor OIDC ficam indisponíveis até o retorno do Redis. A sonda de prontidão responde `200` com `degraded` para evitar que o balanceador remova todos os nós de rotação.

*Resultado esperado:* ao retornar o Redis, `/health/ready/` deixa de reportar `degraded` e o login volta sem reinício. *Se falhar:* se `degraded` persistir após o retorno, revise `CACHE_URL` (o endereço estável do primário atrás do Sentinel) e a senha; o evento `health.probe_degraded` nos logs mostra desde quando a degradação ocorre.

## Limites

- Atualizações com migration ainda exigem janela de manutenção em todos os nós; a troca nó a nó aplica-se apenas a patches sem migration.
- Réplicas de leitura não são utilizadas: todas as consultas vão ao primário do PostgreSQL.
- Todos os nós usam a mesma imagem; os pedidos entre agentes dependem do PostgreSQL da instância, então sem banco também não há atualização nem instalação de apps.
- O local de armazenamento de cada organização fica em cache por processo por 60 s e é esquecido apenas no nó que grava a troca: os outros nós continuam resolvendo o local antigo por até 60 s. O upload confere a atribuição no banco sob a trava da organização e recusa (`storage_changed`) o arquivo gravado no local antigo, então a janela não deixa anexos no lugar errado; downloads de arquivos já gravados não mudam, pois a troca só é aceita para organizações sem arquivos ([armazenamento por organização](files.md)).
- O cliente Redis não implementa failover nativo: manter um endereço estável (Sentinel + HAProxy ou serviço gerenciado) é responsabilidade do operador.
