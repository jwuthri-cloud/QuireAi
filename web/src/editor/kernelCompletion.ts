/**
 * Completion in code cells: what the live kernel offers (IPython knows the attributes of live objects,
 * dict keys, columns, paths, magics), merged with what the editor finds by itself (names in the cell,
 * builtins, keywords). The kernel's option wins when both offer the same label.
 */

import {
  type Completion,
  type CompletionContext,
  type CompletionResult,
  type CompletionSource,
  acceptCompletion,
  completeFromList,
  completionStatus,
  startCompletion,
} from "@codemirror/autocomplete";
import type { EditorState } from "@codemirror/state";
import type { KeyBinding } from "@codemirror/view";
import type { CompleteReply } from "../protocol/types";
import type { KernelHelp } from "./kernelHelp";
import { toCodePoints, toUtf16 } from "./positions";

/** IPython's kinds as CodeMirror's option types. */
const TYPES: Record<string, string> = {
  function: "function",
  class: "class",
  module: "namespace",
  instance: "variable",
  statement: "variable",
  param: "variable",
  property: "property",
  keyword: "keyword",
  magic: "keyword",
  path: "text",
};

/** A list for a name stays right while the user types more of the name: it is not asked for again. */
const NAME = /^[\w\xa1-￿]*$/;
/** While typing, the kernel is asked after a name character, `.`, `%` (a magic) or `["` (a key). The
 * shortcut (Ctrl+Space) asks it anywhere, a path in a string for example. */
const ASKS_KERNEL = /[\w\xa1-￿.%]|\[["']/;

/** The kernel's answer as a CodeMirror result, in the editor's positions. Null when it offers nothing. */
export function kernelResult(reply: CompleteReply, text: string): CompletionResult | null {
  if (reply.matches.length === 0) return null;
  const options = reply.matches.map(
    (match): Completion => ({
      label: match.text,
      ...(match.type !== null && { detail: match.type, type: TYPES[match.type] }),
      ...(match.signature !== null && { info: match.text + match.signature }),
    }),
  );
  return { from: toUtf16(text, reply.start), to: toUtf16(text, reply.end), options, validFor: NAME };
}

/** One result from the kernel's and the editor's: the editor's options join when they replace the same
 * range, and a label offered twice shows once. */
export function mergeResults(kernel: CompletionResult | null, local: readonly (CompletionResult | null)[]): CompletionResult | null {
  const found = local.filter((result): result is CompletionResult => result !== null);
  const base = kernel ?? found[0];
  if (base === undefined) return null;
  const options = [...base.options];
  const seen = new Set(options.map((option) => option.label));
  for (const result of found) {
    if (result === base || result.from !== base.from) continue;
    for (const option of result.options) {
      if (seen.has(option.label)) continue;
      seen.add(option.label);
      options.push(option);
    }
  }
  return { ...base, options };
}

/** What the editor's own sources (the language's) offer at the cursor. */
async function localResults(context: CompletionContext): Promise<(CompletionResult | null)[]> {
  const sources = context.state.languageDataAt<CompletionSource | readonly (string | Completion)[]>("autocomplete", context.pos);
  return Promise.all(sources.map((source) => (typeof source === "function" ? source : completeFromList(source))(context)));
}

/** Tab asks for completions when the cursor is right after code: one cursor, no selection, and not at
 * the start of a line or after a space. Anywhere else, Tab indents. */
export function tabCompletesAt(state: EditorState): boolean {
  const { ranges, main } = state.selection;
  return ranges.length === 1 && main.empty && /\S/.test(state.sliceDoc(Math.max(0, main.head - 1), main.head));
}

/** Tab, as in Jupyter: with the list open it takes the chosen completion; right after code it opens the
 * list; anywhere else the key goes on to the indent keymap. */
export const tabKey: KeyBinding = {
  key: "Tab",
  run(view) {
    const status = completionStatus(view.state);
    if (status === "active") {
      // A list that opened a moment ago takes nothing yet (the library's guard against a slip). The key
      // is used up all the same: no indent under an open list.
      acceptCompletion(view);
      return true;
    }
    if (!tabCompletesAt(view.state)) return false;
    // A list already on its way (the user typed a moment ago) is waited for, not asked for twice.
    return status === "pending" || startCompletion(view);
  },
};

/** The one completion source of a code editor. */
export function kernelCompletion(getHelp: () => KernelHelp | null): CompletionSource {
  return async (context) => {
    const local = await localResults(context);
    const help = getHelp();
    if (help === null || !help.available() || (!context.explicit && context.matchBefore(ASKS_KERNEL) === null)) {
      return mergeResults(null, local);
    }
    const text = context.state.doc.toString();
    const reply = await help.complete(text, toCodePoints(text, context.pos));
    if (context.aborted) return null;
    // No answer (the kernel is busy without a subshell, slow, or gone): the editor's own options only.
    // This is the planned fallback, not an error to show: the user is just typing.
    return mergeResults(reply === null ? null : kernelResult(reply, text), local);
  };
}
