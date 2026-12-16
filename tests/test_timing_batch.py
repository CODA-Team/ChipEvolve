import json

import pytest

from eda_toolkits.openroad.report_adapter import prepare
from eda_toolkits.openroad.timing_batch import batch_commands, parse_batch

PAIR = dict(startpoint="u[1]/Q $x; [exit]", endpoint="v/D", path_type="min")
TARGET = dict(
    PAIR,
    source_clock="a",
    target_clock="b",
    source_clock_edge="rise",
    target_clock_edge="fall",
    group="g",
)
ROW = dict(
    TARGET,
    type="check",
    path_group="g",
    slack=1e-12,
    data_arrival_time=1.8e-12,
    required_time=8e-13,
    source_path=[dict(pin=PAIR[k], arrival=1e-12) for k in ("startpoint", "endpoint")],
)


def test_script_one_load_and_one_exact_report_per_pair(tmp_path):
    plan = prepare(
        dict(
            odb_path="a.odb",
            liberty_paths=["a.lib"],
            report="timing_pairs",
            pairs=[PAIR, dict(PAIR, path_type="max")],
        ),
        tmp_path,
    )
    script = (tmp_path / plan["script_path"]).read_text()
    assert script.count("read_db ") == script.count("read_liberty ") == 1
    assert PAIR["startpoint"] not in script
    assert script.count("-from $from_pin -to $to_pin") == 2
    assert "path_delay max" in script and "path_delay min" in script
    assert plan["report_path"] == "reports/timing_pairs.json"
    for pairs in (
        None,
        [],
        [PAIR] * 257,
        [dict(PAIR, path_type="other")],
        [dict(PAIR, script="x")],
    ):
        with pytest.raises(ValueError):
            batch_commands(pairs, "out")


def test_reason_is_local_and_unknown_is_never_zero():
    entries = [
        None,
        dict(checks=[]),
        dict(checks=[ROW, ROW]),
        dict(checks=[dict(ROW, target_clock_edge="rise")]),
        dict(checks=[ROW]),
    ]
    results = parse_batch(json.dumps(list(enumerate(entries))), [TARGET] * len(entries))
    assert [r.get("reason") for r in results] == [
        "unresolved_pin",
        "no_reported_path",
        "ambiguous_report",
        "different_context",
        None,
    ]
    assert results[-1] == dict(
        json_pointer="/4/1", slack_ps=1, arrival_ps=1.8, required_ps=0.8, point_count=2
    )
    assert all("slack_ps" not in r for r in results[:-1])


def test_reject_malformed_and_misordered():
    for v in ([], [[1, None]], [[False, None]], [[0, {}]], [[0, None], [1, None]]):
        with pytest.raises(ValueError):
            parse_batch(json.dumps(v), [TARGET])
    for patch in (
        dict(slack=True),
        dict(slack=float("inf")),
        dict(slack=None),
        dict(source_path=[]),
        dict(source_path=ROW["source_path"][::-1]),
        dict(required_time="5"),
    ):
        with pytest.raises(ValueError):
            parse_batch(json.dumps([[0, dict(checks=[dict(ROW, **patch)])]]), [TARGET])


def test_constrained_output_is_an_eligible_timing_check():
    row = dict(ROW, type="output_delay")
    raw = json.dumps([[0, dict(checks=[row])]])
    assert parse_batch(raw, [TARGET])[0]["slack_ps"] == 1
    with pytest.raises(ValueError):
        parse_batch(raw.replace("output_delay", "unconstrained"), [TARGET])
