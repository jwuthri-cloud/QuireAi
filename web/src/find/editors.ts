/**
 * The cell editors that are open, for the find bar. An editor owns its text, so the bar works on the
 * editor itself: it marks the matches there, selects one, and replaces through it, which makes a
 * replace one more step in that editor's undo history.
 *
 * Each open notebook has its own list of editors and its own query to show (NotebookClient.editors):
 * two notebooks may hold cells with the same id, and the find bar of one must not reach into the other.
 */

import { EditorSelection, type EditorState, type Extension, StateEffect, StateField } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, ViewPlugin } from "@codemirror/view";
import { type Edit, type Search, type Span, findSpans } from "./search";

const setShown = StateEffect.define<Search | null>();
const MATCH = Decoration.mark({ class: "find-match" });
const CURRENT = Decoration.mark({ class: "find-match find-match--current" });

/** A mark on every match; the match that is selected is the one the bar is at. */
function marksOf(state: EditorState, search: Search | null): DecorationSet {
  if (search === null) return Decoration.none;
  const { from, to } = state.selection.main;
  return Decoration.set(
    findSpans(state.doc.toString(), search).map((span) =>
      (span.from === from && span.to === to ? CURRENT : MATCH).range(span.from, span.to),
    ),
  );
}

export class CellEditors {
  private readonly editors = new Map<string, EditorView>();
  /** The query whose matches the editors mark; null while the bar is closed or empty. */
  private shown: Search | null = null;

  private readonly matchMarks = StateField.define<{ search: Search | null; marks: DecorationSet }>({
    // An editor that opens while the bar is in use shows the matches from the start.
    create: (state) => ({ search: this.shown, marks: marksOf(state, this.shown) }),
    update(value, transaction) {
      let search = value.search;
      for (const effect of transaction.effects) if (effect.is(setShown)) search = effect.value;
      if (search === value.search && !transaction.docChanged && transaction.selection === undefined) return value;
      return { search, marks: marksOf(transaction.state, search) };
    },
    provide: (field) => EditorView.decorations.from(field, (value) => value.marks),
  });

  /** What the editor of a cell's source needs for find and replace: it marks the matches and joins the list. */
  extension(cellId: string): Extension {
    return [
      this.matchMarks,
      ViewPlugin.define((view) => {
        this.editors.set(cellId, view);
        return {
          destroy: () => {
            this.editors.delete(cellId);
          },
        };
      }),
    ];
  }

  /** The open editor of a cell's source, if it has one. */
  of(cellId: string): EditorView | undefined {
    return this.editors.get(cellId);
  }

  /** `node` is in the editor of a cell. */
  contain(node: Node): boolean {
    return [...this.editors.values()].some((view) => view.dom.contains(node));
  }

  /** Marks the matches of `search` in the open editors and in those that open later; null takes the marks away. */
  show(search: Search | null): void {
    this.shown = search;
    for (const view of this.editors.values()) view.dispatch({ effects: setShown.of(search) });
  }
}

/** Selects a match and scrolls it into view. The editor does not take the focus. */
export function selectIn(view: EditorView, span: Span): void {
  view.dispatch({
    selection: { anchor: span.from, head: span.to },
    // 48px: the room that the notebook column keeps around a cell it scrolls to.
    effects: EditorView.scrollIntoView(EditorSelection.range(span.from, span.to), { y: "nearest", yMargin: 48 }),
  });
}

/** Makes the edits as one change, as if typed: the cell hears of it, and one undo takes it back. */
export function replaceIn(view: EditorView, edits: readonly Edit[]): void {
  view.dispatch({ changes: edits, userEvent: "input.replace" });
}
