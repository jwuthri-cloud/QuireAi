/** The dot that shows a kernel's state: grey with no kernel, green while idle, amber while it works or is
 * paused in the debugger. */

import type { KernelState } from "../protocol/types";

export function dotClass(state: KernelState): string {
  if (state === "idle") return "dot dot--live";
  if (state === "busy" || state === "starting" || state === "paused") return "dot dot--busy";
  return "dot";
}

/** The words for a kernel's state, for a tooltip or a screen reader. */
export function kernelText(state: KernelState): string {
  return state === "off" || state === "dead" ? "no kernel" : `kernel ${state}`;
}
