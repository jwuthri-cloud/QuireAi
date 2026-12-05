/**
 * The kernel's docs in a code editor, from `inspect` requests:
 * - hover a name: its signature and docstring;
 * - Shift+Tab: the same for the name at the cursor (Jupyter's habit). With nothing but spaces before
 *   the cursor, or text selected, Shift+Tab still takes the indent back;
 * - type `(` or `,` in a call: the signature of that call, above the line, while the cursor is in it.
 * Escape closes the tooltip; typing goes on under it. With the kernel off, none of them appear.
 */

import { type EditorState, Prec, StateEffect, StateField } from "@codemirror/state";
import { EditorView, type Tooltip, ViewPlugin, type ViewUpdate, hoverTooltip, keymap, showTooltip } from "@codemirror/view";
import { callAt, signatureOf } from "./calls";
import { docsTooltip, signatureTooltip } from "./docTooltip";
import type { KernelHelp } from "./kernelHelp";
import { toCodePoints } from "./positions";

type GetHelp = () => KernelHelp | null;

/** The tooltip opened from the keyboard or by typing; hover tooltips are CodeMirror's own. */
interface Shown {
  kind: "docs" | "signature";
  /** The `(` of the call, for a signature: it stays while the cursor is in that call. */
  open: number;
  tooltip: Tooltip;
}

const show = StateEffect.define<Shown | null>();

const shown = StateField.define<Shown | null>({
  create: () => null,
  update(value, tr) {
    for (const effect of tr.effects) if (effect.is(show)) return effect.value;
    if (value === null || (!tr.docChanged && tr.selection === undefined)) return value;
    if (value.kind === "docs") return null; // about one place: any move or edit closes it
    const call = callAt(tr.state, tr.state.selection.main.head);
    // A signature stays while the cursor is in the same call, and that call has not moved.
    return call?.open === value.open && tr.changes.mapPos(value.open) === value.open ? value : null;
  },
  provide: (field) => showTooltip.from(field, (value) => value?.tooltip ?? null),
});

/** Asks about `cursor` (UTF-16) of the editor's text; null when the kernel cannot say. */
async function inspect(help: KernelHelp | null, state: EditorState, cursor: number): Promise<string | null> {
  if (help === null || !help.available()) return null;
  const text = state.doc.toString();
  const reply = await help.inspect(text, toCodePoints(text, cursor));
  return reply?.found ? reply.text : null;
}

function hoverDocs(getHelp: GetHelp) {
  return hoverTooltip(async (view, pos) => {
    const word = view.state.wordAt(pos);
    if (word === null) return null;
    const text = await inspect(getHelp(), view.state, word.to);
    if (text === null) return null;
    return { pos: word.from, end: word.to, create: () => docsTooltip(text) };
  });
}

/** Only the latest request may open a tooltip, and only if the editor is still where it was asked. */
class Asker {
  private asked = 0;

  constructor(
    private readonly view: EditorView,
    private readonly getHelp: GetHelp,
  ) {}

  docsAtCursor(): void {
    const { state } = this.view;
    const head = state.selection.main.head;
    this.ask(head, (text) => {
      if (this.view.state.doc !== state.doc || this.view.state.selection.main.head !== head) return null;
      return { kind: "docs", open: head, tooltip: { pos: head, create: () => docsTooltip(text) } };
    });
  }

  signature(): void {
    const head = this.view.state.selection.main.head;
    const call = callAt(this.view.state, head);
    const current = this.view.state.field(shown);
    if (call === null || (current?.kind === "signature" && current.open === call.open)) return;
    this.ask(call.callee, (text) => {
      const signature = signatureOf(text);
      const now = callAt(this.view.state, this.view.state.selection.main.head);
      if (signature === null || now?.open !== call.open) return null;
      const tooltip = { pos: call.open, above: true, create: () => signatureTooltip(signature) };
      return { kind: "signature", open: call.open, tooltip };
    });
  }

  private ask(cursor: number, toShow: (text: string) => Shown | null): void {
    this.asked += 1;
    const asked = this.asked;
    void inspect(this.getHelp(), this.view.state, cursor).then((text) => {
      if (text === null || asked !== this.asked) return;
      const value = toShow(text);
      if (value !== null) this.view.dispatch({ effects: show.of(value) });
    });
  }

  destroy(): void {
    this.asked += 1; // an answer still on its way finds no editor
  }
}

/** Whether a transaction of this update typed `(` or `,` right before the cursor. */
function typedCallPunctuation(update: ViewUpdate): boolean {
  if (!update.transactions.some((tr) => tr.isUserEvent("input.type"))) return false;
  const head = update.state.selection.main.head;
  const before = update.state.sliceDoc(head - 1, head);
  return before === "(" || before === ",";
}

export function kernelTooltips(getHelp: GetHelp) {
  const asker = ViewPlugin.define((view) => new Asker(view, getHelp), {
    eventHandlers: {
      blur(_event, view) {
        if (view.state.field(shown) !== null) view.dispatch({ effects: show.of(null) });
      },
    },
  });
  const typing = EditorView.updateListener.of((update) => {
    if (update.docChanged && typedCallPunctuation(update)) update.view.plugin(asker)?.signature();
  });
  const keys = keymap.of([
    {
      key: "Shift-Tab",
      run(view) {
        const { state } = view;
        const range = state.selection.main;
        const line = state.doc.lineAt(range.head);
        const help = getHelp();
        // Spaces before the cursor or a selection: the indent keymap after this one takes Shift+Tab.
        if (!range.empty || state.sliceDoc(line.from, range.head).trim() === "") return false;
        if (help === null || !help.available()) return false;
        view.plugin(asker)?.docsAtCursor();
        return true;
      },
    },
    {
      key: "Escape",
      run(view) {
        if (view.state.field(shown) === null) return false;
        view.dispatch({ effects: show.of(null) });
        return true;
      },
    },
  ]);
  // Highest, and listed before the cell's own keys: Escape closes the tooltip before it leaves the cell.
  return [shown, asker, typing, hoverDocs(getHelp), Prec.highest(keys)];
}
