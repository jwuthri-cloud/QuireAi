/** `@3` (the cell at position 3), `@above` (every cell above the asking one) and `$name` (a kernel
 * variable) inside a prompt. The server resolves them. */

export interface Mention {
  from: number;
  to: number;
  kind: "cell" | "variable";
  /** The text as typed: "@3", "@above" or "$df". */
  text: string;
}

/** Global and stateful: clone it (`new RegExp(MENTION)`) before any `exec` loop of your own. */
export const MENTION = /(?<![\w@$])(?:@(?:\d+|above)\b|\$[A-Za-z_]\w*)/g;

export function findMentions(text: string): Mention[] {
  return Array.from(text.matchAll(MENTION), (match) => ({
    from: match.index,
    to: match.index + match[0].length,
    kind: match[0].startsWith("@") ? ("cell" as const) : ("variable" as const),
    text: match[0],
  }));
}

/** The prompt cut into plain text and mentions, in order. */
export function splitMentions(text: string): (string | Mention)[] {
  const parts: (string | Mention)[] = [];
  let last = 0;
  for (const mention of findMentions(text)) {
    if (mention.from > last) parts.push(text.slice(last, mention.from));
    parts.push(mention);
    last = mention.to;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}
