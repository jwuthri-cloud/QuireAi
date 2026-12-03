/** Text with ANSI colour codes, as spans. Named colours come from the theme tokens (`--ansi-*`). */

import { type CSSProperties, memo, useMemo, useState } from "react";
import { type AnsiSpan, parseAnsi } from "./ansi";

function color(value: string | undefined): string | undefined {
  if (value === undefined) return undefined;
  return value.startsWith("#") ? value : `var(--ansi-${value})`;
}

function styleOf(span: AnsiSpan): CSSProperties | undefined {
  if (span.fg === undefined && span.bg === undefined && !span.bold && !span.italic && !span.underline) return undefined;
  return {
    color: color(span.fg),
    backgroundColor: color(span.bg),
    fontWeight: span.bold ? 620 : undefined,
    fontStyle: span.italic ? "italic" : undefined,
    textDecoration: span.underline ? "underline" : undefined,
  };
}

export const Ansi = memo(function Ansi({ text }: { text: string }) {
  const spans = useMemo(() => parseAnsi(text), [text]);
  return spans.map((span, index) => {
    const style = styleOf(span);
    return style === undefined ? (
      span.text
    ) : (
      <span key={index} style={style}>
        {span.text}
      </span>
    );
  });
});

const COLLAPSE_ABOVE = 40;
const COLLAPSED_LINES = 30;

/** A block of output text. Long blocks start collapsed. */
export function TextBlock({ text, className }: { text: string; className: string }) {
  const [open, setOpen] = useState(false);
  const lines = useMemo(() => text.split("\n"), [text]);
  const long = lines.length > COLLAPSE_ABOVE;
  const shown = long && !open ? lines.slice(0, COLLAPSED_LINES).join("\n") : text;
  return (
    <>
      <pre className={className}>
        <Ansi text={shown} />
      </pre>
      {long && (
        <button className="more" onClick={() => setOpen(!open)}>
          {open ? "Show less" : `Show all ${lines.length} lines`}
        </button>
      )}
    </>
  );
}
