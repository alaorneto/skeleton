# #42 — Corrigir validação de CPF com espaços

Labels: `bug`

## Comportamento observado
`validate_cpf(" 123.456.789-01 ")` retorna `False` quando há espaços nas pontas.

## Comportamento esperado
Espaços à esquerda e à direita devem ser ignorados antes de validar o CPF.

## Passos para reproduzir
1. Chamar `validate_cpf(" 123.456.789-01 ")`.

## Ambiente
Python 3.12, branch `main`.

## Causa provável
Falta `.strip()` antes de limpar os caracteres de formatação.

## Escopo
**Inclui**
- Ignorar espaços nas pontas em `validate_cpf`.

**Fora do escopo**
- Outros documentos fiscais.

## Abordagem técnica
- Módulos e arquivos: `validators/documents.py`, `tests/test_documents.py`

## Critérios de aceite
- [ ] `validate_cpf(" 123.456.789-01 ")` retorna `True`
- [ ] CPF inválido continua retornando `False`

## Plano de testes
- [ ] Unitários: regressão para CPF com espaços nas pontas

## Documentação a atualizar
- [ ] Não se aplica — comportamento esperado já documentado

## Riscos e dependências
- Parte de / depende de: nenhuma

## Definição de pronto
- [ ] Critérios de aceite verificados
- [ ] Plano de testes executado e registrado
- [ ] Documentação atualizada
- [ ] CI verde
- [ ] Commits com `Refs #42` e PR com `Closes #42`
- [ ] Aprovado pelo responsável
