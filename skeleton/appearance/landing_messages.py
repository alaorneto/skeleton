"""Portuguese sentences of the landing page package errors (#1471), shared by the console and the pages."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext, gettext_lazy

__all__ = ["LANDING_ERROR_MESSAGES", "describe_landing", "landing_error_message"]

LANDING_ERROR_MESSAGES = {
    "archive": gettext_lazy(
        "O arquivo não é um zip válido de landing page (links, criptografia, nomes repetidos ou caminhos inseguros)."
    ),
    "too_large": gettext_lazy("O pacote passa do tamanho máximo (12 MiB o zip, 16 MiB descompactado)."),
    "too_many_files": gettext_lazy("O pacote tem mais de 120 arquivos."),
    "unexpected_file": gettext_lazy(
        "O nome %(path)s não vale: use letras minúsculas, números, ponto, hífen e sublinhado."
    ),
    "missing_manifest": gettext_lazy(
        "Falta o landing.json na raiz do pacote. Compacte o conteúdo da pasta, não a pasta."
    ),
    "manifest_json": gettext_lazy("O landing.json não é um objeto JSON válido (ou repete uma chave)."),
    "manifest_field": gettext_lazy("O landing.json não tem o campo %(item)s, ou ele tem o tipo errado."),
    "unknown_field": gettext_lazy("O landing.json tem o campo desconhecido %(item)s."),
    "format": gettext_lazy('Use "format": 1 no landing.json.'),
    "id": gettext_lazy(
        "O id precisa ter só letras minúsculas, números, ponto, hífen ou sublinhado (ex.: org.example.landing.aurora)."
    ),
    "version": gettext_lazy("A versão precisa ser semântica (ex.: 1.0.0)."),
    "text_field": gettext_lazy("O campo %(item)s é obrigatório, longo demais ou tem quebra de linha."),
    "publisher": gettext_lazy("O publicador precisa seguir a mesma regra do id."),
    "compatibility": gettext_lazy(
        "Informe em compatibility.skeleton uma faixa de versões do núcleo (ex.: >=0.40.0,<0.41.0)."
    ),
    "scopes": gettext_lazy("Em scopes, liste platform, organization ou os dois, sem repetir."),
    "fields": gettext_lazy("Em fields, use uma lista de até 40 campos."),
    "field_name": gettext_lazy(
        "O nome do campo %(item)s não vale: letras minúsculas, números e sublinhado, sem repetir outro campo nem um nome do núcleo."
    ),
    "field_kind": gettext_lazy(
        "O campo %(item)s tem tipo ou limite inválido (line, text, url, email, phone, bool ou package)."
    ),
    "field_default": gettext_lazy("O valor padrão do campo %(item)s não vale para o tipo dele."),
    "missing_page": gettext_lazy("Falta o index.html na raiz do pacote."),
    "not_text": gettext_lazy("O arquivo %(path)s precisa ser texto em UTF-8."),
    "file_size": gettext_lazy("O arquivo %(path)s passa do limite de %(item)s KiB."),
    "file_type": gettext_lazy(
        "O arquivo %(path)s não é de um tipo aceito (CSS, JS, PNG, JPEG, WebP, GIF, SVG ou WOFF2), ou o conteúdo não corresponde à extensão."
    ),
    "svg": gettext_lazy(
        "O SVG %(path)s usa algo não permitido (%(item)s). Exporte-o como SVG simples, ou escreva-o dentro do index.html."
    ),
    "font_file": gettext_lazy("A fonte %(path)s não é um WOFF2 válido."),
    "structure": gettext_lazy(
        "O index.html precisa de <!doctype html>, <html lang>, <head>, <title> e <body>, um de cada (falta %(item)s)."
    ),
    "html": gettext_lazy("index.html, linha %(line)s: a tag %(item)s está malformada."),
    "forbidden_tag": gettext_lazy("index.html, linha %(line)s: %(item)s não é permitido numa landing page."),
    "forbidden_attribute": gettext_lazy("index.html, linha %(line)s: o atributo %(item)s não é permitido."),
    "inline_script": gettext_lazy(
        "index.html, linha %(line)s: ponha o JavaScript num arquivo .js do pacote; script escrito na página não roda."
    ),
    "inline_handler": gettext_lazy(
        "index.html, linha %(line)s: troque %(item)s por addEventListener num arquivo .js do pacote."
    ),
    "reference": gettext_lazy("index.html, linha %(line)s: %(item)s não está no pacote."),
    "external_reference": gettext_lazy(
        "index.html, linha %(line)s: %(item)s vem de fora. Ponha o arquivo no pacote e cite-o pelo caminho relativo."
    ),
    "link": gettext_lazy(
        "index.html, linha %(line)s: o link %(item)s não vale. Use #seção, /caminho, https://, mailto: ou tel:."
    ),
    "marker_place": gettext_lazy(
        "index.html, linha %(line)s: um marcador não pode ficar em %(item)s. Use-o em texto ou num atributo entre aspas."
    ),
    "marker_syntax": gettext_lazy(
        "index.html, linha %(line)s: marcador malformado. Use {{ nome }}, {{#nome}}…{{/nome}} ou {{^nome}}…{{/nome}}."
    ),
    "marker_unknown": gettext_lazy(
        "index.html, linha %(line)s: %(item)s não é um campo declarado nem um nome do núcleo neste lugar."
    ),
    "marker_kind": gettext_lazy(
        "index.html, linha %(line)s: %(item)s não pode ser usado assim (só um campo url começa um endereço; seções e sim/não só abrem {{#nome}})."
    ),
    "marker_unclosed": gettext_lazy("index.html, linha %(line)s: a seção %(item)s não fecha na ordem certa."),
    "marker_limit": gettext_lazy("index.html, linha %(line)s: marcadores demais ou seções aninhadas demais."),
    "css_reference": gettext_lazy("%(path)s, linha %(line)s: url(%(item)s) não aponta para um arquivo do pacote."),
    "css_import": gettext_lazy("%(path)s, linha %(line)s: @import não é permitido; junte os arquivos CSS."),
    "incompatible_core": gettext_lazy("Este pacote não é compatível com a versão do núcleo instalada."),
    "same_version_changed": gettext_lazy("Já existe esta versão do pacote com outro conteúdo; aumente a versão."),
    "downgrade": gettext_lazy("Já está instalada uma versão mais nova deste pacote."),
    "too_many_packages": gettext_lazy("A instância já tem o máximo de 30 landing pages enviadas."),
    "id_belongs_to_app": gettext_lazy(
        "Este id pertence a uma landing page da app %(item)s, que é atualizada com a própria app."
    ),
}


def landing_error_message(code: str, *, path: str = "", line: int = 0, item: str = "") -> str:
    message = str(LANDING_ERROR_MESSAGES.get(code) or LANDING_ERROR_MESSAGES["archive"])
    text = message % {"path": path, "line": line, "item": item}
    if line and "%(line)s" not in str(LANDING_ERROR_MESSAGES.get(code, "")):
        text = gettext("%(text)s (linha %(line)s)") % {"text": text, "line": line}
    return text


def describe_landing(error: Any) -> str:
    """The sentence of a ``LandingError``."""
    return landing_error_message(error.code, path=error.path, line=error.line, item=error.item)
