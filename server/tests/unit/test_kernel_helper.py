import json
import types
from pathlib import Path

from quire.kernel import kernel_helper as helper


class Explosive:
    """Stands for a lazy or remote object: looking at it must not call repr() or len()."""

    def __repr__(self):
        raise AssertionError("repr() was called on an unknown object")

    def __len__(self):
        raise AssertionError("len() was called on an unknown object")


def total(values, scale=1.0):
    """Adds values."""
    return sum(values) * scale


def namespace():
    return {
        "n": 42,
        "name": "x" * 500,
        "items": list(range(1000)),
        "config": {"lr": 3e-4, "steps": 1000},
        "thing": Explosive(),
        "total": total,
        "Explosive": Explosive,
        "json": json,
        "_private": 1,
        "In": [],
        "get_ipython": lambda: None,
    }


def by_name(ns=None):
    listed = json.loads(helper.variables(ns or namespace()))
    return {entry["name"]: entry for entry in listed["variables"]}, listed["modules"]


def test_variables_lists_user_names_only():
    variables, modules = by_name()
    assert sorted(variables) == ["Explosive", "config", "items", "n", "name", "thing", "total"]
    assert modules == ["json"]


def test_summaries_are_short_and_typed():
    variables, _ = by_name()
    assert variables["n"] == {
        "name": "n",
        "kind": "value",
        "type": "int",
        "module": "builtins",
        "shape": None,
        "summary": "42",
    }
    assert variables["items"]["shape"] == "1000"
    assert len(variables["items"]["summary"]) < 40
    assert len(variables["name"]["summary"]) < 70
    assert variables["total"]["kind"] == "function"
    assert variables["total"]["summary"] == "def total(values, scale=1.0)"
    assert variables["Explosive"]["kind"] == "class"


def test_unknown_objects_are_never_repr_ed_or_measured():
    variables, _ = by_name()
    assert variables["thing"]["type"] == "Explosive"
    assert variables["thing"]["shape"] is None and variables["thing"]["summary"] == ""
    detail = json.loads(helper.inspect("thing", namespace=namespace()))
    assert detail["type"] == "Explosive" and "attributes" in detail


def test_fingerprints_change_on_rebind_not_on_mutation():
    ns = namespace()
    before = json.loads(helper.fingerprints(ns))
    ns["config"]["lr"] = 1.0  # in-place mutation: same object
    assert json.loads(helper.fingerprints(ns))["config"] == before["config"]
    ns["config"] = {"lr": 1.0, "steps": 1000}  # rebound: new object
    after = json.loads(helper.fingerprints(ns))
    assert after["config"] != before["config"]
    assert after["n"] == before["n"]
    assert "_private" not in after and "json" not in after


def test_inspect_details():
    ns = namespace()
    assert json.loads(helper.inspect("missing", namespace=ns)) == {"error": "no variable named 'missing'"}
    assert json.loads(helper.inspect("config", namespace=ns))["keys"] == [
        {"key": "lr", "type": "float"},
        {"key": "steps", "type": "int"},
    ]
    function = json.loads(helper.inspect("total", namespace=ns))
    assert function["doc"] == "Adds values." and "return sum(values) * scale" in function["source"]
    assert len(json.loads(helper.inspect("name", namespace=ns))["text"]) == 500
    assert json.loads(helper.inspect("items", rows=2, namespace=ns))["first"] == ["0", "1", "2", "3"]


def test_helper_source_is_self_contained():
    """The file is exec'd inside the user's kernel: it loads with the standard library alone."""
    module = types.ModuleType("probe")
    exec(compile(Path(helper.__file__).read_text(), "probe", "exec"), module.__dict__)
    assert json.loads(module.variables({"a": 1}))["variables"][0]["name"] == "a"
