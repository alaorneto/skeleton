// Os marcadores de envio no modo visual (#1374): uma decoração no ponto do cursor, não um nó do
// documento, para o Markdown nunca guardar o marcador. A posição acompanha toda edição feita
// durante o envio (o mapeamento do ProseMirror), e a imagem entra onde o marcador estiver.
import { NodeSelection, Plugin, PluginKey } from "prosemirror-state";
import { Decoration, DecorationSet } from "prosemirror-view";

export const uploadKey = new PluginKey("skeleton-image-uploads");

function marker(label) {
  const element = document.createElement("span");
  element.className = "markdown-upload";
  element.contentEditable = "false";
  element.textContent = label;
  return element;
}

export function uploadPlaceholders() {
  return new Plugin({
    key: uploadKey,
    state: {
      init: () => DecorationSet.empty,
      apply(tr, set) {
        let next = set.map(tr.mapping, tr.doc);
        const action = tr.getMeta(uploadKey);
        if (!action) return next;
        const own = next.find(undefined, undefined, spec => spec.id === action.id);
        // `remove` apaga as entradas da lista que recebe: a posição e o lado são lidos antes.
        const current = own.length ? { from: own[0].from, side: own[0].spec.side } : null;
        if (action.remove || action.label) next = next.remove(own);
        if (action.add || action.label) {
          const pos = action.add ? action.pos : current ? current.from : null;
          if (pos === null) return next;
          const label = action.label || action.add;
          // `side` crescente: as imagens de um mesmo colar ficam na ordem, uma depois da outra.
          const side = action.add ? action.side || 1 : current.side;
          next = next.add(tr.doc, [Decoration.widget(pos, () => marker(label), { id: action.id, side, label })]);
        }
        return next;
      },
    },
    props: {
      decorations(state) {
        return uploadKey.getState(state);
      },
    },
  });
}

export function addPlaceholder(state, id, pos, label, side) {
  return state.tr.setMeta(uploadKey, { id, add: label, pos, side });
}

export function relabelPlaceholder(state, id, label) {
  return state.tr.setMeta(uploadKey, { id, label });
}

export function placeholderPos(state, id) {
  const found = uploadKey.getState(state).find(undefined, undefined, spec => spec.id === id);
  return found.length ? found[0].from : null;
}

/** Troca o marcador pela imagem (ou só o tira, sem `src`). */
export function resolvePlaceholder(state, id, attrs) {
  const pos = placeholderPos(state, id);
  const tr = state.tr.setMeta(uploadKey, { id, remove: true });
  if (pos === null || !attrs) return tr;
  const node = state.schema.nodes.image.create(attrs);
  const $pos = tr.doc.resolve(pos);
  if ($pos.parent.inlineContent) tr.insert(pos, node);
  else tr.replaceRangeWith(pos, pos, state.schema.nodes.paragraph.create(null, node));
  return tr;
}

/** A imagem selecionada no modo visual, com a posição dela, ou `null`. */
export function imageAtVisual(state) {
  const { selection } = state;
  if (selection instanceof NodeSelection && selection.node.type === state.schema.nodes.image) {
    return { pos: selection.from, node: selection.node, alt: selection.node.attrs.alt || "" };
  }
  return null;
}
