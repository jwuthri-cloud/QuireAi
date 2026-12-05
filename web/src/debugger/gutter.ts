/**
 * The debugger in a code cell's editor: a gutter of breakpoints (a click sets or clears one; F9 does it on
 * the cursor's line, see commands.ts) and the mark on the line where the code is paused.
 *
 * Breakpoints are markers at the start of their lines, so they move with their line as the user types.
 * A change that replaces the whole text from outside (Claude, another tab) is not typing: the lines move
 * by a diff of the old and the new text instead (breakpoints.ts).
 */

import { type EditorState, type Extension, Facet, MapMode, RangeSet, StateEffect, StateField, Transaction } from "@codemirror/state";
import { Decoration, type DecorationSet, EditorView, GutterMarker, ViewPlugin, gutter } from "@codemirror/view";
import "../styles/debugger.css";
import { type Lines, mapLines, sameLines, toggled } from "./breakpoints";
import { type DebugLink, placeOf } from "./link";

/** The paused line of this cell, with the key of its stop: a new key scrolls it into view. */
type Place = { line: number; key: string } | null;

interface Marks {
  breakpoints: RangeSet<GutterMarker>;
  paused: DecorationSet;
  place: Place;
}

class Dot extends GutterMarker {
  // A breakpoint whose line is joined to the line above stays, on that line: it is not deleted with the line break.
  override mapMode = MapMode.Simple;

  override toDOM(): Node {
    const dot = document.createElement("span");
    dot.className = "bp-dot";
    dot.setAttribute("aria-label", "Breakpoint");
    return dot;
  }
}

const DOT = new Dot();
const PAUSED = Decoration.line({ class: "cm-paused-line", attributes: { "aria-current": "step" } });
const setMarks = StateEffect.define<{ lines: Lines; place: Place }>();
/** The debug link and the cell of this editor. */
const debugCell = Facet.define<{ link: DebugLink; cellId: string }, { link: DebugLink; cellId: string } | null>({
  combine: (values) => values[0] ?? null,
});

/** What the page holds for this cell: its breakpoints, and the paused line if the code is paused in it. */
function wanted(link: DebugLink, cellId: string): { lines: Lines; place: Place } {
  const place = placeOf(link.getView());
  return {
    lines: link.breakpoints.get(cellId),
    place: place !== null && place.cell === cellId ? { line: place.line, key: place.key } : null,
  };
}

function lineStart(state: EditorState, line: number): number | null {
  return line >= 1 && line <= state.doc.lines ? state.doc.line(line).from : null;
}

function build(state: EditorState, lines: Lines, place: Place): Marks {
  const starts = [...new Set(lines.flatMap((line) => lineStart(state, line) ?? []))].sort((a, b) => a - b);
  const at = place === null ? null : lineStart(state, place.line);
  return {
    breakpoints: RangeSet.of(starts.map((from) => DOT.range(from))),
    paused: at === null ? Decoration.none : Decoration.set([PAUSED.range(at)]),
    place,
  };
}

function linesOf(state: EditorState, breakpoints: RangeSet<GutterMarker>): number[] {
  const lines = new Set<number>();
  breakpoints.between(0, state.doc.length, (from) => {
    lines.add(state.doc.lineAt(from).number);
  });
  return [...lines].sort((a, b) => a - b);
}

/** A change that puts a whole new text in place, made from outside the editor. */
function replacesAll(transaction: Transaction): boolean {
  if (transaction.annotation(Transaction.userEvent) !== undefined) return false;
  let whole = false;
  transaction.changes.iterChangedRanges((fromA, toA) => {
    whole ||= fromA === 0 && toA === transaction.startState.doc.length;
  });
  return whole;
}

const marks = StateField.define<Marks>({
  create(state) {
    const config = state.facet(debugCell);
    if (config === null) return build(state, [], null);
    const now = wanted(config.link, config.cellId);
    return build(state, now.lines, now.place);
  },
  update(value, transaction) {
    for (const effect of transaction.effects) {
      if (effect.is(setMarks)) return build(transaction.state, effect.value.lines, effect.value.place);
    }
    if (!transaction.docChanged) return value;
    if (replacesAll(transaction)) {
      const before = transaction.startState;
      const lines = mapLines(linesOf(before, value.breakpoints), before.doc.toString(), transaction.state.doc.toString());
      return build(transaction.state, lines, value.place);
    }
    return { ...value, breakpoints: value.breakpoints.map(transaction.changes), paused: value.paused.map(transaction.changes) };
  },
  provide: (field) => EditorView.decorations.from(field, (value) => value.paused),
});

/** The lines of the breakpoints in an editor's state, as it shows them. */
export function breakpointsIn(state: EditorState): number[] {
  return linesOf(state, state.field(marks).breakpoints);
}

/** The line marked as paused in an editor's state, or null. */
export function pausedLineIn(state: EditorState): number | null {
  let line: number | null = null;
  state.field(marks).paused.between(0, state.doc.length, (from) => {
    line = state.doc.lineAt(from).number;
  });
  return line;
}

/** Shows what the page holds now, if the editor shows something else. */
function show(view: EditorView, link: DebugLink, cellId: string): void {
  const now = wanted(link, cellId);
  const current = view.state.field(marks);
  const lines = [...now.lines].sort((a, b) => a - b);
  const samePlace = now.place?.key === current.place?.key && now.place?.line === current.place?.line;
  if (sameLines(lines, linesOf(view.state, current.breakpoints)) && samePlace) return;
  const start = now.place === null ? null : lineStart(view.state, now.place.line);
  const scroll = start !== null && now.place?.key !== current.place?.key;
  view.dispatch({
    effects: [setMarks.of(now), ...(scroll ? [EditorView.scrollIntoView(start, { y: "nearest", yMargin: 48 })] : [])],
  });
}

/** What the editor of one code cell needs for the debugger. */
export function debugGutter(link: DebugLink, cellId: string): Extension {
  const sync = ViewPlugin.define((view) => {
    // Breakpoints or the paused place changed outside this editor: show them.
    const unsubscribe = [
      link.breakpoints.subscribe(() => show(view, link, cellId)),
      link.subscribe(() => show(view, link, cellId)),
    ];
    // An editor that opens on the paused line (the cell was selected at the stop) brings it into view,
    // once the page has scrolled to the cell itself.
    const place = wanted(link, cellId).place;
    const frame = requestAnimationFrame(() => {
      const start = place === null ? null : lineStart(view.state, place.line);
      if (start !== null) view.dispatch({ effects: EditorView.scrollIntoView(start, { y: "nearest", yMargin: 48 }) });
    });
    return {
      update(update) {
        // Typing moved the markers: the page's breakpoints follow them, counted on the new text.
        if (update.docChanged) link.breakpoints.set(cellId, breakpointsIn(update.state), update.state.doc.toString());
      },
      destroy() {
        cancelAnimationFrame(frame);
        for (const stop of unsubscribe) stop();
      },
    };
  });

  return [
    debugCell.of({ link, cellId }),
    marks,
    gutter({
      class: "cm-bp-gutter",
      markers: (view) => view.state.field(marks).breakpoints,
      initialSpacer: () => DOT,
      domEventHandlers: {
        mousedown(view, block, event) {
          if ((event as MouseEvent).button !== 0) return false;
          event.preventDefault();
          const line = view.state.doc.lineAt(block.from).number; // the line of the gutter row pressed
          link.setLines(cellId, toggled(breakpointsIn(view.state), line), view.state.doc.toString());
          return true;
        },
      },
    }),
    sync,
  ];
}
