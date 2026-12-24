"""Turn one screen specification into a frame made of library instances."""

from __future__ import annotations

import re

from components import box
from figcraft_script import var

TONE = {"feito": "Feito", "andamento": "Em andamento", "atencao": "Atenção", "falha": "Falha", "neutro": "Neutro"}
NOTE = {"info": "Informação", "sucesso": "Sucesso", "atencao": "Atenção", "erro": "Erro"}
LINK_ICONS = {
    "calendar": "calendar",
    "users": "users",
    "settings": "settings",
    "document": "document",
    "money": "credit-card",
    "chart": "chart-bar",
    "bell": "bell",
    "lock": "lock",
    "organization": "building",
    "apps": "cube",
    "cube": "cube",
    "puzzle": "puzzle-piece",
}
VERBS = (
    ("nov", "plus"),
    ("criar", "plus"),
    ("adicionar", "plus"),
    ("incluir", "plus"),
    ("cadastrar", "plus"),
    ("acrescentar", "plus"),
    ("convidar", "user-plus"),
    ("editar", "pencil"),
    ("alterar", "pencil"),
    ("imprimir", "printer"),
    ("exportar", "arrow-down-tray"),
    ("baixar", "arrow-down-tray"),
    ("importar", "arrow-up-tray"),
    ("enviar", "arrow-up-tray"),
    ("anexar", "arrow-up-tray"),
    ("excluir", "trash"),
    ("remover", "trash"),
    ("eliminar", "trash"),
    ("cancelar", "close"),
    ("voltar", "arrow-left"),
    ("copiar", "copy"),
    ("tentar", "refresh"),
    ("atualizar", "refresh"),
    ("continuar", "arrow-right"),
    ("entrar", "login"),
    ("sair", "logout"),
    ("salvar", "check"),
    ("confirmar", "check"),
    ("aprovar", "check"),
    ("registrar", "check"),
    ("assinar", "check"),
)
FATAL = ("excluir", "eliminar", "apagar", "anonimizar", "dar baixa", "recusar")
DESTROY = (
    "revogar",
    "excluir",
    "eliminar",
    "anonimizar",
    "remover",
    "sair",
    "cancelar",
    "descartar",
    "desativar",
    "encerrar",
    "apagar",
    "suspender",
    "estornar",
    "retirar",
    "desconectar",
    "limpar",
)
BOTTOM_ARCH = {"formulario", "confirmacao", "etapas", "editor"}
# A row offers an action only when its state allows it.
BLOCKED = {
    "ativar": ("ativa", "ativo", "em uso", "não contratada"),
    "desativar": ("inativo", "inativa", "desativado"),
    "revogar": ("revogado", "revogada", "expirado", "inativa"),
    "pagar": ("paga",),
    "receber": ("paga",),
    "desligar": ("desligada", "desligado"),
    "arquivar": (),
    "retirar": ("retirada", "em uso"),
    "tornar primário": ("sem sinal",),
    "marcar como lido": ("lido",),
    "aplicar às existentes": ("ignorada",),
    "liberar espaço": ("ok",),
    "anexar termo": ("revogado",),
    "validar": ("validado",),
    "verificar": ("verificado",),
    "verificar agora": ("verificado",),
    "retirar pedido": ("recusado",),
    "reenviar": ("entregue", "na fila", "concluído", "tentando de novo"),
    "assumir": ("atribuída",),
    "atribuir": ("em uso", "bloqueada"),
    "dar baixa": ("paga", "anulada"),
    "travar": ("travada",),
    "analisar": ("concluído", "recusado"),
    "registrar chegada": ("aguardando", "em atendimento"),
    "registrar emissão": ("cancelamento pendente",),
    "enviar nota": ("emitida",),
    "desfazer": ("sem par no livro",),
    "tentar de novo": ("criada",),
    "tirar do mês": ("fora do mês",),
    "cancelar envio": ("enviada", "cancelada"),
    "autorizar": ("autorizada*",),
    "baixar": ("com 2 erros",),
}
FINAL = re.compile(
    r"não muda mais|não pode ser|selad|sela |não volta|não podem? ser|deixa de funcionar|"
    r"nunca podem|conjunto novo|de novo por DNS",
    re.I,
)
COPY = re.compile(r"(seu )?link|token$|endereço (do|para)", re.I)
PICKS = re.compile(
    r"^(grupos |quem |escopos|eventos|apps do pacote|tipos de atendimento|agendas com|dias da semana|"
    r"$^)",
    re.I,
)
FULL_WIDTH_KINDS = {"table", "day", "week", "chart", "links", "compare", "call"}


def tail(value):
    """'Rótulo:tom' -> (label, tone)."""
    label, _, tone = str(value).rpartition(":")
    return (label, TONE[tone]) if tone in TONE else (str(value), "Neutro")


class Composer:
    def __init__(self, s, lib, icons, *, org="Organização Exemplo", mobile=False, product="Skeleton", heights=None):
        self.s, self.lib, self.icons, self.org, self.mobile = s, lib, icons, org, mobile
        self.pad, self.product, self.heights = 16 if mobile else 32, product, heights or {}

    # -- helpers ----------------------------------------------------------------------
    def put(self, owner, slot, key, props=None, name=None, **layer):
        """Insert a component into a slot of an instance."""
        ref = self.s.cmd("instance.slotInsert", {"id": owner, "slot": slot, "component": self.lib[key]}, keep=True)
        self.dress(ref, props, name, layer)
        return ref

    def add(self, parent, key, props=None, name=None, **layer):
        ref = self.s.cmd("instance.create", {"component": self.lib[key], "parent": parent}, keep=True)
        self.dress(ref, props, name, layer)
        return ref

    def dress(self, ref, props, name, layer):
        if props:
            self.s.cmd(
                "instance.setProperties",
                {"ids": [ref], "properties": {k: (v if v != "" else " ") for k, v in props.items()}},
            )
        if name:
            layer["name"] = str(name)[:60]
        if layer:
            self.s.set(ref, **layer)

    def verb_icon(self, label):
        low = label.lower()
        return next((ic for key, ic in VERBS if low.startswith(key)), None)

    def button(self, owner, slot, label, kind, small=False, parent=False, **layer):
        ic = self.verb_icon(label)
        props = {"Tipo": kind, "Tamanho": "Pequeno" if small else "Padrão", "Rótulo": label}
        if ic and not small:
            props.update({"Mostrar ícone": True, "Ícone": self.icons[ic]})
        return (
            self.add(owner, "Botão", props, label, **layer)
            if parent
            else self.put(owner, slot, "Botão", props, label, **layer)
        )

    def fill(self):
        return {"sizingH": "fill"}

    # -- screen -----------------------------------------------------------------------
    def screen(self, d, x, y, mode="Claro"):
        s = self.s
        shell = self.shell = d["shell"]
        w = 375 if self.mobile else 1440
        rail = shell in ("org", "platform", "account") and not self.mobile
        root = s.frame(
            None,
            d["name"],
            x=x,
            y=y,
            width=w,
            height=812 if self.mobile else 900,
            layout="horizontal" if rail else "vertical",
            gap=0,
            crossAlign="min",
            sizingH="fixed",
            sizingV="hug",
            minHeight=812 if self.mobile else self.heights.get(d["context"], 900) if rail else 900,
            fill=var("base/ground"),
            clip=True,
        )
        s.mode(root, "Cores", mode)
        self.width = w
        if rail:
            r = self.add(root, "Trilho da área", {"Contexto": d["context"], "Atual": d["active"]})
            s.set(r, sizingV="fill")
            col = s.frame(root, "Principal", layout="vertical", gap=0, crossAlign="min", sizingH="fill", sizingV="hug")
            self.add(col, "Cabeçalho", **self.fill())
            self.w = 1120
        elif shell in ("org", "platform", "account"):
            col = root
            self.add(col, "Cabeçalho do celular", **self.fill())
            self.w = w - 2 * self.pad
        elif shell == "print":
            col = root
            bar = self.add(col, "Barra de impressão", {"Título": d["title"]}, **self.fill())
            for label in d.get("secondary") or ["Voltar"]:
                self.button(bar, "Ações", label, "Secundário")
            self.button(bar, "Ações", d.get("primary") or "Imprimir", "Primário")
            self.w = 343 if self.mobile else 720
        elif shell == "kiosk":
            col = root
            self.w = min(w - 2 * self.pad, 880)
        else:
            col = root
            bar = self.add(
                col,
                "Cabeçalho público",
                {
                    "Nome": self.product if shell == "entry" and "/join/" not in d["t"] else self.org,
                    "Mostrar ações": shell == "portal",
                },
                **self.fill(),
            )
            if shell == "portal":
                self.button(bar, "Ações", d.get("user", "Minha conta"), "Neutro", small=True)
            wide = {"portal": 880, "entry": 720 if d["arch"] in ("etapas", "painel") else 440, "public": 640}[shell]
            self.w = min(w - 2 * self.pad, wide)
        centered = shell in ("entry", "public", "portal", "print", "kiosk")
        body = s.frame(
            col,
            "Conteúdo",
            layout="vertical",
            gap=16 if self.mobile else 24,
            padding=[24 if self.mobile else 32, self.pad, 48, self.pad],
            crossAlign="center" if centered else "min",
            sizingH="fill",
            sizingV="hug",
        )
        if shell in ("entry", "public"):
            self.entry(d, body)
        elif shell == "print":
            for b in d["blocks"]:
                self.block(b, body, self.w)
        else:
            self.page(d, body)
        return root

    def entry(self, d, body):
        w = self.w
        if d.get("trail"):
            self.trail(d, body)
        for b in d["blocks"]:
            if b["k"] in ("empty",) and d["arch"] == "mensagem":
                st = self.add(
                    body,
                    "Estado",
                    {
                        "Mensagem": b.get("title") or d["title"],
                        "Próximo passo": b.get("body", ""),
                        "Ícone": self.icons["info", 20],
                    },
                    width=w,
                )
                for a in (d.get("secondary") or [])[:1]:
                    self.button(st, "Ação", a, "Secundário")
                a = b.get("action") or d.get("primary")
                if a:
                    self.button(st, "Ação", a, "Primário")
                rest = [x for x in d["blocks"] if x is not b]
                for other in rest:
                    self.block(other, body, w)
                return
        card = self.add(
            body,
            "Cartão de entrada",
            {"Título": d["title"], "Descrição": d.get("desc", ""), "Mostrar descrição": bool(d.get("desc"))},
            width=w,
        )
        inner = w - 66
        if d.get("notice"):
            self.notice(d["notice"], card, "Conteúdo", inner)
        if d.get("steps"):
            self.put(card, "Conteúdo", "Parágrafo", {"Texto": self.step_text(d)}, "Progresso", width=inner)
        outside = []
        for i, b in enumerate(d["blocks"]):
            if d["arch"] == "painel" and i:
                outside.append(b)
            elif b["k"] == "empty":
                outside.append({"k": "text", "title": b.get("title"), "body": b.get("body", "")})
            elif b["k"] in ("form", "text", "consequences", "values", "list", "seal", "upload", "qr", "scale", "copy"):
                self.flat(b, card, inner)
            elif b["k"] == "links" and d["arch"] == "entrada":
                for _ic, title, _x in b["items"]:
                    self.put(card, "Conteúdo", "Botão", {"Tipo": "Secundário", "Rótulo": title}, title, width=inner)
            else:
                outside.append(b)
        many = bool(d.get("secondary")) and not self.mobile
        danger = any(b["k"] == "consequences" for b in d["blocks"])
        labels = [(x, "Secundário") for x in (d.get("secondary") or [])[:2]]
        if d.get("primary"):
            labels.append(
                (d["primary"], "Perigo" if danger and d["primary"].lower().startswith(DESTROY) else "Primário")
            )
        if d.get("danger"):
            labels.insert(0, (d["danger"], "Perigo contorno"))
        if many or d["arch"] in ("etapas", "confirmacao"):
            self.actions(labels, card, "Conteúdo", inner)
        else:
            for label, kind in reversed(labels):
                self.put(card, "Conteúdo", "Botão", {"Tipo": kind, "Rótulo": label}, label, width=inner)
        for b in outside:
            self.block(b, body, w)

    def page(self, d, body):
        w = self.w
        s = self.s
        arch = d["arch"]
        self.submits(d)
        same_as = {d.get("primary"), *(b.get("action") for b in d["blocks"] if b["k"] == "empty")}
        sec = [x for x in d.get("secondary") or [] if x not in same_as]
        if arch not in BOTTOM_ARCH and d["shell"] != "portal":
            sec = [x for x in sec if x != "Cancelar"]
        if (d.get("status") or [""])[0] in ("Ativa", "Ativo"):
            sec = ["Desativar" if x == "Ativar" else x for x in sec]
        d["secondary"] = sec
        if arch in BOTTOM_ARCH and not d.get("primary") and d.get("danger"):
            d["primary"], d["danger"] = d["danger"], None
        bottom = arch in BOTTOM_ARCH or (d["shell"] == "portal" and arch in ("formulario", "etapas"))
        lone = (
            next((b for b in d["blocks"] if b["k"] == "empty"), None)
            if arch in ("mensagem", "vazio") or len(d["blocks"]) == 1
            else None
        )
        single = lone is not None
        same = single and (lone.get("title") or "") == d["title"] and not d.get("tabs")
        aside = d.get("aside") or []
        if d.get("trail"):
            self.trail(d, body)
        head = (
            None
            if same
            else self.add(
                body,
                "Cabeçalho de tela móvel" if self.mobile else "Cabeçalho de tela",
                {
                    "Título": d["title"],
                    "Descrição": d.get("desc", ""),
                    "Mostrar descrição": bool(d.get("desc")),
                    "Mostrar situação": bool(d.get("status")),
                    **({} if self.mobile else {"Mostrar ações": True}),
                },
                width=w,
            )
        )
        if d.get("status") and head:
            self.put(head, "Situação", "Pílula de estado", {"Tom": TONE[d["status"][1]], "Rótulo": d["status"][0]})
        acts = []
        if d.get("more") or (d.get("danger") and not bottom):
            acts.append(None)
        if not bottom and not single:
            acts += [(x, "Secundário") for x in (d.get("secondary") or [])[:2]]
            if d.get("primary"):
                acts.append((d["primary"], "Perigo" if d["primary"].lower().startswith(FATAL) else "Primário"))
        elif arch == "editor":
            acts += [(x, "Secundário") for x in (d.get("secondary") or []) if self.verb_icon(x) == "printer"][:1]
        if not self.mobile and head:
            for a in acts:
                if a is None:
                    self.put(
                        head,
                        "Ações",
                        "Botão de ícone",
                        {"Tipo": "Secundário", "Tamanho": "36", "Ícone": self.icons["ellipsis", 20]},
                        "Mais ações",
                        width=40,
                        height=40,
                    )
                else:
                    self.button(head, "Ações", *a)
        elif self.mobile and acts:
            self.phone_actions(acts, body, w)
        if d.get("dates"):
            self.dates(d["dates"], body)
        if d.get("live"):
            self.add(body, "Indicador ao vivo", {"Estado": "Ao vivo", "Texto": "Ao vivo · atualizado às 14:05"})
        if d.get("notice"):
            self.notice(d["notice"], body, None, w)
        if d.get("person"):
            self.person(d["person"], body, w)
        if d.get("tabs"):
            self.tabs(d["tabs"], d.get("tab"), body, w)
        if d.get("seg"):
            self.segmented(d["seg"], d.get("segon"), body)
        if d.get("steps"):
            self.steps(d, body, w)
        if d.get("stats"):
            self.stats(d["stats"], body, w)
        if d.get("filters"):
            self.filters(d["filters"], body, w)
        wide = any(b["k"] in FULL_WIDTH_KINDS for b in d["blocks"])
        form_w = min(w, 880)
        main_w = w if wide or not bottom else form_w
        target = body
        if aside and not self.mobile:
            row = box(s, body, "Colunas", gap=24, align="min", sizing=("fixed", "hug"), width=w)
            main_w = w - 24 - 336
            target = box(
                s, row, "Principal", layout="vertical", gap=24, align="min", sizing=("fixed", "hug"), width=main_w
            )
            side = box(s, row, "Apoio", layout="vertical", gap=16, align="min", sizing=("fixed", "hug"), width=336)
            for b in aside:
                self.block(b, side, 336)
        if not wide and not aside and arch in ("detalhe", "documento", "hub", "mensagem", "conversa"):
            main_w = form_w if arch != "hub" else w
        danger = any(b["k"] == "consequences" for b in d["blocks"])
        # "after": what the page shows below the buttons of the form.
        for b in (b for b in d["blocks"] if not b.get("after")):
            if b is lone:
                b = {**b, "_secondary": (d.get("secondary") or [])[:1], "action": b.get("action") or d.get("primary")}
            self.block(b, target, main_w)
        if self.mobile:
            for b in aside:
                self.block(b, body, w)
        if d.get("foot") and d["foot"] != "Página 1 de 1":
            if re.search(r"\bde \d", d["foot"]) and len(d["foot"]) < 50:
                self.add(target, "Paginação", {"Resumo": d["foot"]}, width=main_w)
            else:
                self.add(target, "Parágrafo", {"Texto": d["foot"]}, "Nota", width=main_w)
        if bottom and not single:
            labels = [(x, "Secundário") for x in self.cancel_first(d)]
            if d.get("primary"):
                labels.append(
                    (
                        d["primary"],
                        "Perigo"
                        if danger and d["primary"].lower().startswith(DESTROY) or d["primary"].lower().startswith(FATAL)
                        else "Primário",
                    )
                )
            if d.get("danger"):
                labels.insert(0, (d["danger"], "Perigo contorno"))
            if labels:
                self.actions(labels, target, None, main_w)
        for b in (b for b in d["blocks"] if b.get("after")):
            self.block(b, target, main_w)

    @staticmethod
    def submits(d):
        """Every form on a page that is not a form page carries its own button; one of them may be the primary."""
        if d["arch"] in BOTTOM_ARCH or (d["shell"] == "portal" and d["arch"] == "formulario"):
            for b in d["blocks"] + (d.get("aside") or []):
                if b["k"] == "form" and b.get("action"):
                    b["_submit"] = (b["action"], "Suave")
                elif (
                    b["k"] == "form"
                    and re.match(r"incluir|acrescentar|nova (refei|fase)", b.get("title") or "", re.I)
                    and any(x["k"] == "table" for x in d["blocks"])
                ):
                    b["_submit"] = ("Incluir", "Suave")
            return
        forms = [b for b in d["blocks"] + (d.get("aside") or []) if b["k"] == "form" and "_submit" not in b]
        # The free bottom bar only closes the page: a form that adds one row still needs its own button.
        primary = d.get("primary") or ""
        words = {x[:5] for x in primary.lower().split() if len(x) > 3}
        best = max(
            forms, default=None, key=lambda b: len(words & {x[:5] for x in (b.get("title") or "").lower().split()})
        )
        # "Salvar X" saves the whole record: it closes the last form, and the others need no button.
        save = next((x for x in [primary, *(d.get("secondary") or [])] if x.lower().startswith("salvar")), None)
        own = [
            b
            for b in forms
            if not re.match(
                r"nov[ao]\b|incluir|acrescentar|cadastrar|designar|conceder|alterar", b.get("title") or "", re.I
            )
            and not b.get("action")
        ]
        if save and own:
            own[-1]["_submit"] = (save, "Primário" if save == primary else "Suave")
            for b in own[:-1]:
                b["_submit"] = None
            d["primary"] = None if save == primary else d.get("primary")
            d["secondary"] = [x for x in d.get("secondary") or [] if x != save]
            forms = [b for b in forms if "_submit" not in b]
            primary = d.get("primary") or ""
        best = max(
            forms, default=None, key=lambda b: len(words & {x[:5] for x in (b.get("title") or "").lower().split()})
        )
        for b in forms:
            kinds = {f[2] for row in b["rows"] for f in row}
            title = b.get("title") or ""
            if b.get("action"):
                b["_submit"] = (b["action"], "Suave")
            elif any(COPY.match(f[0]) for row in b["rows"] for f in row) or kinds <= {"secret", "code"}:
                continue
            elif (
                b is best
                and primary
                and not (
                    re.match(r"nov|criar|cadastr|instalar", primary, re.I)
                    and not re.match(r"nov|criar|cadastr|incluir", title, re.I)
                )
                and (
                    re.match(r"nov|incluir", title, re.I)
                    and re.match(r"incluir|cadastr|criar|nov", primary, re.I)
                    and len(forms) == 1
                    or words & {x[:5] for x in title.lower().split()}
                    or re.match(r"salvar|respond|concluir|revisar|gerar|conferir a", primary, re.I)
                )
            ):
                label = "Adicionar" if re.match(r"nov[ao]\b", primary, re.I) else primary
                b["_submit"], d["primary"] = (label, "Primário"), None
            elif match := next(
                (
                    x
                    for x in d.get("secondary") or []
                    if {y[:4] for y in x.lower().split() if len(y) > 3}
                    & {y[:4] for y in title.lower().split() if len(y) > 3}
                ),
                None,
            ):
                b["_submit"] = (match, "Suave")
                d["secondary"] = [x for x in d["secondary"] if x != match]
            elif re.match(r"nov[ao]\b|incluir|acrescentar|cadastrar", title, re.I):
                b["_submit"] = ("Adicionar", "Suave")
            elif re.match(r"\w+(ar|er|ir)\b", title) and len(title) <= 28:
                b["_submit"] = (title, "Suave")
            else:
                b["_submit"] = ("Salvar", "Suave")

    def phone_actions(self, acts, body, w):
        """The main action and, when there is more, the menu that keeps the rest."""
        named = [a for a in acts if a]
        rest = len(named) < len(acts) or len(named) > 1
        row = box(self.s, body, "Ações", gap=8, sizing=("fixed", "hug"), width=w)
        if named:
            label, kind = named[-1]
            self.add(row, "Botão", {"Tipo": kind, "Rótulo": label}, label, width=w - 52 if rest else w)
        if rest:
            self.add(
                row,
                "Botão de ícone",
                {"Tipo": "Secundário", "Tamanho": "36", "Ícone": self.icons["ellipsis", 20]},
                "Mais ações",
                width=44,
                height=44,
            )

    @staticmethod
    def cancel_first(d):
        sec = [x for x in (d.get("secondary") or [])]
        sec.sort(key=lambda x: 0 if x.lower().startswith(("cancelar", "voltar")) else 1)
        if d["arch"] in ("formulario", "confirmacao") and not any(
            x.lower().startswith(("cancelar", "voltar", "fazer depois")) for x in sec
        ):
            sec.insert(0, "Cancelar")
        if d["arch"] == "etapas" and d.get("step", 1) > 1 and not any(x.lower().startswith("voltar") for x in sec):
            sec.insert(0, "Voltar")
        return sec[:2]

    # -- structure --------------------------------------------------------------------
    def actions(self, labels, owner, slot, w):
        if self.mobile:
            for label, kind in reversed(labels):
                (
                    self.put(owner, slot, "Botão", {"Tipo": kind, "Rótulo": label}, label, width=w)
                    if slot
                    else self.add(owner, "Botão", {"Tipo": kind, "Rótulo": label}, label, width=w)
                )
            return
        bar = (
            self.put(owner, slot, "Barra de ações livre", width=w)
            if slot
            else self.add(owner, "Barra de ações livre", width=w)
        )
        for label, kind in labels:
            self.button(bar, "Destrutiva" if kind == "Perigo contorno" else "Ações", label, kind)

    def trail(self, d, body):
        t = d["trail"]
        if d["shell"] in ("portal", "entry", "public"):
            body = box(self.s, body, "Volta", align="min", sizing=("fixed", "hug"), width=self.w)
        if self.mobile or len(t) == 1:
            room = 34 - len(t[-1]) if self.mobile else 48
            now = d["title"] if len(d["title"]) <= room else d["title"][: max(8, room)].rstrip() + "…"
            self.add(body, "Trilha curta", {"Origem": t[-1], "Atual": now})
        else:
            self.add(body, "Trilha", {"Nível 1": t[-2], "Nível 2": t[-1], "Atual": d["title"][:48]})

    def notice(self, n, owner, slot, w):
        props = {"Tom": NOTE[n[0]], "Título": n[1]}
        self.put(owner, slot, "Mensagem", props, width=w) if slot else self.add(owner, "Mensagem", props, width=w)

    def person(self, p, body, w):
        r = self.add(
            body,
            "Faixa da pessoa",
            {
                "Nome": p["name"],
                "Idade": p.get("age", ""),
                "Contexto": p.get("ctx", ""),
                "Mostrar contexto": bool(p.get("ctx")) and not self.mobile,
            },
            width=w,
        )
        for a in p.get("alerts") or []:
            self.put(r, "Alertas", "Marcador", {"Tom": "Atenção", "Rótulo": a})
        for m in p.get("meds") or []:
            self.put(r, "Alertas", "Marcador", {"Tom": "Em andamento", "Rótulo": m})

    def tabs(self, tabs, on, body, w):
        if self.mobile and on in tabs:  # the bar opens scrolled so that the active tab is in view
            while tabs[0] != on and sum(8 * len(t) + 28 for t in tabs[: tabs.index(on) + 1]) > w:
                tabs = tabs[1:]
        bar = self.add(body, "Faixa de abas", width=w, clip=True)
        for t in tabs:
            self.put(
                bar,
                "Abas",
                "Aba",
                {"Estado": "Ativa" if t == on else "Inativa", "Rótulo": t, "Mostrar ícone": False},
                t,
            )

    def segmented(self, seg, on, body):
        if self.shell == "portal":
            body = box(self.s, body, "Recorte", align="min", sizing=("fixed", "hug"), width=self.w)
        frame = {}
        if self.mobile:
            i = seg.index(on) if on in seg else 0
            seg = seg[max(0, i - 2) :][:3]
            if sum(8 * len(t) + 24 for t in seg) > self.w:  # too long for the phone: the bar scrolls, like the tabs
                frame = {"width": self.w, "clip": True}
        bar = self.add(body, "Faixa segmentada", **frame)
        for t in seg:
            self.put(
                bar, "Opções", "Opção do segmentado", {"Estado": "Ativa" if t == on else "Inativa", "Rótulo": t}, t
            )

    def dates(self, names, body):
        """["Hoje", "Amanhã"]: the first one is the day on screen, or the one marked with "*"."""
        if self.shell == "portal":
            body = box(self.s, body, "Data", align="min", sizing=("fixed", "hug"), width=self.w)
        nav = self.add(body, "Navegação de data")
        for i, t in enumerate(n for n in names if n):
            self.button(nav, "Atalhos", t.lstrip("*"), "Suave" if t[0] == "*" or i == 0 and names[0] else "Secundário")

    def step_text(self, d):
        n, i = len(d["steps"]), d.get("step", 1)
        return f"Etapa {i} de {n} · {d['steps'][i - 1]}"

    def steps(self, d, body, w):
        n, cur = len(d["steps"]), d.get("step", 1)
        if self.mobile:
            self.add(body, "Parágrafo", {"Texto": self.step_text(d)}, "Progresso", width=w)
            return
        bar = self.add(body, "Faixa de etapas", {"Progresso": f"Etapa {cur} de {n}"}, width=w)
        for i, t in enumerate(d["steps"], 1):
            props = {"Estado": "Concluída" if i < cur else "Atual" if i == cur else "Futura", "Rótulo": t}
            if i >= cur:
                props["Número"] = str(i)
            self.put(bar, "Etapas", "Etapa", props, t)

    def stats(self, stats, body, w):
        n = 1 if self.mobile else max(len(stats), 3)
        each = (w - 16 * (n - 1)) // n
        row = box(
            self.s, body, "Indicadores", gap=16, crossGap=16, wrap=True, align="min", sizing=("fixed", "hug"), width=w
        )
        for st in stats:
            self.add(
                row,
                "Indicador",
                {"Rótulo": st[0], "Valor": str(st[1]), "Dica": st[2] if len(st) > 2 else "", "Mostrar ícone": False},
                st[0],
                width=each,
            )

    def filters(self, f, body, w):
        search = f.get("search")
        selects = f.get("selects") or []
        chips = f.get("chips") or []
        if self.mobile:
            if search:
                self.add(body, "Campo especial", {"Tipo": "Busca", "Rótulo": "Busca", "Valor": search}, width=w)
            selects = []
        elif search or selects:
            bar = self.add(body, "Barra de filtros", {"Termo": search or "", "Mostrar busca": bool(search)}, width=w)
            for t in selects:
                self.put(bar, "Filtros", "Filtro de escolha", {"Rótulo": t}, t)
        if chips:
            row = box(self.s, body, "Chips", gap=8, crossGap=8, wrap=True, sizing=("fixed", "hug"), width=w)
            for i, t in enumerate(chips):
                self.add(row, "Chip de filtro", {"Estado": "Desligado" if i else "Ligado", "Rótulo": t}, t)

    # -- blocks -----------------------------------------------------------------------
    def panel(self, parent, title, w, rows=False, help_text="", head=()):
        p = self.add(
            parent,
            "Painel de linhas" if rows else "Painel",
            {
                "Título": title or "",
                "Mostrar título": bool(title),
                "Ajuda": help_text or "",
                "Mostrar ajuda": bool(help_text),
                "Mostrar ação": bool(head),
            },
            title or "Painel",
            width=w,
        )
        self.small_actions(p, "Ação", head)
        return p

    def small_actions(self, owner, slot, labels, small=True):
        """Buttons of a row or of a block title. "…" is the menu; "!Atender" is the main action of the screen."""
        for t in [labels] if isinstance(labels, str) else labels or ():
            if t == "…":
                self.put(
                    owner,
                    slot,
                    "Botão de ícone",
                    {"Tipo": "Neutro", "Tamanho": "36", "Ícone": self.icons["ellipsis", 20]},
                    "Mais ações",
                )
            elif t:
                self.button(owner, slot, t.lstrip("!"), "Primário" if t[0] == "!" else "Suave", small=small)

    def row(self, p, title, detail, state, actions, w, *, arrow=False):
        """One line of a list card; on the phone its actions go below, tall enough to touch."""
        actions = [actions] if isinstance(actions, str) else list(actions or ())
        actions = [a for a in actions if a]
        below = self.mobile and actions and actions != ["…"]
        props = {"Título": title, "Detalhe": detail, "Mostrar detalhe": bool(detail)}
        if below:
            r = self.put(p, "Conteúdo", "Linha com ações", {**props, "Mostrar fim": bool(state)}, title, width=w)
        else:
            props |= {"Mostrar fim": bool(state or actions), "Mostrar seta": arrow}
            r = self.put(p, "Conteúdo", "Linha de painel", props, title, width=w)
        if state:
            label, tone = tail(state)
            self.put(r, "Fim", "Pílula de estado", {"Tom": tone, "Rótulo": label})
        self.small_actions(r, "Ações" if below else "Fim", actions, small=not below)

    def flat(self, b, card, w):
        """A block inside the entry card: no nested card."""
        if b["k"] == "form":
            for row in b["rows"]:
                for f in row:
                    self.field(f, card, w, full=True)
        elif b["k"] in ("values", "list"):
            for it in b["items"]:
                self.put(
                    card,
                    "Conteúdo",
                    "Valor",
                    {"Rótulo": it[0], "Valor": str(it[1]) if len(it) > 1 else ""},
                    it[0],
                    width=w,
                )
        elif b["k"] == "consequences":
            self.consequences(b, card, w)
        else:
            self.leaf({**b, "_named": True}, card, w)

    def leaf(self, b, owner, w):
        """Single-component blocks, inside a slot 'Conteúdo'."""
        k = b["k"]
        if k == "text":
            if b.get("title") and b.get("_named"):
                self.put(owner, "Conteúdo", "Frase forte", {"Texto": b["title"]}, width=w)
            self.put(owner, "Conteúdo", "Parágrafo", {"Texto": b.get("body", "")}, width=w)
        elif k == "seal":
            self.put(
                owner,
                "Conteúdo",
                "Selo",
                {"Autoria": b.get("body", ""), "Impressão digital": b.get("code", "")},
                width=w,
            )
        elif k == "upload":
            self.put(
                owner,
                "Conteúdo",
                "Área de envio",
                {"Título": b.get("title") or "Envie o arquivo", "Texto": b.get("body", "")},
                width=w,
            )
        elif k == "qr":
            self.put(owner, "Conteúdo", "Código QR", {"Título": b.get("title", ""), "Texto": b.get("body", "")})
        elif k == "scale":
            self.put(owner, "Conteúdo", "Escala de 0 a 10", {"Rótulo": b["title"]}, width=w)
        elif k == "copy":
            self.put(
                owner,
                "Conteúdo",
                "Campo com copiar",
                {"Rótulo": b["title"], "Valor": self.one_line(b["body"], w - 130)},
                width=w,
            )
        elif k == "log":
            self.put(owner, "Conteúdo", "Registro técnico", {"Texto": "\n".join(b["lines"])}, width=w)

    def consequences(self, b, owner, w):
        self.put(
            owner,
            "Conteúdo",
            "Caixa irreversível",
            {
                "Texto": "\n".join(f"• {t}" for t in b["items"]),
                "Título": b.get("box")
                or ("O que muda, e não se desfaz" if FINAL.search(" | ".join(b["items"])) else "O que muda"),
            },
            width=w,
        )
        for c in b.get("checks") or []:
            self.put(owner, "Conteúdo", "Caixa de seleção", {"Valor": "Desmarcada", "Rótulo": self.wrap(c, w - 28)}, c)
        if b.get("reason"):
            self.put(
                owner,
                "Conteúdo",
                "Área de texto",
                {"Rótulo": b["reason"], "Valor": "Descreva em uma frase", "Mostrar ajuda": False},
                width=w,
            )
        if b.get("word"):
            self.put(
                owner,
                "Conteúdo",
                "Campo de texto",
                {
                    "Rótulo": f"Para confirmar, digite {b['word']}",
                    "Estado": "Padrão",
                    "Valor": b["word"],
                    "Mostrar ajuda": False,
                },
                width=min(w, 320),
            )

    @staticmethod
    def one_line(value, room):
        """A copied value stays on one line; the button copies it whole."""
        n = int(room / 8.2)
        value = " ".join(value.split())
        return value if len(value) <= n else value[: max(6, n - 1)] + "…"

    @staticmethod
    def wrap(label, room):
        lines = [""]
        for word in label.split(" "):
            if len(lines[-1]) + len(word) + 1 > room / 7 and lines[-1]:
                lines.append("")
            lines[-1] = (lines[-1] + " " + word).strip()
        return "\n".join(lines)

    def level(self, row, grid):
        """When one label of a row needs two lines, all take two, so the controls stay aligned."""

        def part(f):
            n = 12 if self.mobile and f[1] > 3 else 6 if self.mobile else f[1]
            return n, (grid - 176) / 12 * n + 16 * (n - 1)

        side = [f for f in row if part(f)[0] < 12 and f[2] not in ("check", "toggle", "choice")]
        if len(side) < 2 or not any(len(f[0]) * 7 > part(f)[1] for f in side):
            return row
        out = []
        for f in row:
            if any(f is x for x in side):
                name = f[0][:-11] + "\n(opcional)" if f[0].endswith(" (opcional)") else self.wrap(f[0], part(f)[1])
                f = [name if "\n" in name else name + "\n ", *f[1:]]
            out.append(f)
        return out

    def field(self, f, panel, grid, full=False):
        label, span, kind, value = f[0], f[1], f[2], f[3] if len(f) > 3 else ""
        help_text = f[4] if len(f) > 4 else ""
        n = 12 if full or (self.mobile and span > 3) else 6 if self.mobile else span
        width = int((grid - 11 * 16) / 12 * n + 16 * (n - 1) - (0.5 if n < 12 else 0))
        put = lambda key, props: self.put(panel, "Conteúdo", key, props, label, width=width)  # noqa: E731
        hp = {"Mostrar ajuda": bool(help_text), "Ajuda": help_text or " "}
        if kind == "check" and PICKS.match(label):
            sample = "Recepção" if label.lower().startswith(("grupos", "quem", "prof", "méd", "nutr")) else "Selecione"
            kind, value = "select", value if value and value not in ("sim", "não") else sample
        if kind == "choice":
            opts = value if isinstance(value, list) else [value]
            g = put("Grupo de escolha", {"Rótulo": label})
            per = 1 if width < 400 else 2 if len(opts) in (2, 4) else 3
            longest = max(len(str(o).partition("|")[0]) for o in opts)
            while per > 1 and (width - 12 * (per - 1)) // per < longest * 7.6 + 66:
                per -= 1
            ow = (width - 12 * (per - 1)) // per
            for i, o in enumerate(opts):
                t, _, dsc = str(o).partition("|")
                self.put(
                    g,
                    "Opções",
                    "Cartão de escolha",
                    {
                        "Estado": "Padrão" if i else "Escolhido",
                        "Título": t,
                        "Descrição": dsc or " ",
                        "Mostrar ícone": False,
                        "Mostrar descrição": bool(dsc),
                    },
                    t,
                    width=ow,
                )
            return
        value = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
        special = {
            "date": "Data",
            "time": "Hora",
            "money": "Dinheiro",
            "unit": "Unidade",
            "file": "Arquivo",
            "secret": "Segredo",
            "code": "Código",
            "search": "Busca",
        }
        if kind == "people":  # several records, chosen as chips inside the field
            put("Busca ao vivo", {"Tipo": "Várias", "Estado": "Escolhidos", "Rótulo": label, "Ajuda": help_text or " "})
        elif n >= 6 and COPY.match(label) and ("https://" in value or value.startswith("skt_")):
            put("Campo com copiar", {"Rótulo": label, "Valor": self.one_line(value, width - 130)})
        elif kind in special:
            props = {"Tipo": special[kind], "Rótulo": label, **hp}
            if kind == "money":
                value = value.replace("R$", "").strip()
            if kind == "unit":
                num, _, unit = value.partition(" ")
                value = num or "—"
                props["Unidade"] = unit or " "
            props["Valor"] = value or " "
            put("Campo especial", props)
        elif kind == "select":
            if len(value) * 7.4 > width - 46:
                value = value[: max(6, int((width - 46) / 7.4) - 1)].rstrip(" ,") + "…"
            put(
                "Lista de escolha",
                {"Rótulo": label, "Valor": value or "Selecione", "Estado": "Preenchida" if value else "Padrão"},
            )
        elif kind == "area":
            put("Área de texto", {"Rótulo": label, "Valor": value or " ", **hp})
        elif kind == "md":
            put(
                "Editor de texto",
                {
                    "Recursos": "Básicos",
                    "Rótulo": label,
                    "Texto": value or " ",
                    "Ajuda": help_text or " ",
                    "Mostrar lista": False,
                },
            )
        elif kind == "check":
            put(
                "Caixa de seleção",
                {
                    "Valor": "Marcada" if value in ("sim", "marcado", "x", "true", "True") else "Desmarcada",
                    "Rótulo": self.wrap(label, width - 28),
                },
            )
        elif kind == "toggle":
            if not value and re.search(r"ativ[oa]$|^mostrar|habilitad|^oferecido", label, re.I):
                value = "Ligado"
            off = value.lower() in ("não", "desligado", "off", "false", "")
            put("Interruptor", {"Estado": "Desligado" if off else "Ligado", "Rótulo": label, **hp})
        elif kind == "error":  # a refused value: the message takes the place of the help
            put("Campo de texto", {"Estado": "Erro", "Rótulo": label, "Valor": value or " ", **hp})
        else:
            put(
                "Campo de texto",
                {"Estado": "Preenchido" if value else "Padrão", "Rótulo": label, "Valor": value or " ", **hp},
            )

    def block(self, b, parent, w):
        k = b["k"]
        title = b.get("title")
        inner = w - 50
        if k == "table":
            self.table(b, parent, w)
        elif k == "form":
            p = self.panel(parent, title, w, help_text=b.get("help"), head=b.get("head"))
            for row in b["rows"]:
                for f in self.level(row, inner):
                    self.field(f, p, inner)
            if b.get("_submit"):
                bar = self.put(p, "Conteúdo", "Barra de ações livre", width=inner)
                if b.get("danger"):
                    self.button(bar, "Ações", b["danger"], "Perigo contorno")
                self.button(bar, "Ações", *b["_submit"])
        elif k == "values":
            p = self.panel(parent, title, w, help_text=b.get("help"), head=b.get("head"))
            cols = 1 if w < 400 else 2 if w < 800 else 3
            for it in b["items"]:
                self.put(
                    p,
                    "Conteúdo",
                    "Valor",
                    {"Rótulo": it[0], "Valor": str(it[1]) or "—"},
                    it[0],
                    width=(inner - 16 * (cols - 1)) // cols,
                )
        elif k == "list":
            p = self.panel(parent, title, w, rows=True, help_text=b.get("help", ""), head=b.get("head"))
            for it in b["items"]:
                if len(it) > 3 or b.get("open"):
                    it = [*it, "", "", ""][:4]
                    self.row(p, str(it[0]), str(it[1]), it[2], it[3], w, arrow=bool(b.get("open")))
                    continue
                it = [*map(str, it), "", ""][:3]
                r = self.put(
                    p,
                    "Conteúdo",
                    "Linha de painel",
                    {"Título": it[0], "Detalhe": it[1], "Mostrar detalhe": bool(it[1]), "Mostrar fim": bool(it[2])},
                    it[0],
                    width=w,
                )
                if it[2]:
                    label, tone = tail(it[2])
                    if re.match(r"(ver|abrir|baixar|responder|editar|escolher|remover|copiar)\b", label, re.I):
                        self.button(r, "Fim", label, "Suave", small=True)
                    else:
                        self.put(r, "Fim", "Pílula de estado", {"Tom": tone, "Rótulo": label})
            if b.get("foot"):
                self.put(p, "Conteúdo", "Pé do painel", {"Rótulo": b["foot"]}, width=w)
        elif k == "now":
            self.highlight(b, parent, w)
        elif k == "error":  # components/error-summary.html, with the way back
            props = {"Tom": "Erro", "Título": title, "Texto": b["body"], "Mostrar texto": True}
            self.add(parent, "Mensagem", props, title, width=w)
            self.button(parent, None, b["action"], "Neutro", parent=True)
        elif k == "menu":
            m = self.add(parent, "Menu aberto", {"Título": title or "Menu aberto"}, title)
            for t in b["items"]:
                danger = t.startswith("-")
                t = t.lstrip("-")
                self.put(
                    m,
                    "Itens",
                    "Item de menu",
                    {
                        "Tipo": "Perigo" if danger else "Padrão",
                        "Rótulo": t,
                        "Ícone": self.icons[self.verb_icon(t) or "arrow-right"],
                    },
                    t,
                )
        elif k == "cols":
            row = box(
                self.s,
                parent,
                title or "Lado a lado",
                gap=16 if self.mobile else 24,
                align="min",
                sizing=("fixed", "hug"),
                width=w,
                layout="vertical" if w < 700 else "horizontal",
            )
            n = len(b["items"])
            for one in b["items"]:
                self.block(one, row, w if w < 700 else (w - 24 * (n - 1)) // n)
        elif k == "links":
            if title:
                self.heading(parent, title, w)
            per = 1 if w < 500 else 2 if w < 900 else 3
            row = box(
                self.s,
                parent,
                title or "Atalhos",
                gap=16,
                crossGap=16,
                wrap=True,
                align="min",
                sizing=("fixed", "hug"),
                width=w,
            )
            for ic, t, dsc in (([*map(str, i), "", ""][:3]) for i in b["items"]):
                self.add(
                    row,
                    "Cartão de atalho",
                    {"Título": t, "Descrição": dsc, "Ícone": self.icons[LINK_ICONS.get(ic, "document"), 20]},
                    t,
                    width=(w - 16 * (per - 1)) // per,
                )
        elif k == "timeline":
            p = self.panel(parent, title, w)
            for i, it in enumerate(b["items"]):
                it = [*map(str, it), "", ""][:3]
                self.put(
                    p,
                    "Conteúdo",
                    "Item da linha do tempo",
                    {
                        "Tipo": "Auditoria",
                        "Data": it[0].replace(" ", "\n", 1),
                        "Título": it[1],
                        "Autoria": it[2],
                        "Mostrar conector": i < len(b["items"]) - 1,
                    },
                    it[1],
                    width=inner,
                )
        elif k in ("text", "seal", "qr", "scale", "copy", "upload", "log"):
            p = self.panel(parent, title if k in ("text", "log", "seal") else None, w)
            self.leaf(b, p, inner)
        elif k == "chart" and (title or "").startswith("Diagrama"):
            p = self.panel(parent, title, w)
            on = next((i for i, v in enumerate(b["labels"]) if "aprov" in str(v).lower()), 0)
            for i, v in enumerate(b["labels"]):
                props = {"Estado": "Concluída" if i < on else "Atual" if i == on else "Futura", "Rótulo": str(v)}
                self.put(p, "Conteúdo", "Etapa", props if i < on else {**props, "Número": str(i + 1)}, str(v))
        elif k == "chart":
            self.chart(b, parent, w)
        elif k == "meters":
            p = self.panel(parent, title, w)
            for it in b["items"]:
                pct = float(it[1])
                self.put(
                    p,
                    "Conteúdo",
                    "Medidor",
                    {
                        "Nível": str(min(10, round(pct / 10))),
                        "Rótulo": it[0],
                        "Texto": str(it[2]) if len(it) > 2 else f"{pct:g}%",
                    },
                    it[0],
                )
        elif k == "slots":
            p = self.panel(parent, title, w)
            for h in b["items"]:
                self.put(
                    p, "Conteúdo", "Horário", {"Hora": h, "Estado": "Escolhido" if h == b.get("on") else "Livre"}, h
                )
        elif k == "day":
            if self.mobile and b.get("closed"):
                return
            if self.mobile:
                self.add(parent, "Parágrafo", {"Texto": "Linha do dia: no celular, vira lista por horário."}, width=w)
            else:
                self.add(
                    parent,
                    "Linha do dia",
                    {"Estado": "Recolhida" if b.get("closed") else "Aberta"},
                    **({"width": w} if w > 1100 else {}),
                )
        elif k == "week":
            self.add(parent, "Semana", width=w)
        elif k == "chat":
            p = self.panel(parent, title, w)
            for it in b["items"]:
                kind = {"in": "Recebida", "out": "Enviada"}.get(it[0], "Sistema")
                self.put(
                    p,
                    "Conteúdo",
                    "Balão",
                    {"Tipo": kind, "Texto": it[1], "Quando": it[2] if len(it) > 2 else ""},
                    kind,
                    width=inner,
                )
        elif k == "consequences":
            p = self.panel(parent, title, w)
            self.consequences(b, p, inner)
        elif k == "paper":
            low = {} if self.shell == "print" else {"minHeight": 160}
            p = self.add(parent, "Folha", {"Título": b.get("title", "")}, width=min(w, 720), **low)
            for t in b["lines"]:
                self.put(p, "Linhas", "Parágrafo", {"Texto": str(t) or " "}, width=min(w, 720) - 98)
        elif k == "compare":
            row = box(
                self.s,
                parent,
                title or "Comparação",
                gap=16,
                align="min",
                sizing=("fixed", "hug"),
                width=w,
                layout="vertical" if w < 700 else "horizontal",
            )
            for side in ("left", "right"):
                name, items = b[side]
                self.block({"k": "values", "title": name, "items": items}, row, w if w < 700 else (w - 16) // 2)
        elif k == "images":
            p = self.panel(parent, title, w)
            self.put(p, "Conteúdo", "Comparação de imagens", width=inner)
        elif k == "empty":
            e = self.add(
                parent,
                "Estado",
                {
                    "Mensagem": title or "Nada aqui ainda",
                    "Próximo passo": b.get("body", ""),
                    "Mostrar ação": bool(b.get("action")),
                },
                title,
                width=min(w, 720),
            )
            for a in b.get("_secondary") or []:
                self.button(e, "Ação", a, "Secundário")
            if b.get("action"):
                self.button(e, "Ação", b["action"], "Primário" if "_secondary" in b else "Secundário")
        elif k == "keypad":
            self.add(parent, "Teclado numérico", {"Valor": b["value"]} if b.get("value") else None)
        elif k == "call":
            self.add(parent, "Videochamada", width=w)
        elif k == "panelcall":
            row = box(
                self.s,
                parent,
                title or "Chamadas",
                gap=24,
                crossGap=24,
                wrap=True,
                main="center",
                sizing=("fixed", "hug"),
                width=w,
            )
            for i, (a, c) in enumerate(b["items"]):
                key = "Chamada" if i or "Chamada atual" not in self.lib else "Chamada atual"
                size = {"width": w} if key == "Chamada atual" else {}
                self.add(row, key, {"Senha": a.replace("Senha ", ""), "Destino": c}, a, **size)
        else:
            raise ValueError(k)

    def heading(self, parent, title, w, head=()):
        h = self.add(parent, "Cabeçalho de seção", {"Título": title, "Mostrar ação": bool(head)}, title, width=w)
        self.small_actions(h, "Ação", head)

    def highlight(self, b, parent, w):
        """The next step of the person: {"k": "now", "label", "title", "body", "chips": [[text, tone]], "actions"}."""
        phone = self.mobile or w < 640
        h = self.add(
            parent,
            "Destaque móvel" if phone else "Destaque",
            {
                "Rótulo": b.get("label", "Agora"),
                "Título": b["title"],
                "Detalhe": b.get("body", ""),
                "Mostrar detalhe": bool(b.get("body")),
                "Mostrar marcadores": bool(b.get("chips")),
                "Mostrar ações": bool(b.get("actions")),
            },
            b["title"],
            width=w,
        )
        for c in b.get("chips") or ():
            label, tone = tail(c)
            self.put(h, "Marcadores", "Pílula de estado", {"Tom": tone, "Rótulo": label})
        acts = [b["actions"]] if isinstance(b.get("actions"), str) else list(b.get("actions") or ())
        for t in reversed(acts) if phone else acts:
            kind = "Primário" if t[0] == "!" else "Secundário"
            self.button(h, "Ações", t.lstrip("!"), kind, **({"width": w - 34} if phone else {}))

    def chart(self, b, parent, w):
        p = self.panel(parent, b.get("title"), w, help_text=f"Em {b['unit']}" if b.get("unit") else "")
        vals = [float(v) for v in b["values"]]
        top = max(vals) or 1
        if b.get("kind") == "line":
            labels = [str(x) for x in b["labels"]][:6]
            at = {round(i * 5 / max(1, len(labels) - 1)) + 1: x for i, x in enumerate(labels)}
            self.put(
                p,
                "Conteúdo",
                "Gráfico de linha",
                {
                    "Largura": "Celular" if self.mobile else "Página",
                    "Tendência": "Sobe" if vals[-1] >= vals[0] else "Desce",
                    **{f"Rótulo {i}": at.get(i, " ") for i in range(1, 7)},
                },
            )
            return
        for lab, v in zip(b["labels"], vals, strict=False):
            self.put(
                p,
                "Conteúdo",
                "Barra do gráfico",
                {"Nível": str(max(1, round(v / top * 10))), "Rótulo": str(lab), "Valor": f"{v:g}".replace(".", ",")},
                lab,
            )

    # -- table ------------------------------------------------------------------------
    @staticmethod
    def kind(col):
        for mark, kind in (("*", "main"), ("#", "num"), ("!", "state"), ("~", "input"), ("?", "check")):
            if col.endswith(mark):
                return col[:-1], kind
        return ("", "open") if col == ">" else (col, "text")

    @staticmethod
    def row_action(b):
        """An unnamed last column that holds a verb is the action of the row."""
        if b["cols"] and b["cols"][-1] == "" and not b.get("action"):
            i = len(b["cols"]) - 1
            verb = next((r[i] for r in b["rows"] if len(r) > i and r[i]), None)
            b = {**b, "cols": b["cols"][:-1], "rows": [r[:i] for r in b["rows"]], "action": verb}
        return b

    def table(self, b, parent, w):
        b = self.row_action(b)
        cols = [self.kind(c) for c in b["cols"]]
        if cols[0][1] == "num":
            cols[0] = (cols[0][0], "text")
        if b.get("title"):
            self.heading(parent, b["title"], w, b.get("head"))
        per_row = [[a] if isinstance(a, str) else a for a in b.get("row_actions") or ()]
        if self.mobile:
            p = self.panel(parent, "", w, rows=True)
            for at, row in enumerate(b["rows"]):
                main = next((i for i, c in enumerate(cols) if c[1] == "main"), 0)
                first, _, second = str(row[main]).partition("|")
                rest = [
                    str(v).split("|")[0]
                    for i, (v, c) in enumerate(zip(row, cols, strict=False))
                    if i != main and c[1] in ("text", "num", "input") and v and (i in b.get("phone", [i]))
                ][: 3 if b.get("phone") else 2]
                if second and not b.get("phone"):
                    rest = [second, *rest]
                st = next((v for v, c in zip(row, cols, strict=False) if c[1] == "state" and v), "")
                acts = per_row[at] if at < len(per_row) else []
                if not per_row and b.get("action") and self.allowed(b["action"], [tail(st)[0].lower()]):
                    acts = [b["action"]]
                self.row(
                    p,
                    first,
                    " · ".join(rest) or second,
                    st,
                    acts,
                    w,
                    arrow=any(c[1] == "open" for c in cols) and not acts,
                )
            if b.get("foot"):
                self.put(p, "Conteúdo", "Pé do painel", {"Rótulo": b["foot"]}, width=w)
            return
        weights = {"main": 2.6, "text": 1.5, "num": 1.1, "state": 1.5, "input": 1.3, "check": 1.0, "open": 0}
        action = b.get("action")
        fixed = (56 if any(k == "open" for _, k in cols) else 0) + (max(120, 8 * len(action) + 60) if action else 0)
        if per_row:
            fixed += max([sum(44 if a == "…" else 7.4 * len(a) + 42 for a in r if a) + 24 for r in per_row] + [80])
            fixed = int(fixed)

        def need(i, name, k):
            vals = [str(r[i]) for r in b["rows"] if i < len(r)]
            text = max([max(map(len, v.split("|"))) for v in vals] or [1])
            size = {"state": 7.2 * max([len(tail(v)[0]) for v in vals] or [1]) + 62, "input": 130, "check": 90}.get(
                k, 7.1 * text + 36
            )
            return max(size, 7.4 * len(name) + 34, 80)

        needs = [0 if k == "open" else need(i, n, k) for i, (n, k) in enumerate(cols)]
        room = w - fixed
        total = sum(needs) or 1
        over = total - room
        soft = [i for i, (_, k) in enumerate(cols) if k == "text"]
        give = sum(max(0, needs[i] - 100) for i in soft)
        if over > 0 and give:
            cut = min(1, over / give)
            needs = [n - max(0, n - 100) * cut if i in soft else n for i, n in enumerate(needs)]
            total = sum(needs)
        extra = max(0, room - total)
        share = sum(weights[k] for _, k in cols) or 1
        widths = [
            56 if k == "open" else int(needs[i] * min(1, room / total) + extra * weights[k] / share)
            for i, (_, k) in enumerate(cols)
        ]
        slack = w - fixed - sum(x for x, (_, k) in zip(widths, cols, strict=True) if k != "open")
        widths[0] += slack
        t = self.add(parent, "Tabela livre", None, b.get("title") or "Tabela", width=w)
        head = self.put(t, "Linhas", "Linha livre de cabeçalho", None, "Cabeçalho", width=w)
        order = [i for i, c in enumerate(cols) if c[1] != "open"]
        end = [i for i, c in enumerate(cols) if c[1] == "open"]
        for i in order:
            c = self.put(
                head,
                "Células",
                "Célula de cabeçalho",
                {
                    "Alinhamento": "Direita" if cols[i][1] in ("num", "input") else "Esquerda",
                    "Rótulo": cols[i][0] or " ",
                },
                cols[i][0] or "Coluna",
                width=widths[i],
            )
            if cols[i][1] in ("num", "input"):
                self.s.set(c, mainAlign="max")
        if action or end or per_row:
            self.put(head, "Células", "Célula de cabeçalho", {"Rótulo": " "}, "Ações", width=fixed)
        for at, row in enumerate(b["rows"]):
            r = self.put(t, "Linhas", "Linha livre", None, str(row[0]).split("|")[0] if row else "Linha", width=w)
            row = [*row, *[""] * len(cols)]
            for i in order:
                v, kind = str(row[i]), cols[i][1]
                if kind == "main":
                    a, _, bb = v.partition("|")
                    if bb:
                        self.put(
                            r, "Células", "Célula principal", {"Texto": a, "Detalhe": bb}, cols[i][0], width=widths[i]
                        )
                    else:
                        self.put(r, "Células", "Célula forte", {"Texto": a or "—"}, cols[i][0], width=widths[i])
                elif kind == "state":
                    c = self.put(r, "Células", "Célula com situação", None, cols[i][0], width=widths[i])
                    if v:
                        lab, tone = tail(v)
                        self.put(c, "Situação", "Pílula de estado", {"Tom": tone, "Rótulo": lab})
                elif kind == "input":
                    num, _, unit = v.partition(" ")
                    self.put(
                        r,
                        "Células",
                        "Célula com campo",
                        {"Valor": num or "—", "Unidade": unit or " "},
                        cols[i][0],
                        width=widths[i],
                    )
                elif kind == "check":
                    self.put(
                        r,
                        "Células",
                        "Célula com caixa " + ("Marcada" if v in ("sim", "x", "Sim") else "Desmarcada"),
                        None,
                        cols[i][0],
                        width=widths[i],
                    )
                else:
                    c = self.put(
                        r,
                        "Células",
                        "Célula",
                        {"Tipo": "Número" if kind == "num" else "Texto", "Texto": v.replace("|", " · ") or "—"},
                        cols[i][0] or "Texto",
                        width=widths[i],
                    )
                    if kind == "num":
                        self.s.set(c, mainAlign="max")
            if action or end or per_row:
                c = self.put(
                    r,
                    "Células",
                    "Célula de ações",
                    {"Mostrar seta": bool(end) and not str(row[0]).startswith("Total")},
                    "Ações",
                    width=fixed,
                )
                states = [tail(row[i])[0].lower() for i in order if cols[i][1] == "state"]
                if per_row:
                    self.small_actions(c, "Ação", per_row[at] if at < len(per_row) else ())
                elif action and self.allowed(action, states):
                    self.button(c, "Ação", action, "Suave", small=True)
        if b.get("foot"):
            self.put(t, "Linhas", "Pé do painel", {"Rótulo": b["foot"]}, width=w)

    @staticmethod
    def allowed(action, states):
        return not any(
            st == x or x.endswith("*") and st.startswith(x[:-1])
            for st in states
            for x in BLOCKED.get(action.lower(), ())
        )
