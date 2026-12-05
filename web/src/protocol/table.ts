/**
 * The frame viewer's part of the WebSocket protocol. Mirrors server/src/quire/table_protocol.py by hand:
 * change both together.
 *
 * A pandas or polars frame comes to the page as a grid of cells, not as drawn text: the page filters it,
 * sorts it by a click on a column, and asks for a summary of one column. The kernel does the work.
 */

/** A cell as the kernel sends it: a number, a boolean, null, or a short text (a date, a missing value
 * such as "nan" or "NaT", a value of any other type). */
export type TableCell = number | string | boolean | null;

export type ColumnKind = "number" | "text" | "date" | "bool" | "other";

export type FilterOp = "contains" | "starts_with" | "eq" | "ne" | "lt" | "le" | "gt" | "ge" | "between" | "missing" | "present";

/** One condition on one column. `value` is text as the user typed it: the kernel reads it as the
 * column's kind. `value2` is the upper end of `between`. */
export interface ColumnFilter {
  column: string;
  op: FilterOp;
  value: string;
  value2: string;
}

export interface TableColumn {
  name: string;
  dtype: string;
  kind: ColumnKind;
  /** The column's label as Python code, for "copy as code". Null: it has none. */
  code: string | null;
}

/** One page of a frame, filtered and sorted, with a window of its columns. The page, the pages, the
 * first column on show and the column count are in the `vars.view` that carries it. */
export interface FrameTable {
  library: "pandas" | "polars";
  /** A pandas Series, shown as a frame of one column. */
  series: boolean;
  /** Rows in the frame. */
  rows: number;
  /** Rows that pass the filter and the search. */
  matched: number;
  /** The position of the page's first row among the matched rows. */
  first: number;
  /** The window of columns on show. */
  columns: TableColumn[];
  /** The first 500 columns: for the filter, sort and summary controls. */
  described: TableColumn[];
  index_name: string | null;
  /** The label of each row (a polars frame: its position). */
  index: TableCell[];
  /** By row, then by column of the window. */
  cells: TableCell[][];
  sort: string | null;
  descending: boolean;
  /** As asked: the page goes on from them. */
  filters: ColumnFilter[];
  search: string;
  /** Why no rows are shown: a value that is not a number, the time ran out. */
  problem: string | null;
  /** Something to know about the rows that are shown. */
  note: string | null;
}

/** Summarise one column of a frame, on the rows that pass the filter. The answer is a `vars.summary`,
 * to this page only. */
export interface VarsSummaryRequest {
  t: "vars.summary";
  /** The page's number for this request: echoed in the answer. */
  id: number;
  name: string;
  column: string;
  filters: ColumnFilter[];
  search: string;
}

export interface SummaryBar {
  low: TableCell;
  high: TableCell;
  count: number;
}

export interface TopValue {
  value: TableCell;
  count: number;
}

/** What the kernel computed in the time it had. A part it did not compute is null or empty, and
 * `note` says why. */
export interface ColumnSummary {
  column: string;
  dtype: string;
  kind: ColumnKind;
  /** Rows summarised: those that pass the filter. */
  rows: number;
  missing: number | null;
  distinct: number | null;
  min: TableCell;
  max: TableCell;
  mean: TableCell;
  q25: TableCell;
  q50: TableCell;
  q75: TableCell;
  /** The most frequent values of text, categories and booleans. */
  top: TopValue[];
  /** Numbers only. */
  histogram: SummaryBar[];
  note: string | null;
}

export interface VarsSummary {
  t: "vars.summary";
  /** Of the request this answers. */
  id: number;
  name: string;
  column: string;
  summary: ColumnSummary | null;
  /** One line in place of the summary: the kernel is busy, the time ran out. */
  error: string | null;
}
