/** The call the cursor is in, and the signature in the kernel's docs: for the signature tooltip. */

import { syntaxTree } from "@codemirror/language";
import type { EditorState } from "@codemirror/state";

/** A node of the syntax tree. Its type comes from @lezer/common, which Quire does not depend on itself. */
type SyntaxNode = ReturnType<ReturnType<typeof syntaxTree>["resolveInner"]>;

export interface Call {
  /** The end of what is called (`fit` in `model.fit(`): the kernel is asked about the name there. */
  callee: number;
  /** Where its `(` is. It tells two calls apart. */
  open: number;
}

/** Whether `pos` is between the brackets of an argument list (an unclosed one reaches to its end). */
function inside(list: SyntaxNode, pos: number): boolean {
  const closed = list.lastChild?.name === ")";
  return pos > list.from && (closed ? pos < list.to : pos <= list.to);
}

/** The innermost call whose arguments hold `pos`, or null outside every call. */
export function callAt(state: EditorState, pos: number): Call | null {
  for (let node: SyntaxNode | null = syntaxTree(state).resolveInner(pos, -1); node !== null; node = node.parent) {
    if (node.name === "ArgList" && node.parent?.name === "CallExpression" && inside(node, pos)) {
      return { callee: node.prevSibling?.to ?? node.from, open: node.from };
    }
  }
  return null;
}

const ANSI = /\u001b\[[0-9;]*[A-Za-z]/g;
const SIGNATURE = /^(?:Init |Call )?[Ss]ignature:\s*/;
const HEADER = /^[A-Z][A-Za-z ]*:/; // "Docstring:", "File:", "Type:"

/** The signature in IPython's docs for an object, as plain text, or null when they have none. */
export function signatureOf(docs: string): string | null {
  const lines = docs.replace(ANSI, "").split("\n");
  const first = lines.findIndex((line) => SIGNATURE.test(line));
  if (first === -1) return null;
  const rest = lines.slice(first + 1);
  const end = rest.findIndex((line) => HEADER.test(line));
  const signature = [lines[first]!.replace(SIGNATURE, ""), ...(end === -1 ? rest : rest.slice(0, end))];
  return signature.join("\n").trim() || null;
}
