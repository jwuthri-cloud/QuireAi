/** Syntax colours: one tag-to-class map used by the editors and by the static (unmounted) code view. */

import { pythonLanguage } from "@codemirror/lang-python";
import { highlightCode, tagHighlighter, tags } from "@lezer/highlight";
import type { ReactNode } from "react";

/** The most specific tag of a token wins: `def` is a definition keyword before it is a keyword. */
export const quireHighlighter = tagHighlighter([
  { tag: [tags.keyword, tags.operatorKeyword], class: "tok-k" },
  { tag: tags.definitionKeyword, class: "tok-d" }, // def, class, lambda
  { tag: [tags.bool, tags.null, tags.self, tags.atom], class: "tok-a" }, // True, None
  { tag: [tags.string, tags.special(tags.string), tags.character, tags.monospace], class: "tok-s" },
  { tag: tags.number, class: "tok-n" },
  {
    tag: [
      tags.function(tags.variableName),
      tags.function(tags.propertyName),
      tags.definition(tags.function(tags.variableName)),
      tags.meta, // decorators
    ],
    class: "tok-f",
  },
  { tag: [tags.className, tags.definition(tags.className), tags.typeName], class: "tok-t" },
  { tag: [tags.variableName, tags.propertyName], class: "tok-v" },
  { tag: tags.operator, class: "tok-o" },
  { tag: [tags.comment, tags.processingInstruction], class: "tok-c" },
  { tag: tags.heading, class: "tok-h" },
  { tag: tags.emphasis, class: "tok-em" },
  { tag: tags.strong, class: "tok-strong" },
  { tag: [tags.link, tags.url], class: "tok-l" },
]);

/** Python source as highlighted React nodes, for a `<pre>`. */
export function highlightPython(code: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  highlightCode(
    code,
    pythonLanguage.parser.parse(code),
    quireHighlighter,
    (text, classes) => {
      nodes.push(
        classes === "" ? (
          text
        ) : (
          <span key={nodes.length} className={classes}>
            {text}
          </span>
        ),
      );
    },
    () => nodes.push("\n"),
  );
  return nodes;
}
