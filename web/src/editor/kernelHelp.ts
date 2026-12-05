/**
 * What a code editor gets from the live kernel: completion (while typing, by Tab and by Ctrl+Space), docs
 * on hover and by Shift+Tab, and the signature of the call being typed. The kernel is reached through
 * `KernelHelp` (sync/codeHelp.ts).
 */

import { autocompletion } from "@codemirror/autocomplete";
import { type Extension, Prec } from "@codemirror/state";
import { keymap } from "@codemirror/view";
import type { CompleteReply, InspectReply } from "../protocol/types";
import { kernelCompletion, tabKey } from "./kernelCompletion";
import { kernelTooltips } from "./kernelTooltips";

/** Cursor positions count Unicode code points, as Jupyter does. Null: no answer, use the editor's own. */
export interface KernelHelp {
  /** A kernel runs: asking makes sense. Nothing here ever starts one. */
  available(): boolean;
  complete(code: string, cursor: number): Promise<CompleteReply | null>;
  inspect(code: string, cursor: number): Promise<InspectReply | null>;
}

/** Typing pauses this long before the completion list is asked for: the kernel is not asked per key. */
export const COMPLETION_DELAY_MS = 150;

/** `getHelp` is read at each request: null (no kernel link) leaves only the editor's own completion. */
export function kernelHelp(getHelp: () => KernelHelp | null): Extension {
  return [
    autocompletion({ override: [kernelCompletion(getHelp)], activateOnTypingDelay: COMPLETION_DELAY_MS }),
    Prec.high(keymap.of([tabKey])), // before the indent keymap, which takes Tab when this one does not
    kernelTooltips(getHelp),
  ];
}
