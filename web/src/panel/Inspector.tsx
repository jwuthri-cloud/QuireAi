/** The context inspector: exactly what one turn sent to Claude, by section, with token counts. */

import { useEffect, useRef, useState } from "react";
import { formatTokens } from "../lib/format";
import { useUiActions } from "../notebook/ui";
import type { ContextReport, ContextSection, Usage } from "../protocol/types";

function SectionRow({ section, budget }: { section: ContextSection; budget: number }) {
  const [open, setOpen] = useState(false);
  const share = Math.min(100, (100 * section.tokens) / budget);
  return (
    <>
      <button
        className={section.key === "delta" ? "ctx-row is-delta" : "ctx-row"}
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="what">{section.title}</span>
        <span className="meter">
          <i style={{ width: `${share}%` }} />
        </span>
        <span className="tok">{formatTokens(section.tokens)}</span>
      </button>
      {open && <pre className="ctx-text">{section.text === "" ? "(empty)" : section.text}</pre>}
    </>
  );
}

interface InspectorProps {
  report: ContextReport;
  /** Exact token counts from the API, once the turn has ended. */
  usage: Usage | null;
  /** Open and scrolled into view when mounted (the user asked for it from a cell). */
  startOpen: boolean;
}

export function Inspector({ report, usage, startOpen }: InspectorProps) {
  const actions = useUiActions();
  const [open, setOpen] = useState(startOpen);
  const root = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    if (startOpen) {
      setOpen(true);
      root.current?.scrollIntoView({ block: "nearest" });
    }
  }, [startOpen]);

  return (
    <details className="inspector" ref={root} open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <span>Context sent · {report.mode === "full" ? "full" : "changes only"}</span>
        <span className="grow" />
        <span className="tot">
          {formatTokens(report.tokens)} of {formatTokens(report.budget)}
        </span>
      </summary>
      <div className="rows">
        {report.sections.map((section) => (
          <SectionRow key={section.key} section={section} budget={report.budget} />
        ))}
      </div>
      <div className="exact">
        Claude also gets the{" "}
        <button className="ctx-link" onClick={() => actions.setPromptEditor(true)}>
          system prompt
        </button>
        , the same for every question.
      </div>
      {usage !== null && (
        <div className="exact">
          Exact, from the API: input <b>{usage.input.toLocaleString()}</b> (cache read{" "}
          <b>{usage.cache_read.toLocaleString()}</b>) · output <b>{usage.output.toLocaleString()}</b>
        </div>
      )}
    </details>
  );
}
