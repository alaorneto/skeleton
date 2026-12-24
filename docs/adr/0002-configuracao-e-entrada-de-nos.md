# ADR 0002: configuração da instância e entrada de nós pela tela

- Situação: aceita (#1521)
- Data: 2026-12-24

## Contexto

Uma instalação de produção começa em [um nó, configurado pelo setup](../deployment.md#instalar-em-produção-1520). A #1521 pede que os outros nós entrem pela tela, sem `export-env`, sem copiar segredos e sem refazer o setup. Quatro fatos do código limitam a solução:

- **A configuração é lida antes de o Django existir**, por todo processo: web, worker, scheduler, comandos e a sonda do container (`skeleton/instance/resolve.py`, `skeleton/api/healthcheck.py`). Hoje ela vem do SQLite do nó (`standalone`) ou do ambiente (`cluster`, #673).
- **Um servidor novo não tem quem desenhe a tela de setup.** O setup é uma página do release, e o seguidor só instala o release depois de falar com o banco do cluster. Antes disso, só o agente e o inicializador estão no ar.
- **As credenciais do banco não nascem no agente.** `skeleton_owner` não cria roles nem troca senhas (`deploy/postgres/bootstrap.sql`), então o agente não consegue emitir uma credencial por nó. Todos os seguidores usam a role `skeleton_agent`.
- **Já existe transporte de segredo entre nós.** O token de uma fonte privada vai selado para a chave X25519 do primário (`deployment_agent/source_tokens.py`, #1043).

## Decisão

### 1. O PostgreSQL guarda a configuração e cada nó lê uma cópia local

Um terceiro modo, `SKELETON_INSTANCE_MODE=replicated`, junta os dois que existem:

- **A fonte é o schema `skeleton_deploy`.** Cada mudança grava uma revisão numerada com a configuração inteira. Os segredos ficam cifrados pela chave mestra, como no SQLite, e a chave mestra nunca vai para o banco.
- **A leitura continua no SQLite do nó.** O agente de cada nó copia para ele a revisão aplicada. Nenhum processo passa a depender do banco para ler a configuração, e `resolve.py` lê como em `standalone`.
- **Só o primário grava.** O web cifra o segredo e entrega a mudança ao agente local, que a leva ao primário pelo barramento. A role `skeleton_agent` só lê as revisões. A role runtime continua sem acesso ao schema.
- **Duas edições ao mesmo tempo não se sobrepõem:** a gravação informa a revisão que a pessoa viu, e uma revisão velha é recusada.

### 2. Uma mudança é aplicada nó a nó e volta sozinha se falhar

Gravar em `/platform/instance/` cria a revisão, e **Reiniciar** a aplica, como hoje. O primário percorre os nós com o marcador de drenagem da troca nó a nó (#682): tira o nó do balanceador, atualiza a cópia, reinicia os serviços e espera a prontidão. Antes de trocar a cópia, o agente testa a conexão se `DATABASE_URL` ou `CACHE_URL` mudou.

Se um nó não ficar pronto, ele recupera a cópia anterior e a aplicação para ali. Os nós ainda não alcançados continuam na revisão antiga, os já atualizados voltam a ela, e a tela mostra o nó e o motivo. Um nó que estava fora do ar aplica a revisão vigente quando volta.

### 3. O agente desenha a tela de entrada

No servidor novo, o inicializador já responde à porta enquanto não há release e já repassa o console de resgate ao agente. A tela de entrada usa o mesmo caminho: o agente a desenha e o inicializador só a repassa. Ela pede o token de primeiro acesso, impresso no log do agente como no setup, e só existe enquanto o nó não entrou.

O servidor novo sobe um arquivo Compose próprio, sem PostgreSQL, sem Redis e sem arquivo de configuração. O primeiro nó passa a usar o mesmo arquivo quando a instância cresce, mantendo o projeto e os volumes, como na #1520.

### 4. A entrada usa o endereço público, um código e uma aprovação

1. Na página **Nós**, quem tem `updates.operate` e autenticação recente dá nome ao nó e gera um **código** de uso único, válido por 15 minutos. O agente guarda só o digest.
2. Na tela do servidor novo, a pessoa informa o endereço da instância e o código. O agente novo cria um par de chaves X25519 e envia o código e a chave pública por HTTPS, com o certificado conferido.
3. As duas telas mostram a mesma **impressão** da chave, com 60 bits, em três grupos de quatro caracteres. Quem opera compara e **aprova** na página **Nós**.
4. O primário sela para aquela chave pública o que o nó precisa: chave mestra, URL runtime, URL da role `skeleton_agent`, CA do servidor de dados e interruptores de aplicativos. O pacote passa pelo web já cifrado e é apagado do banco na entrega ou no vencimento.
5. O agente novo testa o banco, o Redis e os anexos, grava a configuração, instala o release do cluster e começa a dar sinal. Uma falha aparece nas duas telas, e a tentativa seguinte usa outro código.

Toda recusa (código errado, usado, vencido ou cancelado) tem a mesma resposta. Há limite por IP, e cinco erros cancelam o código. Emissão, tentativa, aprovação, busca do pacote, entrega e cancelamento vão para a auditoria, sem valores. A busca é registrada antes de o pacote sair: se a inclusão terminar sem a entrada do nó, a página avisa que alguém já tem o que ele levava.

### 5. O nó entra sempre como seguidor

A credencial owner nunca é entregue pela rede. Um segundo candidato continua sendo configurado no servidor, com o `storage_root` compartilhado.

### 6. A instância é preparada uma vez

A página **Nós** confere o que falta para receber outro nó: banco e Redis por TLS num endereço que outro servidor alcança, anexos em S3 ou volume compartilhado e todos os agentes numa versão que conheça este protocolo. A senha de `skeleton_agent` é informada ali uma única vez. O agente a testa e a guarda no próprio armazenamento, só de escrita, como faz com o token de uma fonte.

### 7. Esquecer impede a volta, mas não revoga segredos

O cluster passa a manter a lista de nós admitidos. **Esquecer** tira o nó dela, e o agente de um nó fora da lista para os serviços em vez de se registrar de novo, como faz hoje no primeiro sinal. Voltar exige outro código.

Todos os seguidores usam a mesma role do banco, então a linha de um pedido no barramento não prova quem o fez. Em `replicated`, cada pedido e cada resposta levam um código de autenticação calculado com a chave X25519 do nó e a chave de transporte do primário. Sem isso, um servidor esquecido que guardou a senha poderia se passar por um nó admitido e aprovar a própria volta.

Isso basta para um servidor desativado. **Não basta para um servidor comprometido**, que continua conhecendo a chave mestra e as senhas compartilhadas. Nesse caso é preciso trocar as senhas das roles, girar a chave mestra e trocar os segredos que ela protegia. A tela diz isso ao esquecer um nó.

Para girar a chave mestra, o primário sela a chave nova para a chave pública de cada nó admitido e segue os dois passos de `instance rotate-key`: primeiro as duas chaves valem, depois a antiga sai.

### 8. Os modos atuais continuam

`standalone` e `cluster` não mudam. Quem já configura o cluster pelo ambiente não precisa migrar, e a inclusão pela tela existe só em `replicated`.

## Alternativas descartadas

**Fonte da configuração**

- **Ler direto do PostgreSQL na partida.** Era a sugestão da #1521. Todo processo abriria uma conexão antes do Django, inclusive a sonda do container. Com o banco fora, os containers cairiam em vez de responder `503`, e a role runtime precisaria ler a configuração. A cópia local evita os três problemas com a mesma fonte.
- **Só o SQLite de cada nó, sincronizado entre agentes.** Sem uma revisão central, não há como dizer qual nó está certo quando dois divergem.
- **Distribuir o arquivo de ambiente pela tela.** Mantém os segredos em texto claro no disco de cada servidor.

**Entrega dos segredos**

- **Código que já contém as credenciais.** Quem visse o código teria a instância, mesmo depois de ele vencer.
- **Código sem aprovação.** Tem um clique a menos, mas quem copiasse o código dentro dos 15 minutos levaria a chave mestra. A aprovação também revela uma chave trocada no caminho.
- **Aprovação sem código**, com o nó se anunciando sozinho. Deixaria qualquer servidor da internet criar pedidos na página **Nós**.
- **Canal próprio entre os nós.** Traria de volta a porta e os certificados que o barramento eliminou (#933, #938).
- **Credencial de banco temporária por código.** Exigiria uma role capaz de criar roles, e o nó novo precisaria do endereço e da CA do banco antes de entrar.

**Tela de entrada**

- **Usar o setup do release.** Exigiria instalar um release com um banco descartável só para mostrar a tela.

## Consequências

- O crescimento de um para vários nós deixa de passar por `export-env`. Mover o PostgreSQL, o Redis e os anexos continua sendo um roteiro com janela.
- Uma configuração errada deixa de derrubar todos os nós: ela para no primeiro que falhar.
- A instância ganha uma rota pública sem login, a da entrada. Ela só existe em `replicated` e responde `404` sem código aberto.
- A chave mestra passa a existir em todos os nós. O backup precisa guardá-la separada do dump, que agora contém a configuração cifrada.
- O backup automático das atualizações copia só o schema `skeleton`, então desfazer uma atualização não desfaz a configuração.
- Com um só candidato, perder o primeiro nó suspende atualizações e mudanças de configuração. O site continua no ar nos outros.
- O agente ganha tabelas em `skeleton_deploy` e uma versão nova. O modo só liga depois que todos os nós a executam.
- A tela de entrada recebe um código que vale segredos: ela só aceita HTTPS ou acesso local, por exemplo por túnel SSH.
