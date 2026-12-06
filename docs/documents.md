# Documentos para impressão em PDF

O núcleo gera documentos para impressão em PDF ([#1182](https://github.com/alaorneto/skeleton/issues/1182)). A organização cadastra **templates de documento**: o timbre (logo, cabeçalho, rodapé e papel de fundo) e a paginação (papel, orientação, margens, fonte e numeração das páginas). Cada documento emitido a partir de um registro tem o texto escrito em Markdown no editor do núcleo e sai formatado no PDF. O subsistema fica em `skeleton/documents` (label `sk_documents`) e chega às apps pela API de serviços.

## Motor de PDF

O motor é o [WeasyPrint](https://weasyprint.org/), que transforma HTML e CSS paginado em PDF ([#1183](https://github.com/alaorneto/skeleton/issues/1183)). Ele é o extra opcional `django-skeleton[pdf]` e precisa das bibliotecas de sistema Pango e HarfBuzz e de fontes instaladas ([deployment](deployment.md#settings-e-serviços)). A imagem oficial já traz tudo isso.

- `skeleton.documents.engine.load()` importa o motor só quando um documento é renderizado; `available()` diz se ele existe neste processo. Nenhum módulo do núcleo importa `weasyprint` no topo, o que um teste confere.
- Sem o motor, o núcleo parte normalmente: só a renderização falha, com `EngineUnavailable` (código `renderer_unavailable`).
- Nos testes, `needs_pdf_engine` marca o que renderiza. Sem o motor, o teste é pulado; com `SKELETON_TEST_REQUIRE_PDF_ENGINE=1` (ativo no CI), a falta do motor é um erro ([testes](testing.md)).
