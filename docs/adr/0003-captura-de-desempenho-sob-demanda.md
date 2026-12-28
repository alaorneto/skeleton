# ADR 0003: captura de desempenho sob demanda, pelo shell

- Situação: aceita (#1553, epic #1551)
- Data: 2026-12-28

## Contexto

Quem investiga uma página lenta numa instância real sabe quanto tempo ela levou, mas não por quê. O log `http.request` e o cabeçalho `Server-Timing` (#1014) dão o total de cada etapa e a **quantidade** de consultas. O OpenTelemetry (#176) precisa de um coletor externo e, por decisão, não leva o texto do SQL. `tools/page_cost.py` mostra as consultas, mas só em desenvolvimento, com o cliente de testes.

Falta ligar, pelo shell da instância, uma gravação temporária do que uma pessoa faz, com o tempo de cada etapa e de cada consulta, e desligá-la sem deixar custo. Quatro fatos do código limitam a solução:

- **A requisição pode cair em qualquer processo.** Um nó roda vários workers do Gunicorn, cada um com várias threads, e uma instância pode ter vários nós. Um interruptor visto por um só processo perderia a maior parte das requisições.
- **Os containers não têm privilégios.** Rodam com `cap_drop: ALL` e raiz somente leitura (`compose.yaml`).
- **O núcleo já está no caminho de cada consulta.** `skeleton/common/request_timing.py` instala um `execute_wrapper` em toda conexão e mede cada requisição. Hoje ele só soma.
- **O contrato proíbe guardar o que esta captura precisa guardar.** O `AGENTS.md` diz que a medição da requisição guarda só contagem e duração do SQL, nunca o texto, e que a observabilidade não leva identificador de pessoa.

## Decisão

### 1. Um gravador próprio, sobre a medição que já existe

A medição da requisição ganha um gravador opcional. Quando ele existe, o `execute_wrapper` entrega a ele cada consulta que já estava cronometrando. Quando não existe, o custo é um teste de atributo por consulta.

Fazer isso no núcleo é pouco código, porque as duas partes difíceis (interceptar toda conexão e delimitar a requisição) estão prontas. A comparação com as ferramentas existentes está em [Alternativas descartadas](#alternativas-descartadas).

### 2. Dois níveis de chave

- **A configuração da instância** `SKELETON_PERFORMANCE_CAPTURE` diz se a instância **pode** capturar: `on_demand` (padrão) ou `disabled`. Em `disabled`, nenhum código de captura roda.
- **Uma linha com prazo no banco** diz se está capturando **agora**, quem e até quando. Cada processo a lê no máximo a cada 5 segundos e guarda a resposta.

O banco é o único lugar que todos os processos de todos os nós já consultam, então um comando num nó vale para a instância inteira, sem reiniciar. O prazo faz a captura terminar mesmo que ninguém a desligue. Sem captura, uma requisição paga uma comparação de relógio, e um processo faz uma consulta indexada a cada 5 segundos.

Se a leitura falhar, vale "sem captura": a observação nunca derruba o que observa.

### 3. Uma pessoa por captura

Quem liga a captura informa a pessoa observada. As requisições das outras são descartadas sem gravar. Observar todo mundo é uma opção explícita (`--all`), porque muda o volume e o alcance sobre dados pessoais. Só há uma captura vigente por vez.

### 4. A gravação fica fora do tempo medido

O traço de cada requisição é acumulado em memória e gravado depois que a resposta está pronta e a transação dela terminou, num contexto novo. Gravar durante a requisição alteraria a medida e colocaria o traço numa transação que pode ser desfeita.

A pessoa observada espera alguns milissegundos a mais por requisição. O relatório mostra esse custo em separado (`capture_ms`), em vez de escondê-lo. Uma falha ao gravar não muda a resposta.

### 5. O que é gravado e o que nunca é

| Gravado | Nunca gravado |
|---|---|
| Etapas, consultas em ordem, duração, quantidade de linhas | Valores dos parâmetros do SQL |
| SQL com os marcadores do Django no lugar dos valores e `?` no lugar dos literais escritos no texto | Corpo, cabeçalhos, cookies e conteúdo da resposta |
| Padrão da rota, método e status | Caminho e query string |
| Arquivo, linha e função que pediu a consulta | Variáveis locais e argumentos |
| Pessoa observada, só na captura e não em cada traço | Organização e identificador de registro |

O texto do SQL chega ao `execute_wrapper` ainda sem os valores, que vêm num argumento à parte. O gravador usa esse argumento apenas para contar. A ausência de valores é, portanto, uma propriedade do ponto escolhido, e não o resultado de um filtro que alguém precise manter.

### 6. Só pelo shell

Não há tela, rota HTTP, OpenAPI nem CSV. Quem tem o shell da instância já consegue ler o banco, então a captura não lhe dá acesso novo. Pela web, daria a quem administra a plataforma uma visão do uso de cada pessoa, com uma superfície a mais para proteger. Ligar e desligar gera evento de segurança.

### 7. Prazo e tamanho limitados

Uma captura dura 15 minutos por padrão e no máximo 4 horas. Os traços são apagados 7 dias depois do fim, com o prazo configurável de 1 a 30 dias. Há limite de tamanho por traço e de quantidade por captura, e um traço cortado diz que foi cortado. A eliminação da identidade apaga as capturas da pessoa, e a exportação dos dados dela diz quando foi observada.

As tabelas são operacionais e globais: sem revisão, sem auditoria por linha e fora do gateway.

### 8. O plano de uma consulta sai sem executá-la

`EXPLAIN (GENERIC_PLAN)` aceita `$1`, `$2` sem os valores, o que combina com a decisão 5. Roda com a role runtime, para que o plano mostre o custo da RLS, em transação somente leitura e desfeita. `EXPLAIN ANALYZE` fica fora: ele executaria a consulta, inclusive as de escrita.

A opção existe a partir do PostgreSQL 16, a versão em que o projeto é testado. Num servidor anterior, só este comando é recusado, com o motivo; o resto da captura funciona.

## Alternativas descartadas

**Ferramenta pronta**

- **`django-silk`.** É a mais próxima do que se quer. Grava cabeçalhos, corpos e SQL com os valores em tabelas próprias, fora do contrato de tabelas, da retenção e das regras de dados pessoais. Precisa do middleware sempre instalado e traz uma interface web a proteger.
- **`django-debug-toolbar`.** Feita para desenvolvimento: depende de `DEBUG` e mostra o resultado dentro da própria página.
- **OpenTelemetry.** Continua sendo a opção para monitoração contínua. Exige coletor e reinício, e tirar dele a remoção do SQL mandaria o texto para fora da instância.
- **`cProfile`.** Desde o Python 3.12, um processo aceita um só perfil ativo: ligar o segundo levanta `ValueError`. Com várias threads por worker, duas requisições ao mesmo tempo já falhariam. O custo por chamada também distorce o tempo de código com muitas funções pequenas.
- **`py-spy`.** Lê a memória do processo com `ptrace`, que os containers não permitem.
- **`pg_stat_statements` e `auto_explain`.** Veem o banco inteiro, sem ligação com a requisição, e exigem mudar o servidor PostgreSQL.

**Onde guardar o estado**

- **Arquivo.** Vale só para um nó.
- **Variável de ambiente ou configuração da instância.** Só é lida na partida, então ligar e desligar exigiria reiniciar duas vezes, e o reinício apaga justamente o estado que se queria observar.
- **Sinal ao processo.** Alcança um worker por vez e não atravessa nós nem containers.
- **Chave no Redis.** Produção tem Redis, mas ele é um cache: a chave pode ser descartada a qualquer momento, e não há restrição que impeça duas capturas ao mesmo tempo. Os traços iriam para o banco de qualquer forma, e guardar o estado em outro lugar criaria duas verdades sobre a mesma captura.

## Consequências

- O `AGENTS.md` ganha uma exceção limitada: o texto normalizado do SQL e a pessoa observada podem ser guardados **durante uma captura vigente, no banco da própria instância e com prazo**. Em métricas, traces, logs e relatos de erro, a proibição continua inteira.
- `sk_observability` passa a ter modelos e migrations.
- Uma instância passa a guardar, por alguns dias, que rotas uma pessoa usou e quando. Quem liga a captura deve avisá-la.
- O que não passa pelo `execute_wrapper` não aparece como consulta: a confirmação da transação, a abertura de conexão e as leituras de um cursor do lado do servidor. O relatório mostra o tempo sem explicação, em vez de deixar a soma parecer completa.
- O tempo entre o navegador e o servidor continua fora. A captura ajuda a separá-lo (#1226), mas não o mede.
- Gravar mais tem custo: enquanto durar, cada requisição da pessoa observada fica um pouco mais lenta. Os números absolutos servem para achar a causa; para medir o ganho de uma correção, compare duas capturas.
