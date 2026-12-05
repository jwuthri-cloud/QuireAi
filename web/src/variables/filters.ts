/**
 * The frame viewer's filter, pure: which conditions each kind of column offers, what they are called, and
 * which of the rows the user is still typing are ready to send. The kernel checks them again
 * (server/src/quire/kernel/table_helper.py, OPERATIONS): keep the two lists the same.
 */

import type { ColumnFilter, ColumnKind, FilterOp, TableColumn } from "../protocol/table";

export const OPERATIONS: Readonly<Record<ColumnKind, readonly FilterOp[]>> = {
  text: ["contains", "starts_with", "eq", "ne", "missing", "present"],
  number: ["eq", "ne", "lt", "le", "gt", "ge", "between", "missing", "present"],
  date: ["eq", "ne", "lt", "le", "gt", "ge", "between", "missing", "present"],
  bool: ["eq", "ne", "missing", "present"],
  other: ["missing", "present"],
};

/** What a condition is called in its menu. Text says "equals" where numbers and dates say "=". */
export function opLabel(op: FilterOp, kind: ColumnKind): string {
  const words = kind === "text" || kind === "bool";
  switch (op) {
    case "contains":
      return "contains";
    case "starts_with":
      return "starts with";
    case "eq":
      return words ? "equals" : "=";
    case "ne":
      return words ? "does not equal" : "≠";
    case "lt":
      return "<";
    case "le":
      return "≤";
    case "gt":
      return ">";
    case "ge":
      return "≥";
    case "between":
      return "between";
    case "missing":
      return "is missing";
    case "present":
      return "is not missing";
  }
}

/** How many values a condition takes: none (is missing), one, or two (between). */
export function valuesOf(op: FilterOp): 0 | 1 | 2 {
  if (op === "missing" || op === "present") return 0;
  return op === "between" ? 2 : 1;
}

/** A new condition on a column: the first one its kind offers, with no value yet. */
export function draftFor(column: TableColumn): ColumnFilter {
  const op = column.kind === "number" || column.kind === "date" ? "ge" : OPERATIONS[column.kind][0]!;
  return { column: column.name, op, value: column.kind === "bool" ? "true" : "", value2: "" };
}

/** The same condition on another column: the operation stays when the new column offers it. */
export function withColumn(draft: ColumnFilter, column: TableColumn): ColumnFilter {
  if (!OPERATIONS[column.kind].includes(draft.op)) return draftFor(column);
  const value = column.kind === "bool" && draft.value !== "false" ? "true" : draft.value;
  return { ...draft, column: column.name, value };
}

/** A number as Python writes one: the copied code uses the text as it is. */
const NUMBER = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MOMENT = /^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?)?(Z|[+-]\d{2}:\d{2})?$/;

/** A polars column of dates without a time of day. */
export function isDay(column: TableColumn): boolean {
  return column.dtype === "Date";
}

function valueProblem(value: string, column: TableColumn): string | null {
  if (column.kind === "number" && !NUMBER.test(value.trim())) return `“${value}” is not a number.`;
  if (column.kind === "date") {
    if (isDay(column) && !DAY.test(value.trim())) return `Write the date as 2024-01-31.`;
    if (!MOMENT.test(value.trim())) return `Write the date as 2024-01-31 or 2024-01-31 14:30.`;
  }
  if (column.kind === "bool" && value !== "true" && value !== "false") return "Choose true or false.";
  return null;
}

export type Readiness = { ready: true } | { ready: false; problem: string | null };

/** Whether a condition can be sent: its column is known and its values are complete and well written.
 * A value not yet typed is no problem, only not ready. */
export function readiness(draft: ColumnFilter, columns: readonly TableColumn[]): Readiness {
  const column = columns.find((entry) => entry.name === draft.column);
  if (column === undefined) return { ready: false, problem: `There is no column named “${draft.column}”.` };
  if (!OPERATIONS[column.kind].includes(draft.op)) return { ready: false, problem: "Choose a condition." };
  const values = [draft.value, draft.value2].slice(0, valuesOf(draft.op));
  if (values.some((value) => value === "")) return { ready: false, problem: null };
  for (const value of values) {
    const problem = valueProblem(value, column);
    if (problem !== null) return { ready: false, problem };
  }
  return { ready: true };
}

/** The conditions to send: those that are ready, without the values their operation does not take.
 * Spaces around a number or a date go; text keeps its spaces, they may be what the user looks for. */
export function readyFilters(drafts: readonly ColumnFilter[], columns: readonly TableColumn[]): ColumnFilter[] {
  return drafts
    .filter((draft) => readiness(draft, columns).ready)
    .map((draft) => {
      const count = valuesOf(draft.op);
      const kind = columns.find((entry) => entry.name === draft.column)!.kind;
      const clean = (value: string) => (kind === "number" || kind === "date" ? value.trim() : value);
      return { column: draft.column, op: draft.op, value: count > 0 ? clean(draft.value) : "", value2: count > 1 ? clean(draft.value2) : "" };
    });
}

/** Whether two lists of conditions ask the same thing: the page then asks the kernel nothing new. */
export function sameFilters(one: readonly ColumnFilter[], other: readonly ColumnFilter[]): boolean {
  return JSON.stringify(one) === JSON.stringify(other);
}
