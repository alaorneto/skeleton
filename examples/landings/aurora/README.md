# Aurora

Landing page de exemplo, no formato de [landing page em pacote](../../../docs/landing-pages.md). Serve para a página inicial da plataforma e para a página pública de uma organização.

```sh
python manage.py appearance landing-check examples/landings/aurora
python manage.py appearance landing-build examples/landings/aurora --output aurora-1.0.0.zip
```

Envie o `.zip` em `/platform/appearance/landings/`. Para distribuí-la junto com uma app, copie o diretório para dentro da app, troque o `id` por `<app_id>.landing.aurora` e declare-a em `runtime.landing_pages`.
