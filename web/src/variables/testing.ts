/** Answers of the server for the Variables pane's tests. */

import type { FrameTable, TableColumn } from "../protocol/table";
import type { VarsView } from "../protocol/types";

export function column(name: string, dtype: string, kind: TableColumn["kind"], code: string | null = `'${name}'`): TableColumn {
  return { name, dtype, kind, code };
}

const COLUMNS = [column("name", "object", "text"), column("age", "int64", "number"), column("score", "float64", "number")];

/** Three rows of a pandas frame, not filtered and not sorted. */
export const TABLE: FrameTable = {
  library: "pandas",
  series: false,
  rows: 3,
  matched: 3,
  first: 0,
  columns: COLUMNS,
  described: COLUMNS,
  index_name: "id",
  index: ["r0", "r1", "r2"],
  cells: [
    ["Ann", 31, 1.5],
    ["Bob", 25, "nan"],
    [null, 44, 2],
  ],
  sort: null,
  descending: false,
  filters: [],
  search: "",
  problem: null,
  note: null,
};

export function drawing(extra: Partial<VarsView> = {}): VarsView {
  return {
    t: "vars.view",
    id: 1,
    name: "df",
    text: "",
    error: null,
    page: 0,
    pages: 1,
    offset: 0,
    shown: 0,
    column_count: 0,
    table: null,
    ...extra,
  };
}
