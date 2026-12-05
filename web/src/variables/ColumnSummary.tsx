/** The summary of one column of a frame, on the rows that pass the filter: its counts, its statistics or
 * its most frequent values, and a histogram of plain bars. The kernel computes it when the panel opens,
 * and again when the filter changes or a run ends. */

import { X } from "lucide-react";
import { useEffect, useState } from "react";
import type { ColumnSummary, TableCell, VarsSummary } from "../protocol/table";
import { useClient } from "../sync/store";
import { type Ask, barShares, cellText } from "./view";

function count(value: number | null): string {
  return value === null ? "—" : value.toLocaleString("en-US");
}

function Facts({ summary }: { summary: ColumnSummary }) {
  const value = (cell: TableCell) => cellText(cell, summary.dtype).text;
  const facts: [string, string][] = [
    ["rows", count(summary.rows)],
    ["missing", count(summary.missing)],
    ["distinct", count(summary.distinct)],
  ];
  if (summary.kind === "number" && summary.min !== null) {
    facts.push(["min", value(summary.min)], ["25%", value(summary.q25)], ["median", value(summary.q50)]);
    facts.push(["75%", value(summary.q75)], ["max", value(summary.max)], ["mean", value(summary.mean)]);
  } else if (summary.kind === "date" && summary.min !== null) {
    facts.push(["first", value(summary.min)], ["last", value(summary.max)]);
  }
  return (
    <dl className="frame-facts">
      {facts.map(([term, text]) => (
        <div key={term}>
          <dt>{term}</dt>
          <dd>{text}</dd>
        </div>
      ))}
    </dl>
  );
}

function Histogram({ summary }: { summary: ColumnSummary }) {
  const bars = summary.histogram;
  const shares = barShares(bars.map((bar) => bar.count));
  const edge = (cell: TableCell) => cellText(cell, "float").text;
  const low = edge(bars[0]!.low);
  const high = edge(bars.at(-1)!.high);
  return (
    <figure className="frame-histogram">
      <div className="bars" role="img" aria-label={`Histogram of ${bars.length} bars, from ${low} to ${high}`}>
        {bars.map((bar, at) => (
          <span key={at} style={{ height: `${shares[at]}%` }} title={`${edge(bar.low)} to ${edge(bar.high)}: ${count(bar.count)}`} />
        ))}
      </div>
      <figcaption>
        <span>{low}</span>
        <span>{high}</span>
      </figcaption>
    </figure>
  );
}

function TopValues({ summary }: { summary: ColumnSummary }) {
  const shares = barShares(summary.top.map((entry) => entry.count));
  return (
    <ol className="frame-top" aria-label="Most frequent values">
      {summary.top.map((entry, at) => {
        const shown = cellText(entry.value, summary.dtype);
        return (
          <li key={at}>
            <span className={shown.missing ? "value is-missing" : "value"}>{shown.text}</span>
            <span className="count">{count(entry.count)}</span>
            <span className="bar" style={{ width: `${shares[at]}%` }} />
          </li>
        );
      })}
    </ol>
  );
}

interface ColumnSummaryPanelProps {
  name: string;
  column: string;
  /** The filter and the search the summary follows. */
  ask: Ask;
  /** The summary the kernel made last for this page, of whatever column. */
  answer: VarsSummary | null;
  /** Changes when the kernel may hold other values. */
  freshness: string;
  onClose(): void;
}

export function ColumnSummaryPanel({ name, column, ask, answer, freshness, onClose }: ColumnSummaryPanelProps) {
  const client = useClient();
  const [sent, setSent] = useState<number | null>(null);
  const filters = JSON.stringify(ask.filters); // by value: an equal filter asks nothing new
  useEffect(() => {
    setSent(client.summariseColumn({ name, column, filters: JSON.parse(filters), search: ask.search }));
  }, [client, name, column, filters, ask.search, freshness]);

  const shown = answer !== null && answer.name === name && answer.column === column ? answer : null;
  const summary = shown?.summary ?? null;
  return (
    <aside className={shown !== null && shown.id !== sent ? "frame-summary is-awaited" : "frame-summary"} aria-label={`Summary of ${column}`}>
      <header>
        <h3>{column}</h3>
        {summary !== null && <span className="dtype">{summary.dtype}</span>}
        <span className="grow" />
        <button className="icon-btn" aria-label="Close the summary" title="Close the summary" onClick={onClose}>
          <X />
        </button>
      </header>
      {shown === null && <p className="frame-line">Asking the kernel…</p>}
      {shown?.error != null && (
        <p className="frame-line is-bad" role="status">
          {shown.error}
        </p>
      )}
      {summary !== null && (
        <>
          <Facts summary={summary} />
          {summary.histogram.length > 0 && <Histogram summary={summary} />}
          {summary.top.length > 0 && <TopValues summary={summary} />}
          {summary.note !== null && (
            <p className="frame-line is-bad" role="status">
              {summary.note}
            </p>
          )}
        </>
      )}
    </aside>
  );
}
