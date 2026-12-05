/** Keyboard map. Pure: a key goes in, a command id comes out. */

export interface KeyInput {
  key: string;
  shift: boolean;
  /** Cmd on macOS, Ctrl elsewhere. */
  mod: boolean;
  alt: boolean;
  /** Text is selected on the page: Cmd+C then copies that text, not the cell. */
  selection: boolean;
}

export interface KeyResult {
  command: string | null;
  /** First key of a two-key chord ("d", "i", "0") that waits for its second press. */
  pending: string | null;
}

/** Shortcuts that work everywhere, also while typing. */
export function globalKey(input: KeyInput): string | null {
  if (!input.mod || input.alt) return null;
  const key = input.key.toLowerCase();
  if (key === "s" && !input.shift) return "notebook.save";
  if (key === "k" && !input.shift) return "claude.focus";
  if (key === "j" && !input.shift) return "view.terminal";
  if (key === "f" && !input.shift) return "view.find";
  if (key === "p" && input.shift) return "view.palette";
  if (key === "o" && input.shift) return "view.outline";
  if (key === "e" && input.shift) return "view.files";
  if (key === "g" && input.shift) return "view.git";
  if (key === "i" && input.shift) return "view.variables";
  return null;
}

const CHORDS: Record<string, string> = { d: "cell.delete", i: "kernel.interrupt", "0": "kernel.restart" };

const SINGLE: Record<string, string> = {
  j: "select.next",
  ArrowDown: "select.next",
  k: "select.prev",
  ArrowUp: "select.prev",
  ArrowLeft: "cell.fold-close",
  ArrowRight: "cell.fold-open",
  Enter: "cell.edit",
  a: "cell.insert-above",
  b: "cell.insert-below",
  c: "cell.ask-below",
  m: "cell.to-markdown",
  y: "cell.to-code",
  r: "cell.to-raw",
  o: "cell.collapse",
  x: "cell.cut",
  v: "cell.paste",
  z: "cell.undo-delete",
  f: "view.find",
};

/** Cmd+X, Cmd+C and Cmd+V act on the selected cell, as on a file in a file manager. */
const CLIPBOARD: Record<string, string> = { x: "cell.cut", c: "cell.copy", v: "cell.paste" };

/** Command mode (no editor has the focus). `pending` is the chord key pressed just before, if any. */
export function commandKey(input: KeyInput, pending: string | null): KeyResult {
  if (input.alt) return { command: null, pending: null };
  if (input.key === "Enter" && input.shift) return { command: "cell.run-advance", pending: null };
  if (input.key === "Enter" && input.mod) return { command: "cell.run", pending: null };
  if (input.mod && !input.shift && !input.selection) {
    return { command: CLIPBOARD[input.key.toLowerCase()] ?? null, pending: null };
  }
  if (input.mod || input.shift) return { command: null, pending: null };
  if (input.key in CHORDS) {
    return pending === input.key ? { command: CHORDS[input.key]!, pending: null } : { command: null, pending: input.key };
  }
  return { command: SINGLE[input.key] ?? null, pending: null };
}
