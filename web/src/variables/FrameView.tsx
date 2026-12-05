/** A pandas or polars frame as a grid: a search over all columns, conditions on columns, a click on a
 * header to sort, a summary of one column, and its filter and order copied as code. The kernel does the
 * work; this sends what the user asks and shows the page that comes back. */

import {
  ArrowDown,
  ArrowUp,
  ChartColumn,
  ChevronLeft,
  ChevronRight,
  ClipboardCopy,
  ListFilter,
  type LucideIcon,
  Maximize2,
  Minimize2,
  Search,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { ColumnFilter, FrameTable, TableColumn, VarsSummary } from "../protocol/table";
import type { VarsView } from "../protocol/types";
import { copyAsCode } from "./code";
import { ColumnSummaryPanel } from "./ColumnSummary";
import { OPERATIONS, draftFor, isDay, opLabel, readiness, readyFilters, sameFilters, valuesOf, withColumn } from "./filters";
import { type Ask, type Step, cellText, columnsLabel, filtered, pageLabel, rowsLabel, sortClicked, stepped } from "./view";

/** How long typing must pause before the kernel is asked again. */
const TYPING_PAUSE_MS = 350;

function placeholder(column: TableColumn): string {
  if (column.kind === "number") return "number";
  if (column.kind === "date") return isDay(column) ? "2024-01-31" : "2024-01-31 14:30";
  return "text";
}

interface FilterRowProps {
  draft: ColumnFilter;
  columns: readonly TableColumn[];
  onChange(draft: ColumnFilter): void;
  onRemove(): void;
}

/** One condition: a column, what must hold, and the value or values it holds for. */
function FilterRow({ draft, columns, onChange, onRemove }: FilterRowProps) {
  const at = columns.findIndex((column) => column.name === draft.column);
  const column = columns[at];
  const state = readiness(draft, columns);
  const problem = state.ready ? null : state.problem;
  const valueInput = (which: "value" | "value2", label: string) =>
    column?.kind === "bool" ? (
      <select aria-label={label} value={draft[which]} onChange={(event) => onChange({ ...draft, [which]: event.target.value })}>
        <option value="true">true</option>
        <option value="false">false</option>
      </select>
    ) : (
      <input
        type="text"
        spellCheck={false}
        aria-label={label}
        aria-invalid={problem !== null}
        placeholder={column === undefined ? "" : placeholder(column)}
        value={draft[which]}
        onChange={(event) => onChange({ ...draft, [which]: event.target.value })}
      />
    );
  return (
    <li className="frame-filter">
      <select
        aria-label="Column"
        // By position: a column may have any name, also an empty one.
        value={at === -1 ? "" : String(at)}
        onChange={(event) => onChange(withColumn(draft, columns[Number(event.target.value)]!))}
      >
        {at === -1 && <option value="">{draft.column}</option>}
        {columns.map((entry, index) => (
          <option key={index} value={index}>
            {entry.name === "" ? "(no name)" : entry.name}
          </option>
        ))}
      </select>
      {column !== undefined && (
        <select
          aria-label="Condition"
          value={draft.op}
          onChange={(event) => onChange({ ...draft, op: event.target.value as ColumnFilter["op"] })}
        >
          {OPERATIONS[column.kind].map((op) => (
            <option key={op} value={op}>
              {opLabel(op, column.kind)}
            </option>
          ))}
        </select>
      )}
      {valuesOf(draft.op) >= 1 && valueInput("value", valuesOf(draft.op) === 2 ? "From" : "Value")}
      {valuesOf(draft.op) === 2 && (
        <>
          <span>and</span>
          {valueInput("value2", "To")}
        </>
      )}
      <button className="icon-btn" aria-label="Remove this condition" title="Remove this condition" onClick={onRemove}>
        <X />
      </button>
      {problem !== null && (
        <span className="frame-filter-problem" role="status">
          {problem}
        </span>
      )}
    </li>
  );
}

interface FrameViewProps {
  /** The variable's name: the copied code starts with it. */
  name: string;
  view: VarsView;
  table: FrameTable;
  /** What the pane asked last: the filter and the order go on from it. */
  ask: Ask;
  /** True while the page shows an older answer and the newer one is on its way. */
  awaited: boolean;
  full: boolean;
  /** The summary of a column the kernel made last for this page. */
  summary: VarsSummary | null;
  /** Changes when the kernel may hold other values: a summary on show is asked again. */
  freshness: string;
  onAsk(ask: Ask): void;
  onFull(full: boolean): void;
}

export function FrameView({ name, view, table, ask, awaited, full, summary, freshness, onAsk, onFull }: FrameViewProps) {
  // What the user is typing. Conditions go to the kernel once they are complete and typing pauses.
  const [drafts, setDrafts] = useState<ColumnFilter[]>(ask.filters);
  const [search, setSearch] = useState(ask.search);
  const [summaryOf, setSummaryOf] = useState<string | null>(null);
  const [copied, setCopied] = useState<{ text: string; bad: boolean } | null>(null);

  useEffect(() => {
    const ready = readyFilters(drafts, table.described);
    if (sameFilters(ready, ask.filters) && search === ask.search) return;
    const timer = setTimeout(() => onAsk(filtered(ask, ready, search)), TYPING_PAUSE_MS);
    return () => clearTimeout(timer);
  }, [drafts, search, ask, table.described, onAsk]);

  const step = (to: Step, label: string, Icon: LucideIcon) => {
    const next = stepped(view, to);
    return (
      <button className="icon-btn" aria-label={label} title={label} disabled={next === null} onClick={() => next !== null && onAsk(next)}>
        <Icon />
      </button>
    );
  };

  const copy = async () => {
    const made = copyAsCode(name, table);
    if ("problem" in made) {
      setCopied({ text: made.problem, bad: true });
      return;
    }
    try {
      await navigator.clipboard.writeText(made.code);
      setCopied({ text: `Copied: ${made.code}`, bad: false });
    } catch (error) {
      const reason = error instanceof Error ? error.message : String(error);
      setCopied({ text: `Could not copy (${reason.replace(/\.$/, "")}). The code: ${made.code}`, bad: true });
    }
  };

  const first = table.columns[0] ?? table.described[0];
  const sortLabel = (column: TableColumn) => {
    if (table.sort !== column.name) return `Sort by ${column.name}, ascending`;
    return table.descending ? `Sorted by ${column.name}, descending: show the frame's own order` : `Sorted by ${column.name}, ascending: sort descending`;
  };

  return (
    <div className={awaited ? "frame is-awaited" : "frame"}>
      <div className="frame-bar">
        <span className="frame-rows">{rowsLabel(table)}</span>
        <label className="frame-search">
          <Search aria-hidden="true" />
          <input
            type="search"
            spellCheck={false}
            aria-label="Search all columns"
            placeholder="Search all columns"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
        <button
          className="btn btn--sm btn--ghost"
          disabled={first === undefined}
          title="Add a condition on a column"
          onClick={() => first !== undefined && setDrafts([...drafts, draftFor(first)])}
        >
          <ListFilter aria-hidden="true" />
          Filter
        </button>
        <span className="grow" />
        {view.pages > 1 && (
          <span className="group">
            {step("page.prev", "Previous page", ChevronLeft)}
            {pageLabel(view)}
            {step("page.next", "Next page", ChevronRight)}
          </span>
        )}
        {view.shown < view.column_count && (
          <span className="group">
            {step("columns.prev", "Previous columns", ChevronLeft)}
            {columnsLabel(view)}
            {step("columns.next", "Next columns", ChevronRight)}
          </span>
        )}
        <button
          className="icon-btn"
          aria-label="Copy the filter and the order as code"
          title={`Copy the filter and the order as ${table.library} code`}
          onClick={() => void copy()}
        >
          <ClipboardCopy />
        </button>
        <button
          className="icon-btn"
          aria-label={full ? "Back to the pane" : "Show full size"}
          title={full ? "Back to the pane (Esc)" : "Show full size"}
          onClick={() => onFull(!full)}
        >
          {full ? <Minimize2 /> : <Maximize2 />}
        </button>
      </div>
      {drafts.length > 0 && (
        <ul className="frame-filters" aria-label="Conditions: all must hold">
          {drafts.map((draft, index) => (
            <FilterRow
              key={index}
              draft={draft}
              columns={table.described}
              onChange={(changed) => setDrafts(drafts.with(index, changed))}
              onRemove={() => setDrafts(drafts.filter((_, at) => at !== index))}
            />
          ))}
        </ul>
      )}
      {copied !== null && (
        <p className={copied.bad ? "frame-line is-bad" : "frame-line"} role="status">
          {copied.text}
        </p>
      )}
      {table.problem !== null && (
        <p className="frame-line is-bad" role="alert">
          {table.problem}
        </p>
      )}
      {table.note !== null && <p className="frame-line">{table.note}</p>}
      <div className="frame-main">
        <div className="frame-scroll">
          <table className="frame-grid">
            <thead>
              <tr>
                <th scope="col" className="frame-index">
                  {table.index_name ?? ""}
                </th>
                {table.columns.map((column, at) => (
                  <th
                    key={at}
                    scope="col"
                    aria-sort={table.sort === column.name ? (table.descending ? "descending" : "ascending") : undefined}
                    className={column.kind === "number" ? "is-number" : undefined}
                  >
                    <div className="frame-head">
                      <button className="frame-sort" title={sortLabel(column)} aria-label={sortLabel(column)} onClick={() => onAsk(sortClicked(ask, column.name))}>
                        <span className="name">
                          {column.name}
                          {table.sort === column.name && (table.descending ? <ArrowDown aria-hidden="true" /> : <ArrowUp aria-hidden="true" />)}
                        </span>
                        <span className="dtype">{column.dtype}</span>
                      </button>
                      <button
                        className="icon-btn"
                        aria-label={`Summary of ${column.name}`}
                        title={`Summary of ${column.name}`}
                        aria-pressed={summaryOf === column.name}
                        onClick={() => setSummaryOf(summaryOf === column.name ? null : column.name)}
                      >
                        <ChartColumn />
                      </button>
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.cells.map((row, at) => (
                <tr key={at}>
                  <th scope="row" className="frame-index">
                    {cellText(table.index[at] ?? null, "").text}
                  </th>
                  {row.map((value, column) => {
                    const shown = cellText(value, table.columns[column]?.dtype ?? "");
                    const classes = [table.columns[column]?.kind === "number" ? "is-number" : "", shown.missing ? "is-missing" : ""];
                    return (
                      <td key={column} className={classes.join(" ").trim() || undefined}>
                        {shown.text}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          {table.cells.length === 0 && table.problem === null && (
            <p className="frame-line">{table.rows === 0 ? "The frame has no rows." : "No row passes the filter."}</p>
          )}
        </div>
        {summaryOf !== null && (
          <ColumnSummaryPanel
            name={name}
            column={summaryOf}
            ask={ask}
            answer={summary}
            freshness={freshness}
            onClose={() => setSummaryOf(null)}
          />
        )}
      </div>
    </div>
  );
}
