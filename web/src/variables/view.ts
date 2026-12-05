/** The Variables pane's logic, pure: what to ask the server to show, and what the controls say. */

import type { ColumnFilter, FrameTable, TableCell } from "../protocol/table";
import type { KernelInfo, Variable, VarsView, VarsViewRequest } from "../protocol/types";

/** What the pane asks the server to show: one variable, and which part of it. */
export type Ask = Omit<VarsViewRequest, "t" | "id" | "width">;

/** A variable from its start: the first page and the first columns, in its own order, not filtered. */
export function askFor(name: string): Ask {
  return { name, page: 0, offset: 0, sort: null, descending: false, filters: [], search: "" };
}

/** The ask that a drawing answers. The kernel moves a page or a column that is out of range, so the
 * next step is counted from the drawing, not from what was asked. */
export function askOf(view: VarsView): Ask {
  const table = view.table;
  return {
    name: view.name,
    page: view.page,
    offset: view.offset,
    sort: table?.sort ?? null,
    descending: table?.descending ?? false,
    filters: table?.filters ?? [],
    search: table?.search ?? "",
  };
}

export type Step = "page.prev" | "page.next" | "columns.prev" | "columns.next";

/** The ask one step further through the rows or the columns of a drawing. Null: there is no such step. */
export function stepped(view: VarsView, step: Step): Ask | null {
  const ask = askOf(view);
  switch (step) {
    case "page.prev":
      return view.page > 0 ? { ...ask, page: view.page - 1 } : null;
    case "page.next":
      return view.page + 1 < view.pages ? { ...ask, page: view.page + 1 } : null;
    case "columns.prev":
      // Back by as many columns as fit now: the window before may have held another number.
      return view.offset > 0 ? { ...ask, offset: Math.max(0, view.offset - Math.max(view.shown, 1)) } : null;
    case "columns.next":
      return view.offset + view.shown < view.column_count ? { ...ask, offset: view.offset + view.shown } : null;
  }
}

/** The ask after a click on a column's header: ascending, then descending, then the frame's own order.
 * The rows start again from the first page. */
export function sortClicked(ask: Ask, column: string): Ask {
  const first = { ...ask, page: 0 };
  if (first.sort !== column) return { ...first, sort: column, descending: false };
  return first.descending ? { ...first, sort: null, descending: false } : { ...first, descending: true };
}

/** The ask for other conditions or another search, from the first page. */
export function filtered(ask: Ask, filters: ColumnFilter[], search: string): Ask {
  return { ...ask, page: 0, filters, search };
}

/** The values of a cell as missing ones arrive from the kernel: they are shown quiet. */
const MISSING = new Set(["nan", "NaN", "NaT", "<NA>", "None"]);

/** A cell of the grid as text, and whether it is a value that is not there. Numbers keep up to eight
 * significant digits; a whole number in a column of floats keeps its ".0", as pandas writes it. */
export function cellText(value: TableCell, dtype: string): { text: string; missing: boolean } {
  if (value === null) return { text: "None", missing: true };
  if (typeof value === "boolean") return { text: value ? "True" : "False", missing: false };
  if (typeof value === "number") {
    if (Number.isInteger(value)) return { text: /float/i.test(dtype) ? `${value}.0` : String(value), missing: false };
    return { text: String(Number(value.toPrecision(8))), missing: false };
  }
  return { text: value, missing: MISSING.has(value) };
}

/** Changes when the kernel's variables change in a way the list shows: the drawing is then asked again. */
export function variablesKey(variables: readonly Variable[]): string {
  return variables.map((variable) => [variable.name, variable.type, variable.shape ?? "", variable.summary].join("\u0000")).join("\n");
}

/** The one line shown in place of the list when there is nothing to list. Null: there are variables. */
export function emptyLine(kernel: KernelInfo, count: number): string | null {
  if (count > 0) return null;
  if (kernel.state === "off" || kernel.state === "dead") return "No kernel is running. Run a cell to start one.";
  if (kernel.state === "starting") return "The kernel is starting.";
  return "The kernel has no variables yet.";
}

export function pageLabel(view: VarsView): string {
  return `page ${view.page + 1} of ${view.pages}`;
}

export function columnsLabel(view: VarsView): string {
  return `columns ${view.offset + 1}–${view.offset + view.shown} of ${view.column_count}`;
}

/** "1,204 of 10,000,000 rows" when a filter or a search holds, "10,000,000 rows" when none does. */
export function rowsLabel(table: FrameTable): string {
  const total = `${table.rows.toLocaleString("en-US")} ${table.rows === 1 ? "row" : "rows"}`;
  const narrowed = table.filters.length > 0 || table.search !== "";
  return narrowed ? `${table.matched.toLocaleString("en-US")} of ${total}` : total;
}

/** The length of each bar of a chart, in percent of the longest. A count above zero always shows. */
export function barShares(counts: readonly number[]): number[] {
  const most = Math.max(0, ...counts);
  return counts.map((count) => (most === 0 || count === 0 ? 0 : Math.max(2, (100 * count) / most)));
}

/** What the viewer does not offer for a variable that is not a frame: one plain line. */
export function notOffered(type: string | undefined): string {
  if (type === "LazyFrame") {
    return "A polars LazyFrame shows its schema only: filtering, sorting or summarising it would run its query. Collect it into a DataFrame to explore it.";
  }
  return "Filters, search and column summaries are for pandas and polars DataFrames and pandas Series.";
}
