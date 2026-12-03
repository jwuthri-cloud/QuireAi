/** `@cell` and `$variable` support for prompt editors: completion and chip-like marks. */

import type { CompletionSource } from "@codemirror/autocomplete";
import {
  Decoration,
  type DecorationSet,
  type EditorView,
  MatchDecorator,
  ViewPlugin,
  type ViewUpdate,
} from "@codemirror/view";
import { MENTION } from "../lib/mentions";

export interface MentionData {
  /** 1-based position and a short description of every cell. */
  cells: { position: number; label: string }[];
  /** Name and a short description (type, shape) of every kernel variable. */
  variables: { name: string; label: string }[];
}

export function mentionCompletion(getData: () => MentionData): CompletionSource {
  return (context) => {
    const typed = context.matchBefore(/(?<![\w@$])[@$]\w*/);
    if (typed === null) return null;
    const data = getData();
    const all = typed.text.startsWith("@")
      ? [
          { label: "@above", detail: "every cell above this one, in full", type: "keyword" },
          ...data.cells.map((cell) => ({ label: `@${cell.position}`, detail: cell.label, type: "text" })),
        ]
      : data.variables.map((variable) => ({
          label: `$${variable.name}`,
          detail: variable.label,
          type: "variable",
        }));
    // Filtered here, not by CodeMirror: its ranking sorts by label, which puts @10 before @2 and @above last.
    const options = all.filter((option) => option.label.startsWith(typed.text));
    return { from: typed.from, options, filter: false };
  };
}

const matcher = new MatchDecorator({
  regexp: new RegExp(MENTION.source, "g"),
  decoration: Decoration.mark({ class: "mention" }),
});

export const mentionMarks = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet;
    constructor(view: EditorView) {
      this.decorations = matcher.createDeco(view);
    }
    update(update: ViewUpdate): void {
      this.decorations = matcher.updateDeco(update, this.decorations);
    }
  },
  { decorations: (plugin) => plugin.decorations },
);
