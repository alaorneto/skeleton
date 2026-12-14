"""Design tokens of the Skeleton design system (v6), as FigCraft variables.

Values follow docs/ui-design.md: fixed base neutrals, the 12 theme tokens,
the five fixed state tones and the categorical palette, each in the light
(`Claro`) and dark (`Escuro`) modes. `web` is the CSS custom property that
carries the token in frontend/src/tokens.css (empty only for white text on the
brand, which the CSS writes as `text-white`); tests/unit/test_design_tokens.py
checks that both sides agree.
"""

MODES = ("Claro", "Escuro")

# name: (light, dark, css property, description)
COLORS: dict[str, tuple[str, str, str, str]] = {
    # Base neutrals: fixed in every theme.
    "base/ground": ("#FAFBFD", "#0A0C12", "--color-canvas", "Chão da página"),
    "base/card": ("#FFFFFF", "#11141C", "--color-neutral-primary-soft", "Cartões, cabeçalho, tabelas e campos"),
    "base/wash": ("#F1F5F9", "#1B2030", "--color-neutral-secondary-soft", "Trilhos, hover neutro, esqueletos"),
    "base/table-head": ("#ECF1F6", "#1C2333", "--color-table-head", "Fundo do cabeçalho de tabelas"),
    "base/row-hover": (
        "#F5FAFA",
        "#162029",
        "--color-row-hover",
        "Realce e zebra de linhas de tabela (cinza claro azul-esverdeado, distinto do cabeçalho)",
    ),
    "base/line": ("#E2E8F0", "#2A3142", "--color-default", "Divisórias e bordas estruturais"),
    "base/edge": ("#7C8BA1", "#64748B", "--color-default-medium", "Contorno de controles"),
    "base/secondary": ("#5B6B82", "#94A3B8", "--color-body-subtle", "Metadados, descrições e rótulos auxiliares"),
    "base/strong": ("#475569", "#CBD5E1", "--color-default-strong", "Apoio forte e hover do contorno"),
    "base/disabled": (
        "#5E6D82",
        "#8B9BB2",
        "--color-fg-disabled",
        "Texto de controle desabilitado (contraste AA >= 4,5:1)",
    ),
    "base/body": ("#0F172A", "#E2E8F0", "--color-body", "Corpo de texto"),
    "base/heading": ("#0F172A", "#F1F5F9", "--color-heading", "Títulos"),
    "base/on-primary": ("#FFFFFF", "#FFFFFF", "", "Texto sobre a marca e sobre o perigo (branco nos dois modos)"),
    "base/inverso": ("#0F172A", "#E2E8F0", "--color-inverse", "Fundo do aviso Desfazer e da dica"),
    "base/sobre-inverso": ("#FFFFFF", "#0F172A", "--color-on-inverse", "Texto sobre o fundo inverso"),
    "base/véu": ("#0F172A66", "#000000A6", "--color-dark-backdrop", "Fundo atrás de diálogos e painéis"),
    # Theme: the only 12 colour tokens a product swaps.
    "tema/marca": ("#3859ED", "#3859ED", "--color-brand", "Botão primário, foco, item ativo, contador"),
    "tema/marca-hover": ("#2D49D0", "#2D49D0", "--color-brand-strong", "Hover e active do botão primário"),
    "tema/link": ("#2D49D0", "#759AFF", "--color-fg-brand", "Links, abas ativas, trilha clicável"),
    "tema/marca-tinta": ("#253CA8", "#A9BBFF", "--color-fg-brand-strong", "Texto sobre a névoa da marca"),
    "tema/marca-névoa": (
        "#F1F5FF",
        "#151B3D",
        "--color-brand-softer",
        "Fundo do item ativo, cartão escolhido, botão suave",
    ),
    "tema/marca-névoa-linha": ("#C7D8FF", "#27306B", "--color-brand-subtle", "Borda do chip ativo e do botão suave"),
    "tema/foco": ("#3859ED", "#759AFF", "--color-focus", "Anel de foco (2 px, afastado 2 px)"),
    "tema/identidade": ("#334155", "#CBD5E1", "--color-identity", "Avatar e ladrilho de ícone"),
    "tema/identidade-névoa": ("#EEF2F7", "#1B2030", "--color-identity-soft", "Fundo do avatar e do ladrilho"),
    "tema/identidade-linha": ("#CBD5E1", "#334155", "--color-identity-line", "Série concluída em faixas"),
    "tema/identidade-média": ("#64748B", "#64748B", "--color-identity-medium", "Medidores e série secundária"),
    "tema/identidade-suave": ("#94A3B8", "#475569", "--color-identity-subtle", "Série terciária"),
    # Five fixed state tones: never follow the theme.
    "estado/feito/fundo": ("#DCFCE7", "#052E16", "--color-success-soft", "Feito: concluído, pago, ativo, confirmado"),
    "estado/feito/texto": ("#14532D", "#86EFAC", "--color-fg-success-strong", ""),
    "estado/feito/borda": ("#BBF7D0", "#14532D", "--color-success-subtle", ""),
    "estado/andamento/fundo": (
        "#EFF6FF",
        "#0F1F3D",
        "--color-info-soft",
        "Em andamento: acontecendo agora; informação neutra",
    ),
    "estado/andamento/texto": ("#1E40AF", "#93C5FD", "--color-fg-info", ""),
    "estado/andamento/borda": ("#BFDBFE", "#1E3A8A", "--color-info-subtle", ""),
    "estado/andamento/sólido": ("#2563EB", "#3B82F6", "--color-info", ""),
    "estado/atenção/fundo": (
        "#FEF3C7",
        "#3B2A06",
        "--color-warning-soft",
        "Atenção: pede ação de uma pessoa; pendente",
    ),
    "estado/atenção/texto": ("#92400E", "#FBBF24", "--color-fg-warning", ""),
    "estado/atenção/borda": ("#FDE68A", "#78350F", "--color-warning-subtle", ""),
    "estado/atenção/sólido": (
        "#D97706",
        "#D97706",
        "--color-warning",
        "Faixa de 4 px da confirmação que não se desfaz",
    ),
    "estado/falha/fundo": ("#FEE2E2", "#3F0D0D", "--color-danger-soft", "Falha: recusado, bloqueado, irreversível"),
    "estado/falha/texto": ("#991B1B", "#FCA5A5", "--color-fg-danger-strong", ""),
    "estado/falha/borda": ("#FECACA", "#7F1D1D", "--color-danger-subtle", ""),
    "estado/falha/link": (
        "#B91C1C",
        "#F87171",
        "--color-fg-danger",
        "Texto do botão de perigo em contorno e dos links de erro",
    ),
    "estado/falha/sólido": ("#DC2626", "#DC2626", "--color-danger", "Botão de perigo e contorno do campo com erro"),
    "estado/neutro/fundo": (
        "#F8FAFC",
        "#0D1018",
        "--color-neutral-soft",
        "Neutro: rascunho, agendado, inativo, encerrado",
    ),
    "estado/neutro/texto": ("#0F172A", "#E2E8F0", "--color-fg-neutral", ""),
    "estado/neutro/borda": ("#E2E8F0", "#2A3142", "--color-neutral-subtle", ""),
    # Categorical palette: a dot beside the name, never a fill; meanings belong to the product.
    "categoria/blue": ("#2563EB", "#60A5FA", "--color-category-blue", ""),
    "categoria/green": ("#16A34A", "#4ADE80", "--color-category-green", ""),
    "categoria/amber": ("#D97706", "#FBBF24", "--color-category-amber", ""),
    "categoria/red": ("#E11D48", "#FB7185", "--color-category-red", ""),
    "categoria/purple": ("#7C3AED", "#A78BFA", "--color-category-purple", ""),
    "categoria/teal": ("#0D9488", "#2DD4BF", "--color-category-teal", ""),
    "categoria/gray": ("#64748B", "#94A3B8", "--color-category-gray", ""),
    "categoria/pink": ("#DB2777", "#F472B6", "--color-category-pink", ""),
}

THEME_TOKENS = [name for name in COLORS if name.startswith("tema/")]

# Icon colour: one stroke variable whose modes alias the colour tokens, so an
# icon instance picks its colour by mode (collection "Ícone") and still follows
# the light/dark mode of the frame around it.
ICON_TONES: dict[str, str] = {
    "Corpo": "base/body",
    "Secundário": "base/secondary",
    "Desabilitado": "base/disabled",
    "Marca": "tema/marca",
    "Link": "tema/link",
    "Marca tinta": "tema/marca-tinta",
    "Sobre a marca": "base/on-primary",
    "Sobre o inverso": "base/sobre-inverso",
    "Identidade": "tema/identidade",
    "Feito": "estado/feito/texto",
    "Andamento": "estado/andamento/texto",
    "Atenção": "estado/atenção/texto",
    "Falha": "estado/falha/link",
}

NUMBERS: dict[str, tuple[float, str]] = {
    "espaço/2": (2, "Entre ícone e texto muito próximos"),
    "espaço/4": (4, ""),
    "espaço/6": (6, "Rótulo e campo; campo e ajuda"),
    "espaço/8": (8, ""),
    "espaço/12": (12, "Entre botões e entre cartões de escolha"),
    "espaço/16": (16, "Entre campos; calha; barra de filtros à tabela"),
    "espaço/24": (24, "Título e conteúdo; margem interna dos cartões"),
    "espaço/32": (32, "Entre blocos; cabeçalho à primeira seção"),
    "espaço/48": (48, "Respiro no fim da página"),
    "raio/marcador": (6, "Marcador e dica"),
    "raio/controle": (8, "Botões, campos, mensagens"),
    "raio/cartão": (12, "Cartões, tabelas, diálogos"),
    "raio/pílula": (999, "Pílulas, contadores, avatares (9999px no CSS; 999 basta)"),
    "alvo/chip": (32, "Chip, ação dentro de linha, botão pequeno"),
    "alvo/filtro": (36, "Barra de filtros, botão de ícone do cabeçalho"),
    "alvo/controle": (40, "Botão e campo"),
    "alvo/toque": (44, "Mínimo de qualquer alvo no celular"),
    "alvo/linha": (56, "Linha de tabela inteira clicável (52 a 60)"),
    "alvo/cartão-escolha": (72, "Cartão de escolha"),
    "tipo/legenda": (12, ""),
    "tipo/rótulo": (13, ""),
    "tipo/corpo": (14, ""),
    "tipo/descrição": (15, ""),
    "tipo/seção": (17, ""),
    "tipo/bloco": (18, ""),
    "tipo/indicador": (24, ""),
    "tipo/página": (28, ""),
    "grade/colunas": (12, ""),
    "grade/calha": (16, ""),
    "grade/contêiner": (1280, "Largura máxima do conteúdo"),
    "casco/trilho": (256, "Largura do trilho e da marca no cabeçalho"),
    "casco/cabeçalho": (64, "Altura do cabeçalho"),
    "ícone/espessura": (1.75, "Espessura do traço dos ícones (v6)"),
}

# name: (size, line height, weight, letter spacing px, family)
TEXT_STYLES: dict[str, tuple[float, float, int, float, str]] = {
    "Título/Página": (28, 36, 600, -0.42, "sans"),
    "Título/Página celular": (24, 32, 600, -0.36, "sans"),
    "Título/Bloco": (18, 28, 600, 0, "sans"),
    "Título/Seção": (17, 24, 600, 0, "sans"),
    "Título/Indicador": (24, 32, 600, 0, "sans"),
    "Texto/Descrição": (15, 22, 400, 0, "sans"),
    "Texto/Corpo": (14, 20, 400, 0, "sans"),
    "Texto/Corpo médio": (14, 20, 500, 0, "sans"),
    "Texto/Corpo forte": (14, 20, 600, 0, "sans"),
    "Texto/Rótulo": (13, 18, 500, 0, "sans"),
    "Texto/Apoio": (13, 18, 400, 0, "sans"),
    "Texto/Legenda": (12, 16, 400, 0, "sans"),
    "Texto/Legenda média": (12, 16, 500, 0, "sans"),
    "Texto/Cabeçalho de tabela": (12, 16, 600, 0, "sans"),
    "Texto/Código": (13, 18, 400, 0, "mono"),
    "Texto/Link": (14, 20, 400, 0, "sans"),
    "Texto/Número": (14, 20, 400, 0, "sans"),
    "Texto/Legenda tabular": (12, 16, 400, 0, "sans"),
    "Título/Capa": (48, 56, 600, -0.72, "sans"),
}

# What a text style carries beyond size, line and weight. Overrides set on a
# styled layer do not survive saving, so each variation is a style of its own.
TEXT_STYLE_EXTRAS: dict[str, dict] = {
    "Título/Indicador": {"features": {"tnum": True}},
    "Texto/Link": {"textDecoration": "underline"},
    "Texto/Número": {"features": {"tnum": True}},
    "Texto/Legenda tabular": {"features": {"tnum": True}},
}
