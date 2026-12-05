"""The frame viewer's work in the kernel (quire.kernel.table_helper) on real pandas and polars frames.

Each library's tests skip when it is not installed. The rows the viewer shows are checked against the
code the page copies for the same filter (web/src/variables/code.ts writes that code): evaluated here,
it must select the same rows in the same order.
"""

import json
import types
from pathlib import Path

import pytest

from quire.kernel import kernel_helper as helper
from quire.kernel import table_helper as table


def request(**asked):
    base = {"page": 0, "size": 50, "offset": 0, "sort": None, "descending": False}
    return {**base, "filters": [], "search": "", "seconds": 5, **asked}


def condition(column, op, value="", value2=""):
    return {"column": column, "op": op, "value": value, "value2": value2}


def summary(value, column, *filters, search="", seconds=5):
    return table.summary(
        value, {"column": column, "filters": list(filters), "search": search, "seconds": seconds}
    )


def test_the_source_loads_with_the_standard_library_alone():
    """The file is exec'd inside the user's kernel, next to the helper."""
    module = types.ModuleType("probe")
    exec(compile(Path(table.__file__).read_text(), "probe", "exec"), module.__dict__)
    assert module.OPERATIONS["bool"] == ("eq", "ne", "missing", "present")


def test_a_label_is_written_as_code_only_when_it_has_a_short_literal():
    assert table._code("city") == "'city'"
    assert table._code('it\'s "x"') == repr('it\'s "x"')
    assert table._code(0) == "0" and table._code(("a", 1)) == "('a', 1)"
    assert table._code(object()) is None and table._code("x" * 2000) is None


def test_values_are_read_as_the_column_reads_them():
    assert table._number(" 30 ") == 30 and table._number("-2.5e3") == -2500.0
    with pytest.raises(table.Problem, match="'abc' is not a number."):
        table._number("abc")
    with pytest.raises(table.Problem, match="is not true or false"):
        table._flag("yes")
    with pytest.raises(table.Problem, match="write it as 2024-01-31 or 2024-01-31 14:30"):
        table._iso("31/01/2024", date_only=False)
    with pytest.raises(table.Problem, match="write it as 2024-01-31."):
        table._iso("2024-01-31 14:30", date_only=True)


def test_cells_are_safe_to_send_as_json():
    assert [table._cell(value) for value in (None, True, 3, 2.5, float("nan"), float("-inf"))] == [
        None,
        True,
        3,
        2.5,
        "nan",
        "-inf",
    ]
    assert table._cell(2**60) == str(2**60)  # a JavaScript number would round it
    assert table._cell("x" * 500) == "x" * 199 + "…"
    json.dumps([table._cell(value) for value in ({"a": 1}, [1, 2], b"raw")])


# ---------------------------------------------------------------- pandas


@pytest.fixture
def pd():
    return pytest.importorskip("pandas")


@pytest.fixture
def people(pd):
    return pd.DataFrame(
        {
            "name": ["Ann", "Bob", None, "Paris O'Neil", 'say "hi"', "Zoé"],
            "age": [31, 25, None, 44, 30, 52],
            "city": pd.Categorical(["Paris", "Lyon", "Paris", None, "Nice", "Paris"]),
            "when": pd.to_datetime(
                ["2024-01-01", "2024-02-01", None, "2024-03-01", "2023-12-31", "2024-01-15"]
            ),
            "mixed": [1, "1", 2.5, None, [1, 2], "x"],
            "my col 'x'": [1.5, float("nan"), float("inf"), -2.0, 0.0, 3.0],
        },
        index=pd.Index([f"r{at}" for at in range(6)], name="id"),
    )


def rows(page):
    return page["index"]


def test_a_pandas_frame_comes_as_cells_with_its_columns_described(people):
    page = table.page(people, request())
    assert (page["view"], page["library"], page["series"]) == ("table", "pandas", False)
    assert (page["rows"], page["matched"], page["column_count"], page["pages"]) == (6, 6, 6, 1)
    assert [(c["name"], c["kind"]) for c in page["described"]] == [
        ("name", "text"),
        ("age", "number"),
        ("city", "text"),
        ("when", "date"),
        ("mixed", "text"),
        ("my col 'x'", "number"),
    ]
    assert page["described"][5]["code"] == repr("my col 'x'") and page["columns"] == page["described"]
    assert page["index_name"] == "id" and rows(page) == [f"r{at}" for at in range(6)]
    assert page["cells"][1] == ["Bob", 25.0, "Lyon", "2024-02-01 00:00:00", "1", "nan"]
    assert page["cells"][2][3] == "NaT" and page["cells"][3][4] is None and page["cells"][4][4] == "[1, 2]"
    json.dumps(page)


def test_conditions_on_numbers_text_categories_dates_and_missing_values(people):
    def kept(*filters, **asked):
        return rows(table.page(people, request(filters=list(filters), **asked)))

    assert kept(condition("age", "gt", "28")) == [
        "r0",
        "r3",
        "r4",
        "r5",
    ]  # a missing age passes no comparison
    assert kept(condition("age", "between", "25", "31")) == ["r0", "r1", "r4"]
    assert kept(condition("age", "ne", "31")) == ["r1", "r2", "r3", "r4", "r5"]  # as `!=` does in pandas
    assert kept(condition("name", "contains", "'")) == ["r3"]
    assert kept(condition("name", "contains", '"hi"')) == ["r4"]
    assert kept(condition("name", "starts_with", "Pa")) == ["r3"]
    assert kept(condition("name", "contains", "ann")) == []  # conditions mind the case; the search does not
    assert kept(condition("city", "eq", "Paris")) == ["r0", "r2", "r5"]
    assert kept(condition("city", "contains", "ar"), condition("age", "present")) == ["r0", "r5"]
    assert kept(condition("when", "between", "2024-01-01", "2024-01-31")) == ["r0", "r5"]
    assert kept(condition("when", "lt", "2024-01-01 00:00")) == ["r4"]
    assert kept(condition("when", "missing")) == ["r2"]
    assert kept(condition("mixed", "contains", "1")) == ["r0", "r1", "r4"]  # each value read as its text
    assert kept(condition("my col 'x'", "ge", "1.5")) == ["r0", "r2", "r5"]
    assert kept(condition("age", "gt", "100")) == []


def test_the_search_finds_text_in_any_column_in_any_case(people):
    assert rows(table.page(people, request(search="PARIS"))) == ["r0", "r2", "r3", "r5"]
    assert rows(table.page(people, request(search="zoé"))) == ["r5"]
    found = table.page(people, request(search="2024-03"))
    assert rows(found) == ["r3"] and found["matched"] == 1
    assert rows(table.page(people, request(search="Par", filters=[condition("age", "lt", "40")]))) == ["r0"]


def test_a_filtered_frame_is_sorted_and_paged_by_its_matched_rows(people):
    page = table.page(people, request(filters=[condition("age", "present")], sort="age", descending=True))
    assert rows(page) == ["r5", "r3", "r0", "r4", "r1"] and page["sort"] == "age"
    second = table.page(people, request(filters=[condition("age", "present")], sort="age", size=2, page=1))
    assert (rows(second), second["first"], second["pages"], second["matched"]) == (["r0", "r3"], 2, 3, 5)
    last = table.page(people, request(search="Paris", size=3, page=9))  # past the end: the last page
    assert (last["page"], rows(last)) == (1, ["r5"])
    missing_last = table.page(people, request(sort="age"))
    assert rows(missing_last)[-1] == "r2"


def test_a_problem_shows_no_rows_and_says_why(people):
    def problem(*filters, **asked):
        page = table.page(people, request(filters=list(filters), **asked))
        assert (page["matched"], page["cells"], page["index"]) == (0, [], [])
        return page["problem"]

    assert problem(condition("age", "gt", "abc")) == "'abc' is not a number."
    assert problem(condition("when", "gt", "yesterday")).startswith("'yesterday' is not a date")
    assert (
        problem(condition("gone", "missing"))
        == "There is no column named 'gone' among the first 500 columns."
    )
    assert problem(condition("name", "gt", "x")) == "The column 'name' (text) has no condition 'gt'."
    unordered = table.page(people, request(sort="mixed"))
    assert unordered["sort"] is None and unordered["note"].startswith("Not sorted by mixed: TypeError")
    assert rows(unordered) == [f"r{at}" for at in range(6)]


def test_an_empty_result_and_an_empty_frame(pd, people):
    none = table.page(people, request(search="no such text"))
    assert (none["matched"], none["pages"], none["cells"], none["problem"]) == (0, 1, [], None)
    empty = table.page(pd.DataFrame({"a": []}), request(filters=[condition("a", "missing")]))
    assert (empty["rows"], empty["matched"], empty["cells"]) == (0, 0, [])


def test_the_users_frame_is_never_changed(people):
    before = people.copy(deep=True)
    table.page(people, request(filters=[condition("city", "contains", "a")], search="x", sort="age"))
    summary(people, "age", condition("name", "present"))
    pd = pytest.importorskip("pandas")
    pd.testing.assert_frame_equal(people, before)


def test_a_series_is_a_frame_of_one_column(pd):
    prices = pd.Series([1.5, 0.5, None, 2.5], index=list("abcd"), name="price")
    page = table.page(prices, request(filters=[condition("price", "present")], sort="price"))
    assert (page["series"], page["column_count"], rows(page)) == (True, 1, ["b", "a", "d"])
    assert page["cells"] == [[0.5], [1.5], [2.5]]


def test_a_wide_frame_is_sent_one_window_of_columns_at_a_time(pd):
    wide = pd.DataFrame({f"c{at}": [at] for at in range(600)})
    first = table.page(wide, request())
    assert len(first["columns"]) == 40 and len(first["described"]) == 500 and first["column_count"] == 600
    far = table.page(wide, request(offset=580))
    assert [c["name"] for c in far["columns"]] == [f"c{at}" for at in range(580, 600)] and far["cells"] == [
        list(range(580, 600))
    ]


def test_a_time_zone_is_kept_in_a_comparison(pd):
    moments = pd.DataFrame(
        {"at": pd.to_datetime(["2024-01-01 08:00", "2024-06-01 08:00"]).tz_localize("UTC")}
    )
    page = table.page(moments, request(filters=[condition("at", "gt", "2024-03-01")]))
    assert rows(page) == [1] and page["columns"][0]["dtype"].endswith(", UTC]")  # the unit varies by version


def test_the_time_limit_stops_a_long_filter_and_says_where(pd):
    frame = pd.DataFrame({"a": ["x"] * 1000, "b": ["y"] * 1000})
    page = table.page(frame, request(search="z", seconds=0))
    assert page["problem"] == "The search took more than 0 seconds and was stopped after 1 of 2 columns."
    filtered = table.page(frame, request(filters=[condition("a", "present")], seconds=0))
    assert filtered["problem"] == "The filter took more than 0 seconds and was stopped."


def test_the_copied_code_selects_the_same_rows_in_the_same_order(pd, people):
    """The code is what web/src/variables/code.ts writes for each of these filters (see table.test.ts)."""
    df = people
    cases = [
        (
            request(filters=[condition("age", "gt", "28"), condition("city", "contains", "Par")], sort="age"),
            "df[(df['age'] > 28) & (df['city'].astype('string').str.contains('Par', regex=False, na=False))]"
            ".sort_values('age')",
        ),
        (
            request(filters=[condition("name", "starts_with", "Pa"), condition("when", "missing")]),
            "df[(df['name'].str.startswith('Pa', na=False)) & (df['when'].isna())]",
        ),
        (
            request(
                filters=[condition("when", "between", "2024-01-01", "2024-02-01")],
                sort="when",
                descending=True,
            ),
            "df[df['when'].between(pd.Timestamp('2024-01-01'), pd.Timestamp('2024-02-01'))]"
            ".sort_values('when', ascending=False)",
        ),
        (
            request(search="PAR"),
            "df[df.apply(lambda column: column.astype('string').str.contains('PAR', case=False, regex=False,"
            " na=False)).any(axis=1)]",
        ),
        (request(filters=[condition("my col 'x'", "ge", "0")]), "df[df[\"my col 'x'\"] >= 0]"),
    ]
    for asked, code in cases:
        expected = eval(code, {"df": df, "pd": pd})  # noqa: S307 - the test's own code
        assert rows(table.page(df, asked)) == list(expected.index), code


def test_a_summary_of_numbers_has_statistics_and_a_histogram(people):
    ages = summary(people, "age")
    assert (ages["kind"], ages["rows"], ages["missing"], ages["distinct"]) == ("number", 6, 1, 5)
    assert (ages["min"], ages["max"], ages["mean"], ages["q50"]) == (25.0, 52.0, 36.4, 31.0)
    assert len(ages["histogram"]) == 20 and sum(bar["count"] for bar in ages["histogram"]) == 5
    assert ages["histogram"][0]["low"] == 25.0 and ages["histogram"][-1]["high"] == 52.0
    assert ages["top"] == [] and ages["note"] is None
    floats = summary(people, "my col 'x'")
    assert floats["max"] == "inf" and sum(bar["count"] for bar in floats["histogram"]) == 4  # finite only
    json.dumps(floats)


def test_a_summary_of_text_categories_and_dates(people):
    cities = summary(people, "city")
    assert (cities["kind"], cities["missing"], cities["distinct"]) == ("text", 1, 3)
    assert cities["top"][0] == {"value": "Paris", "count": 3} and cities["histogram"] == []
    nice = summary(people, "city", condition("city", "eq", "Nice"))
    assert nice["top"] == [{"value": "Nice", "count": 1}]  # the categories with no row are left out
    days = summary(people, "when")
    assert (days["min"], days["max"]) == ("2023-12-31 00:00:00", "2024-03-01 00:00:00")
    mixed = summary(people, "mixed")  # a list in the column: it has no distinct count
    assert mixed["distinct"] is None and mixed["note"].startswith("The distinct count failed (TypeError")
    assert len(mixed["top"]) == 5


def test_a_summary_covers_the_filtered_rows_only_and_stops_at_its_time_limit(people):
    paris = summary(people, "age", condition("city", "eq", "Paris"))
    assert (paris["rows"], paris["missing"], paris["min"], paris["max"]) == (3, 1, 31.0, 52.0)
    late = summary(people, "age", seconds=0)
    assert late["missing"] is None and late["histogram"] == []
    assert late["note"] == (
        "Stopped after 0 seconds: the missing count, the distinct count, the statistics and the histogram"
        " were not computed."
    )
    with pytest.raises(table.Problem, match="no column named 'gone'"):
        summary(people, "gone")


def test_the_helper_passes_a_request_as_json_and_never_runs_its_text(monkeypatch, people):
    """Names and values with quotes reach the frame viewer as data, through the helper's JSON request."""
    monkeypatch.setitem(__import__("sys").modules, helper.TABLE_MODULE, table)
    namespace = {"it's": people}
    asked = request(name="it's", filters=[condition("name", "contains", "'); import os; ('")])
    page = json.loads(helper.view(json.dumps(asked), namespace=namespace))
    assert (page["view"], page["matched"], page["problem"]) == ("table", 0, None)
    answer = json.loads(
        helper.summary(
            json.dumps({"name": "it's", "column": "city", "filters": [], "search": "", "seconds": 5}),
            namespace,
        )
    )
    assert answer["summary"]["top"][0] == {"value": "Paris", "count": 3}
    gone = json.loads(
        helper.summary(
            json.dumps({"name": "x", "column": "c", "filters": [], "search": "", "seconds": 5}), {}
        )
    )
    assert gone == {"error": "no variable named 'x'"}
    wrong = {"name": "it's", "column": "nope", "filters": [], "search": "", "seconds": 5}
    assert json.loads(helper.summary(json.dumps(wrong), namespace))["problem"].startswith(
        "There is no column"
    )
    listed = json.loads(helper.summary(json.dumps({**wrong, "name": "items"}), {"items": [1, 2]}))
    assert listed == {"problem": "items is not a pandas or polars DataFrame or a pandas Series."}


# ---------------------------------------------------------------- polars


@pytest.fixture
def pl():
    return pytest.importorskip("polars")


@pytest.fixture
def scores(pl):
    from datetime import date

    return pl.DataFrame(
        {
            "name": ["Ann", "Bob", None, "Paris O'Neil", "Zoé"],
            "age": [31, 25, None, 44, 52],
            "day": [date(2024, 1, 1), date(2024, 2, 1), None, date(2024, 3, 1), date(2024, 1, 15)],
            "ok": [True, False, None, True, False],
            "tags": [[1], [2, 3], None, [], [4]],
        }
    )


def test_a_polars_frame_filters_sorts_and_pages_like_a_pandas_one(scores):
    page = table.page(scores, request())
    assert (page["library"], page["index_name"], rows(page)) == ("polars", None, [0, 1, 2, 3, 4])
    assert [(c["name"], c["kind"]) for c in page["described"]] == [
        ("name", "text"),
        ("age", "number"),
        ("day", "date"),
        ("ok", "bool"),
        ("tags", "other"),
    ]

    def kept(*filters, **asked):
        return rows(table.page(scores, request(filters=list(filters), **asked)))

    assert kept(condition("age", "gt", "28")) == [0, 3, 4]
    assert kept(condition("age", "ne", "31")) == [1, 3, 4]  # a null passes no comparison in polars
    assert kept(condition("name", "contains", "'")) == [3]
    assert kept(condition("day", "between", "2024-01-01", "2024-01-31")) == [0, 4]
    assert kept(condition("ok", "eq", "true")) == [0, 3]
    assert kept(condition("tags", "missing")) == [2]
    assert kept(condition("age", "starts_with", "4")) == [3]
    assert rows(table.page(scores, request(search="PARIS"))) == [3]
    ordered = table.page(scores, request(filters=[condition("age", "present")], sort="age", descending=True))
    assert rows(ordered) == [4, 3, 0, 1] and ordered["cells"][0][0] == "Zoé"
    assert (
        table.page(scores, request(filters=[condition("age", "gt", "x")]))["problem"]
        == "'x' is not a number."
    )


def test_the_copied_polars_code_selects_the_same_rows_in_the_same_order(pl, scores):
    indexed = scores.with_row_index("__row")
    cases = [
        (
            request(filters=[condition("age", "gt", "28"), condition("name", "contains", "a")], sort="age"),
            "pf.filter(pl.col('age') > 28, pl.col('name').str.contains('a', literal=True))"
            ".sort('age', nulls_last=True)",
        ),
        (
            request(
                filters=[condition("day", "between", "2024-01-01", "2024-02-01")], sort="day", descending=True
            ),
            "pf.filter(pl.col('day').is_between(pl.lit('2024-01-01').str.to_date(),"
            " pl.lit('2024-02-01').str.to_date())).sort('day', descending=True, nulls_last=True)",
        ),
        (
            request(search="o"),
            "pf.filter(pl.any_horizontal(pl.col('name', 'age', 'day', 'ok').cast(pl.String)"
            ".str.to_lowercase().str.contains('o', literal=True)))",
        ),
    ]
    for asked, code in cases:
        expected = eval(code, {"pf": indexed, "pl": pl})  # noqa: S307 - the test's own code
        assert rows(table.page(scores, asked)) == expected["__row"].to_list(), code


def test_a_polars_summary(scores):
    ages = summary(scores, "age")
    assert (ages["missing"], ages["distinct"], ages["min"], ages["max"], ages["q50"]) == (1, 4, 25, 52, 37.5)
    assert sum(bar["count"] for bar in ages["histogram"]) == 4
    names = summary(scores, "name", condition("age", "lt", "40"))
    assert names["rows"] == 2 and {entry["value"] for entry in names["top"]} == {"Ann", "Bob"}
    days = summary(scores, "day")
    assert (days["min"], days["max"]) == ("2024-01-01", "2024-03-01")
