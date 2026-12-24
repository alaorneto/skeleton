# Manutenção

A aplicação possui um único bloqueio de manutenção embutido: o **portão do deploy**, ligado e desligado exclusivamente pelo agente de deployment durante atualizações.

Manutenções planejadas — como trocar o servidor, intervir no banco de dados ou investigar incidentes — são feitas **na infraestrutura** (no proxy reverso ou no Coolify), pois ela continua disponível mesmo quando a aplicação está instável ou parada. O antigo modo de manutenção administrativo interno (a tela `/platform/maintenance/` e o comando correspondente na CLI) foi removido.

## O portão do deploy

| Aspecto | Comportamento |
|---|---|
| Quem liga e desliga | Apenas o agente de deployment, durante uma atualização ([deployment](deployment.md#inventário-manutenção-e-confirmação)) |
| Onde fica | No arquivo indicado por `SKELETON_MAINTENANCE_MARKER`, montado somente para leitura no processo web; em um cluster, existe um arquivo por nó, escrito pelo agente local |
| O que permanece aberto | Sondas de saúde (`/health/live/`, `/health/ready/`, `/health/release/`), `/metrics`, arquivos estáticos, requisições de smoke do agente (autenticadas pelo token de `SKELETON_DEPLOYMENT_SMOKE_TOKEN_FILE`) e o [console de resgate](updates.md#console-de-resgate) em `/deployment-rescue/`, que o web só repassa ao agente |
| Jobs | Worker e agendador entram em pausa (heartbeat `paused`) |

O portão protege duas etapas críticas: a execução de migrations (impedindo escritas enquanto o schema muda) e a verificação do novo release pelo agente usando o token de smoke **antes** de reabrir o tráfego público. Nunca remova o marcador manualmente — consulte [recuperação](deployment.md#backup-crash-e-recuperação) para saber quando e como intervir.

## A resposta

`skeleton.common.maintenance_response` constrói a resposta enquanto o portão está ativo:

- status `503`, cabeçalhos `Cache-Control: no-store` e `Retry-After: 60`;
- em `/api/` ou quando o cliente envia `Accept` JSON sem HTML: `{"code": "maintenance", "detail": "<mensagem>", "ends_at": null}` ([API](api.md));
- nos demais casos: a página autônoma `skeleton/maintenance.html`, renderizada sem `request` e sem context processors;
- requisições `HEAD` respondem com corpo vazio.

A página traz o link "Sou administrador" para o console de resgate. O console não é uma página do web: com o portão fechado, `MaintenanceMiddleware` repassa `GET` e `POST` de `/deployment-rescue/` ao agente pelo socket de controle (`skeleton/system/rescue.py`: formulário `application/x-www-form-urlencoded` de até 64 KiB, só o cookie do console, nunca a sessão do site) e devolve a página que o agente monta. O agente decide quem entra; o web não autentica, não guarda nada e não registra o caminho nem o cookie. Sem resposta do agente, a pessoa vê um aviso com "Tentar de novo". Com o portão aberto, o mesmo endereço redireciona para `/platform/updates/`.

Tokens de API não têm exceção: requisições com `Authorization: Bearer` também recebem `503`. Nas métricas, todas essas respostas recebem o rótulo `route="maintenance"`, nunca o caminho da requisição.

## Manutenção planejada pela infraestrutura

O princípio é sempre o mesmo: configure o proxy para servir uma página estática de manutenção com status `503` para o domínio e, só então, pare os serviços.

- **Coolify:** no recurso, pare os serviços `web`, `worker` e `scheduler` (o `agent` pode permanecer em execução). O proxy do Coolify (Traefik) exibirá a página de erro padrão; para servir uma página personalizada, configure no Traefik um middleware `errors` apontando para um serviço de HTML estático e mantenha-o ativo durante a janela.
- **Traefik próprio:** utilize um middleware `errors` (`status: ["502-504"]`) ligado a um serviço de página estática e desative o roteador do `web` ou pare o serviço.
- **Caddy:** use `handle_errors` com `respond "Em manutenção" 503` ou `file_server` servindo a página; para fechar o acesso explicitamente, aplique `respond 503` no site.
- **nginx:** configure `error_page 502 503 504 /maintenance.html;` apontando para um `location = /maintenance.html` interno; para fechar explicitamente, adicione `return 503;` ao bloco `server`.
- **Jobs:** pare `worker` e `scheduler` para que nenhuma tarefa execute durante a janela. A fila acumula normalmente e é drenada assim que os processos retornam, entregando webhooks, e-mails e notificações com atraso.

Em um cluster de vários nós, ative a manutenção no balanceador que atende todos os nós, e não nó a nó ([alta disponibilidade](high-availability.md)).

## Rotação das chaves de cifra

Os segredos gravados no banco usam sete keyrings Fernet independentes: `MFA_ENCRYPTION_KEYS`, `IDENTITY_PROVIDER_ENCRYPTION_KEYS`, `INTEGRATION_ENCRYPTION_KEYS` (webhooks e Web Push), `BILLING_ENCRYPTION_KEYS`, `REMOTE_INSTANCE_ENCRYPTION_KEYS`, `FILES_STORAGE_ENCRYPTION_KEYS` e `APP_SECRET_ENCRYPTION_KEYS` (segredos das apps, corpos dos webhooks que elas recebem e as colunas `AppSecretField` dos modelos das apps, [#1341](https://github.com/alaorneto/skeleton/issues/1341)). Cada um é uma lista ordenada: a primeira chave cifra e todas decifram. Para aposentar uma chave antiga sem perder dado ([#904](https://github.com/alaorneto/skeleton/issues/904)):

1. Faça backup protegido e confirme a recuperação com as chaves atuais.
2. Distribua a lista `nova,antiga` a todos os processos e reinicie.
3. Recifre o keyring, offline e com a credencial de migração:

```sh
DJANGO_SETTINGS_MODULE=config.settings.migrate .venv/bin/python manage.py rotate_encryption_keys --keyring INTEGRATION_ENCRYPTION_KEYS --dry-run
DJANGO_SETTINGS_MODULE=config.settings.migrate .venv/bin/python manage.py rotate_encryption_keys --keyring INTEGRATION_ENCRYPTION_KEYS
```

4. Só depois remova a chave antiga da lista e reinicie. Guarde-a enquanto existirem backups que dependem dela.

O comando descobre as colunas pelo registro de `EncryptedTextField` (`skeleton.common.crypto.encrypted_fields`), inclusive as `AppSecretField` das apps, e trata o MFA, que fica no JSON do allauth, à parte. Tabelas globais são recifradas numa transação por tabela; tabelas de organização, organização por organização, cada uma na própria transação e no `system_context` dela. Em cada transação todas as linhas são decifradas antes da primeira gravação: sem a chave antiga, nada daquela transação muda e o comando falha. `--all` passa por todos os keyrings; `--dry-run` decifra e conta sem gravar; um keyring desconhecido ou vazio falha fechado. A saída traz apenas contagens e IDs, nunca valores ou chaves. `rotate_mfa_keys` e `rotate_identity_provider_keys` continuam valendo como atalhos do mesmo comando.

O formulário que espera a confirmação de identidade também é cifrado com `MFA_ENCRYPTION_KEYS` ([autenticação](authentication-sso.md)), mas vive poucos minutos na sessão e não entra na recifragem: retirada a chave antiga, uma ação que ainda dependa dela só precisa ser repetida.

O texto vazio nunca é cifrado: um segredo opcional em branco (como o de um local de armazenamento em diretório) é gravado e lido como texto vazio e não exige o keyring; a recifragem transforma em texto vazio um vazio cifrado gravado antes dessa regra. A chave mestra do SQLite da instância tem rotação própria (`manage.py instance rotate-key`, [deployment](deployment.md)).

## Retenção em segundo plano

O worker executa `system.recent_access_retention` no contexto de sistema de cada organização. Os lotes de 500 compartilham a transação do job. As travas só são liberadas ao término dessa transação. Consulte a [política de acessos recentes](privacy.md#acessos-recentes) antes de ajustar o prazo.

## Limites

- Manutenção não substitui backup: o plano de backup e recuperação de desastre está em [backup e recuperação](backup-recovery.md).
- O portão do deploy não deve ser usado para manutenções planejadas: apenas o agente o manipula, como parte do protocolo de atualização.
- Se uma instância antiga for atualizada a partir de uma versão com a manutenção administrativa **ativa**, o site voltará aberto ao subir o novo release; desative-a antes de atualizar e controle a janela pela infraestrutura.
