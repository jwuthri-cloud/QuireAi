/** The frame viewer's pure logic: building a filter, the code it copies, and how cells and charts read. */

import { describe, expect, it } from "vitest";
import type { ColumnFilter, FrameTable } from "../protocol/table";
import { copyAsCode, pyString, timeZone } from "./code";
import { OPERATIONS, draftFor, opLabel, readiness, readyFilters, sameFilters, valuesOf, withColumn } from "./filters";
import { TABLE, column } from "./testing";
import { barShares, cellText, notOffered, rowsLabel } from "./view";

const AGE = column("age", "int64", "number");
const CITY = column("city", "object", "text");
const WHEN = column("when", "datetime64[ns]", "date");
const DAY = column("day", "Date", "date", "'day'");
const OK = column("ok", "bool", "bool");
const TAGS = column("tags", "object", "other");
const COLUMNS = [AGE, CITY, WHEN, DAY, OK, TAGS];

function condition(columnName: string, op: ColumnFilter["op"], value = "", value2 = ""): ColumnFilter {
  return { column: columnName, op, value, value2 };
}

describe("building a filter", () => {
  it("offers the conditions that fit each kind of column, and names them for it", () => {
    expect(OPERATIONS.text).toEqual(["contains", "starts_with", "eq", "ne", "missing", "present"]);
    expect(OPERATIONS.other).toEqual(["missing", "present"]);
    expect(opLabel("eq", "text")).toBe("equals");
    expect(opLabel("eq", "number")).toBe("=");
    expect(opLabel("le", "date")).toBe("≤");
    expect(opLabel("present", "other")).toBe("is not missing");
    expect([valuesOf("missing"), valuesOf("gt"), valuesOf("between")]).toEqual([0, 1, 2]);
  });

  it("starts a condition with what its column offers first, and keeps the operation on another column when it can", () => {
    expect(draftFor(CITY)).toEqual(condition("city", "contains"));
    expect(draftFor(AGE)).toEqual(condition("age", "ge"));
    expect(draftFor(OK)).toEqual(condition("ok", "eq", "true"));
    expect(draftFor(TAGS)).toEqual(condition("tags", "missing"));
    expect(withColumn(condition("age", "lt", "3"), WHEN)).toEqual(condition("when", "lt", "3"));
    expect(withColumn(condition("age", "lt", "3"), CITY)).toEqual(condition("city", "contains"));
    expect(withColumn(condition("city", "eq", "x"), OK)).toEqual(condition("ok", "eq", "true"));
  });

  it("sends only the conditions that are complete and well written, and says what is wrong with the others", () => {
    expect(readiness(condition("age", "gt", ""), COLUMNS)).toEqual({ ready: false, problem: null }); // not typed yet
    expect(readiness(condition("age", "gt", "3e2"), COLUMNS)).toEqual({ ready: true });
    expect(readiness(condition("age", "gt", "-.5"), COLUMNS)).toEqual({ ready: true });
    expect(readiness(condition("age", "gt", "abc"), COLUMNS)).toEqual({ ready: false, problem: "“abc” is not a number." });
    expect(readiness(condition("age", "gt", "1_000"), COLUMNS)).toMatchObject({ ready: false }); // the kernel reads plain numbers
    expect(readiness(condition("age", "between", "1", ""), COLUMNS)).toEqual({ ready: false, problem: null });
    expect(readiness(condition("when", "ge", "2024-01-31 14:30"), COLUMNS)).toEqual({ ready: true });
    expect(readiness(condition("when", "ge", "31/01/2024"), COLUMNS)).toMatchObject({ ready: false, problem: expect.stringContaining("2024-01-31") });
    expect(readiness(condition("day", "ge", "2024-01-31 14:30"), COLUMNS)).toEqual({ ready: false, problem: "Write the date as 2024-01-31." });
    expect(readiness(condition("city", "contains", "it's \"x\""), COLUMNS)).toEqual({ ready: true });
    expect(readiness(condition("tags", "missing"), COLUMNS)).toEqual({ ready: true });
    expect(readiness(condition("tags", "contains", "x"), COLUMNS)).toEqual({ ready: false, problem: "Choose a condition." });
    expect(readiness(condition("gone", "missing"), COLUMNS)).toMatchObject({ ready: false, problem: expect.stringContaining("gone") });

    const drafts = [condition("age", "gt", " 30 "), condition("city", "contains", " Par"), condition("age", "lt", ""), condition("ok", "missing", "true", "x")];
    expect(readyFilters(drafts, COLUMNS)).toEqual([condition("age", "gt", "30"), condition("city", "contains", " Par"), condition("ok", "missing")]);
    expect(sameFilters(readyFilters(drafts, COLUMNS), readyFilters([...drafts], COLUMNS))).toBe(true);
    expect(sameFilters([condition("age", "gt", "1")], [condition("age", "gt", "2")])).toBe(false);
  });
});

function table(extra: Partial<FrameTable>): FrameTable {
  return { ...TABLE, columns: COLUMNS, described: COLUMNS, ...extra };
}

function code(name: string, extra: Partial<FrameTable>): string {
  const made = copyAsCode(name, table(extra));
  if ("problem" in made) throw new Error(made.problem);
  return made.code;
}

describe("copy as code", () => {
  it("writes any text as a Python string literal", () => {
    expect(pyString("Par")).toBe("'Par'");
    expect(pyString("it's")).toBe(`"it's"`);
    expect(pyString(`it's "x"`)).toBe(`'it\\'s "x"'`);
    expect(pyString("a\\b\nc\td\u0000 ")).toBe("'a\\\\b\\nc\\td\\x00\\u2028'");
    expect(pyString("café 東京")).toBe("'café 東京'");
  });

  it("reads the time zone of a column of dates from its dtype", () => {
    expect(timeZone("datetime64[ns, Europe/Paris]")).toBe("Europe/Paris");
    expect(timeZone("Datetime(time_unit='us', time_zone='UTC')")).toBe("UTC");
    expect(timeZone("datetime64[ns]")).toBeNull();
  });

  it("writes a pandas filter and order as the kernel computes them", () => {
    expect(code("df", {})).toBe("df");
    const filters = [condition("age", "gt", "30"), condition("city", "contains", "Par")];
    expect(code("df", { filters, sort: "age" })).toBe(
      "df[(df['age'] > 30) & (df['city'].astype('string').str.contains('Par', regex=False, na=False))].sort_values('age')",
    );
    expect(code("df", { filters: [condition("age", "between", "1", "2.5")], sort: "city", descending: true })).toBe(
      "df[df['age'].between(1, 2.5)].sort_values('city', ascending=False)",
    );
    const text = column("name", "str", "text");
    expect(code("df", { described: [text], filters: [condition("name", "starts_with", "O'N")] })).toBe(
      `df[df['name'].str.startswith("O'N", na=False)]`,
    );
    expect(code("df", { filters: [condition("city", "eq", 'say "hi"'), condition("tags", "missing"), condition("ok", "eq", "false")] })).toBe(
      `df[(df['city'] == 'say "hi"') & (df['tags'].isna()) & (df['ok'] == False)]`,
    );
    expect(code("df", { filters: [condition("when", "lt", "2024-01-31")] })).toBe("df[df['when'] < pd.Timestamp('2024-01-31')]");
    const zoned = column("when", "datetime64[ns, UTC]", "date");
    expect(code("df", { described: [zoned], filters: [condition("when", "ge", "2024-01-31 14:30")] })).toBe(
      "df[df['when'] >= pd.Timestamp('2024-01-31 14:30', tz='UTC')]",
    );
    expect(code("df", { search: "Par" })).toBe(
      "df[df.apply(lambda column: column.astype('string').str.contains('Par', case=False, regex=False, na=False)).any(axis=1)]",
    );
  });

  it("uses the label of a column as the kernel wrote it, quotes and spaces included", () => {
    const odd = column(`my "col" 'x'`, "float64", "number", `'my "col" \\'x\\''`);
    const numbered = column("0", "int64", "number", "0");
    expect(code("df", { described: [odd, numbered], filters: [condition(odd.name, "missing")], sort: "0" })).toBe(
      `df[df['my "col" \\'x\\''].isna()].sort_values(0)`,
    );
    const unnamed = column("<object>", "int64", "number", null);
    expect(copyAsCode("df", table({ described: [unnamed], filters: [condition("<object>", "present")] }))).toEqual({
      problem: "The column “<object>” cannot be written as code.",
    });
  });

  it("writes a filter of a pandas Series on the Series itself", () => {
    const values = column("n", "int64", "number");
    expect(code("s", { series: true, described: [values], filters: [condition("n", "gt", "3")], sort: "n", descending: true })).toBe(
      "s[s > 3].sort_values(ascending=False)",
    );
    expect(code("s", { series: true, described: [values], search: "x" })).toBe("s[s.astype('string').str.contains('x', case=False, regex=False, na=False)]");
  });

  it("writes a polars filter and order as the kernel computes them", () => {
    const name = column("name", "String", "text");
    const age = column("age", "Int64", "number");
    const when = column("when", "Datetime(time_unit='us', time_zone='Europe/Paris')", "date");
    const day = column("day", "Date", "date");
    const tags = column("tags", "List(Int64)", "other");
    const polars = { library: "polars" as const, described: [name, age, when, day] };
    expect(code("pf", { ...polars, filters: [condition("age", "gt", "30"), condition("name", "contains", "Par")], sort: "age", descending: true })).toBe(
      "pf.filter(pl.col('age') > 30, pl.col('name').str.contains('Par', literal=True)).sort('age', descending=True, nulls_last=True)",
    );
    expect(code("pf", { ...polars, filters: [condition("age", "starts_with", "4"), condition("day", "between", "2024-01-01", "2024-02-01")] })).toBe(
      "pf.filter(pl.col('age').cast(pl.String).str.starts_with('4'), pl.col('day').is_between(pl.lit('2024-01-01').str.to_date(), pl.lit('2024-02-01').str.to_date()))",
    );
    expect(code("pf", { ...polars, filters: [condition("when", "lt", "2024-01-31"), condition("name", "missing")] })).toBe(
      "pf.filter(pl.col('when') < pl.lit('2024-01-31').str.to_datetime(time_zone='Europe/Paris'), pl.col('name').is_null())",
    );
    expect(code("pf", { ...polars, search: "PAR" })).toBe(
      "pf.filter(pl.any_horizontal(pl.all().cast(pl.String).str.to_lowercase().str.contains('par', literal=True)))",
    );
    expect(code("pf", { ...polars, described: [name, tags], search: "x" })).toBe(
      "pf.filter(pl.any_horizontal(pl.col('name').cast(pl.String).str.to_lowercase().str.contains('x', literal=True)))",
    );
  });
});

describe("what the grid shows", () => {
  it("writes cells as pandas does, and knows a value that is not there", () => {
    expect(cellText(null, "object")).toEqual({ text: "None", missing: true });
    expect(cellText("NaT", "datetime64[ns]")).toEqual({ text: "NaT", missing: true });
    expect(cellText("<NA>", "Int64")).toEqual({ text: "<NA>", missing: true });
    expect(cellText(3, "float64")).toEqual({ text: "3.0", missing: false });
    expect(cellText(3, "int64")).toEqual({ text: "3", missing: false });
    expect(cellText(1 / 3, "float64")).toEqual({ text: "0.33333333", missing: false });
    expect(cellText(true, "bool")).toEqual({ text: "True", missing: false });
    expect(cellText("Paris", "object")).toEqual({ text: "Paris", missing: false });
  });

  it("says how many rows pass the filter, out of how many", () => {
    expect(rowsLabel({ ...TABLE, rows: 10_000_000, matched: 10_000_000 })).toBe("10,000,000 rows");
    expect(rowsLabel({ ...TABLE, rows: 1, matched: 1 })).toBe("1 row");
    expect(rowsLabel({ ...TABLE, rows: 10_000_000, matched: 1204, search: "x" })).toBe("1,204 of 10,000,000 rows");
    expect(rowsLabel({ ...TABLE, matched: 0, filters: [condition("age", "missing")] })).toBe("0 of 3 rows");
  });

  it("draws the bars of a chart in proportion, and a small count still shows", () => {
    expect(barShares([0, 5, 10])).toEqual([0, 50, 100]);
    expect(barShares([1, 1000])).toEqual([2, 100]);
    expect(barShares([0, 0])).toEqual([0, 0]);
    expect(barShares([])).toEqual([]);
  });

  it("says what is not offered for a value that is not a frame", () => {
    expect(notOffered("LazyFrame")).toContain("schema only");
    expect(notOffered("ndarray")).toContain("pandas and polars DataFrames");
  });
});
