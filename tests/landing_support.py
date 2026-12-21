"""Builders of landing page packages for the tests of epic #1475 (format of #1471), in memory."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from tests.theme_package_support import FONT, LOGO_SVG, png

PAGE = """<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8"><title>{{ headline }} · {{ site_name }}</title>
<meta property="og:image" content="img/hero.png">
<link rel="stylesheet" href="css/site.css">
<script src="js/site.js" defer></script>
</head>
<body class="page">
<h1>{{ headline }}</h1>
{{#about}}<p class="about">{{ about }}</p>{{/about}}
<img src="img/hero.png" srcset="img/hero.png 1x, img/hero.png 2x" alt="{{ headline }}">
<a class="login" href="{{ login_url }}">Entrar</a>
{{#main}}<a class="buy" href="{{ signup_url }}&addons={{ extra_code }}">{{ name }}{{#price}} por {{ price }}{{/price}}</a>{{/main}}
{{^main}}<a class="talk" href="tel:{{ phone_digits }}">Fale com a gente</a>{{/main}}
{{#site}}<a class="site" href="{{ site }}">Site</a>{{/site}}
</body>
</html>
"""


def manifest(**changes: Any) -> dict[str, Any]:
    """The example ``landing.json``; ``key=None`` removes a key."""
    value: dict[str, Any] = {
        "format": 1,
        "id": "org.example.landing.aurora",
        "version": "1.0.0",
        "name": "Aurora",
        "description": "Página de apresentação da Aurora.",
        "compatibility": {"skeleton": ">=0.0.0"},
        "scopes": ["platform", "organization"],
        "fields": [
            {"name": "headline", "kind": "line", "label": "Título", "default": "Atenda melhor", "max_length": 80},
            {"name": "about", "kind": "text", "label": "Sobre"},
            {"name": "site", "kind": "url", "label": "Site"},
            {"name": "phone", "kind": "phone", "label": "Telefone", "default": "+55 (11) 4000-0000"},
            {"name": "main", "kind": "package", "label": "Pacote", "default": "core"},
            {"name": "extra", "kind": "package", "label": "Add-on", "default": "plus"},
        ],
    }
    for key, change in changes.items():
        if change is None:
            value.pop(key, None)
        else:
            value[key] = change
    return value


def files(
    changes: dict[str, bytes | None] | None = None,
    *,
    page: str = PAGE,
    manifest_value: dict[str, Any] | None = None,
) -> dict[str, bytes]:
    """Every file of the example package; ``changes`` adds or (with ``None``) removes a path."""
    content: dict[str, bytes] = {
        "landing.json": json.dumps(manifest_value or manifest(), ensure_ascii=False).encode(),
        "index.html": page.encode(),
        "css/site.css": b'@font-face{font-family:A;src:url("../fonts/a.woff2")}\n.page{background:url(../img/logo.svg)}\n',
        "js/site.js": b"document.documentElement.dataset.ready = 'yes';\n",
        "img/hero.png": png(16, 16),
        "img/logo.svg": LOGO_SVG.encode(),
        "fonts/a.woff2": FONT,
        "README.md": b"# Aurora\n",
        "LICENSES/OFL.txt": b"SIL Open Font License\n",
    }
    for path, value in (changes or {}).items():
        if value is None:
            content.pop(path, None)
        else:
            content[path] = value
    return content


def make_zip(content: dict[str, bytes]) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, data in content.items():
            archive.writestr(path, data)
    return stream.getvalue()


def write_directory(root: Path, content: dict[str, bytes]) -> Path:
    for path, data in content.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return root


APP_ID = "org.example.landingdemo"


def register_landing_app(root: Path, *, pages: dict[str, dict[str, bytes]] | None = None, label: str = "landing_demo"):
    """Register an in-memory app that ships ``pages`` (slug → files); pair with ``unregister_landing_app``."""
    from skeleton.appearance.landings import reset_landings_cache
    from skeleton.system.app_registry import AppLandingDeclaration, AppManifest, register_app

    content = pages or {"aurora": files(manifest_value=manifest(id=f"{APP_ID}.landing.aurora"))}
    declarations = tuple(
        AppLandingDeclaration(slug, str(write_directory(root / label / slug, value).resolve()))
        for slug, value in content.items()
    )
    reset_landings_cache(apps=True)
    return register_app(
        AppManifest(
            app_label=label,
            label="Demo de landing pages",
            description="Fixture",
            app_id=APP_ID,
            version="1.2.0",
            landing_pages=declarations,
        )
    )


def unregister_landing_app(label: str = "landing_demo") -> None:
    from skeleton.appearance.landings import reset_landings_cache
    from skeleton.system.app_registry import unregister_app

    unregister_app(label)
    reset_landings_cache(apps=True)
