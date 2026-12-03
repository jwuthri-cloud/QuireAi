/** ANSI SGR parser for kernel stream output and tracebacks. */

export interface AnsiSpan {
  text: string;
  /** A named colour ("red", "bright-blue") or a "#rrggbb" value. */
  fg?: string;
  bg?: string;
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
}

type Style = Omit<AnsiSpan, "text">;

const NAMES = ["black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"] as const;
// CSI sequences: ESC [ params final-byte. Only "m" (SGR) carries style; the rest are dropped.
const CSI = /\u001b\[([0-9;]*)([A-Za-z])/g;

function hex(r: number, g: number, b: number): string {
  return "#" + [r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("");
}

function color256(n: number): string {
  if (n < 8) return NAMES[n]!;
  if (n < 16) return `bright-${NAMES[n - 8]!}`;
  if (n < 232) {
    const i = n - 16;
    const level = (v: number) => (v === 0 ? 0 : 55 + v * 40);
    return hex(level(Math.floor(i / 36)), level(Math.floor(i / 6) % 6), level(i % 6));
  }
  const gray = 8 + (n - 232) * 10;
  return hex(gray, gray, gray);
}

/** Reads an extended colour (38/48 ; 5 ; n  or  38/48 ; 2 ; r ; g ; b). Returns the colour and codes consumed. */
function extended(codes: number[], at: number): { color?: string; used: number } {
  const mode = codes[at + 1];
  if (mode === 5 && codes[at + 2] !== undefined) return { color: color256(codes[at + 2]!), used: 2 };
  if (mode === 2 && codes[at + 4] !== undefined) {
    return { color: hex(codes[at + 2]!, codes[at + 3]!, codes[at + 4]!), used: 4 };
  }
  return { used: codes.length - at - 1 };
}

function applySgr(style: Style, params: string): Style {
  const codes = params === "" ? [0] : params.split(";").map(Number);
  let next: Style = { ...style };
  for (let i = 0; i < codes.length; i++) {
    const code = codes[i]!;
    if (code === 0) next = {};
    else if (code === 1) next.bold = true;
    else if (code === 3) next.italic = true;
    else if (code === 4) next.underline = true;
    else if (code === 22) delete next.bold;
    else if (code === 23) delete next.italic;
    else if (code === 24) delete next.underline;
    else if (code >= 30 && code <= 37) next.fg = NAMES[code - 30]!;
    else if (code >= 90 && code <= 97) next.fg = `bright-${NAMES[code - 90]!}`;
    else if (code === 39) delete next.fg;
    else if (code >= 40 && code <= 47) next.bg = NAMES[code - 40]!;
    else if (code >= 100 && code <= 107) next.bg = `bright-${NAMES[code - 100]!}`;
    else if (code === 49) delete next.bg;
    else if (code === 38 || code === 48) {
      const { color, used } = extended(codes, i);
      if (color !== undefined) next[code === 38 ? "fg" : "bg"] = color;
      i += used;
    }
  }
  return next;
}

export function parseAnsi(input: string): AnsiSpan[] {
  const spans: AnsiSpan[] = [];
  let style: Style = {};
  let last = 0;
  const push = (text: string) => {
    if (text !== "") spans.push({ text, ...style });
  };
  for (const match of input.matchAll(CSI)) {
    push(input.slice(last, match.index));
    if (match[2] === "m") style = applySgr(style, match[1]!);
    last = match.index + match[0].length;
  }
  push(input.slice(last));
  return spans;
}
