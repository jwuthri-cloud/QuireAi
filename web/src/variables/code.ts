/**
 * "Copy as code": the pandas or polars expression that selects and orders the rows the viewer shows, to
 * paste in a cell. Pure: built from the table the kernel sent. The text goes to the clipboard only, never
 * to the kernel. Each condition is written the way the kernel computes it
 * (server/src/quire/kernel/table_helper.py), so the code selects the same rows.
 */

import type { ColumnFilter, FrameTable, TableColumn } from "../protocol/table";
import { isDay } from "./filters";

/** A Python string literal for `text`: quoted and escaped as `repr()` would, so any text is safe in it. */
export function pyString(text: string): string {
  const quote = text.includes("'") && !text.includes('"') ? '"' : "'";
  let out = "";
  for (const char of text) {
    const code = char.codePointAt(0)!;
    if (char === "\\") out += "\\\\";
    else if (char === quote) out += `\\${quote}`;
    else if (char === "\n") out += "\\n";
    else if (char === "\r") out += "\\r";
    else if (char === "\t") out += "\\t";
    else if (code < 0x20 || (code >= 0x7f && code <= 0xa0)) out += `\\x${code.toString(16).padStart(2, "0")}`;
    else if (code === 0x2028 || code === 0x2029 || (code >= 0xd800 && code <= 0xdfff)) out += `\\u${code.toString(16).padStart(4, "0")}`;
    else out += char;
  }
  return quote + out + quote;
}

/** The time zone of a column of dates, from its dtype: "datetime64[ns, UTC]" (pandas) or
 * "Datetime(time_unit='us', time_zone='Europe/Paris')" (polars). */
export function timeZone(dtype: string): string | null {
  return /^datetime64\[\w+, (.+)\]$/.exec(dtype)?.[1] ?? /time_zone='([^']+)'/.exec(dtype)?.[1] ?? null;
}

type Library = FrameTable["library"];

function value(library: Library, column: TableColumn, text: string): string {
  switch (column.kind) {
    case "number":
      return text; // checked as a Python number before it was sent
    case "bool":
      return text === "true" ? "True" : "False";
    case "date": {
      const zone = timeZone(column.dtype);
      if (library === "pandas") return `pd.Timestamp(${pyString(text)}${zone === null ? "" : `, tz=${pyString(zone)}`})`;
      if (isDay(column)) return `pl.lit(${pyString(text)}).str.to_date()`;
      return `pl.lit(${pyString(text)}).str.to_datetime(${zone === null ? "" : `time_zone=${pyString(zone)}`})`;
    }
    default:
      return pyString(text);
  }
}

const SIGNS = { eq: "==", ne: "!=", lt: "<", le: "<=", gt: ">", ge: ">=" } as const;

function pandasCondition(target: string, column: TableColumn, filter: ColumnFilter): string {
  const asText = column.dtype.startsWith("str") ? target : `${target}.astype('string')`;
  switch (filter.op) {
    case "missing":
      return `${target}.isna()`;
    case "present":
      return `${target}.notna()`;
    case "contains":
      return `${asText}.str.contains(${pyString(filter.value)}, regex=False, na=False)`;
    case "starts_with":
      return `${asText}.str.startswith(${pyString(filter.value)}, na=False)`;
    case "between":
      return `${target}.between(${value("pandas", column, filter.value)}, ${value("pandas", column, filter.value2)})`;
    default:
      return `${target} ${SIGNS[filter.op]} ${value("pandas", column, filter.value)}`;
  }
}

function polarsCondition(target: string, column: TableColumn, filter: ColumnFilter): string {
  const asText = column.dtype === "String" ? target : `${target}.cast(pl.String)`;
  switch (filter.op) {
    case "missing":
      return `${target}.is_null()`;
    case "present":
      return `${target}.is_not_null()`;
    case "contains":
      return `${asText}.str.contains(${pyString(filter.value)}, literal=True)`;
    case "starts_with":
      return `${asText}.str.starts_with(${pyString(filter.value)})`;
    case "between":
      return `${target}.is_between(${value("polars", column, filter.value)}, ${value("polars", column, filter.value2)})`;
    default:
      return `${target} ${SIGNS[filter.op]} ${value("polars", column, filter.value)}`;
  }
}

export type CopiedCode = { code: string } | { problem: string };

/**
 * The code for the table's filter, search and order, on the variable `name`. pandas is written as `pd`
 * and polars as `pl`, as they are usually imported. A problem: a column whose label has no Python
 * literal (an object of another type), or that the table does not describe.
 */
export function copyAsCode(name: string, table: FrameTable): CopiedCode {
  const column = (named: string) => table.described.find((entry) => entry.name === named);
  const parts: string[] = [];
  for (const filter of table.filters) {
    const found = column(filter.column);
    if (found === undefined || found.code === null) return { problem: `The column “${filter.column}” cannot be written as code.` };
    if (table.library === "pandas") parts.push(pandasCondition(table.series ? name : `${name}[${found.code}]`, found, filter));
    else parts.push(polarsCondition(`pl.col(${found.code})`, found, filter));
  }
  const search = table.search;
  if (search !== "" && table.library === "pandas") {
    const contains = `.astype('string').str.contains(${pyString(search)}, case=False, regex=False, na=False)`;
    parts.push(table.series ? `${name}${contains}` : `${name}.apply(lambda column: column${contains}).any(axis=1)`);
  } else if (search !== "") {
    // The kernel searches the columns that can be written as text: those of a known kind.
    const searched = table.described.filter((entry) => entry.kind !== "other");
    const columns = searched.length === table.described.length ? "pl.all()" : `pl.col(${searched.map((entry) => entry.code ?? pyString(entry.name)).join(", ")})`;
    parts.push(`pl.any_horizontal(${columns}.cast(pl.String).str.to_lowercase().str.contains(${pyString(search.toLowerCase())}, literal=True))`);
  }

  let code = name;
  if (parts.length > 0 && table.library === "pandas") {
    code += parts.length === 1 ? `[${parts[0]}]` : `[${parts.map((part) => `(${part})`).join(" & ")}]`;
  } else if (parts.length > 0) {
    code += `.filter(${parts.join(", ")})`;
  }
  if (table.sort !== null) {
    const sorted = column(table.sort);
    if (sorted === undefined || sorted.code === null) return { problem: `The column “${table.sort}” cannot be written as code.` };
    if (table.library === "pandas") {
      const by = table.series ? [] : [sorted.code];
      code += `.sort_values(${[...by, ...(table.descending ? ["ascending=False"] : [])].join(", ")})`;
    } else {
      code += `.sort(${sorted.code}${table.descending ? ", descending=True" : ""}, nulls_last=True)`;
    }
  }
  return { code };
}
