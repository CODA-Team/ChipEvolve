"""User language binds explicit scopes, quantities and exact numeric relations."""

import json
from importlib.metadata import version

import eda_ai_client
import pytest
from eda_ai_client import StageSession, compile_inspection
from eda_ai_client.facts import selectors
from eda_ai_client.facts_cli import main

STAGES = {"place": "a", "global_route": "b", "finish": "c"}


def compile_read(text, **options):
    return compile_inspection(text, STAGES, **options)


@pytest.mark.parametrize(
    "text,fields",
    [
        (
            "全局布线时已保存的 setup 样本中有没有负裕量，并且最高信号扇出至少是五十？",
            "setup_slack_ns<0,max_fanout>=50",
        ),
        (
            "在全局布线阶段，已存样本最差的 hold 裕量是否大于等于 -0.02 纳秒？",
            "hold_slack_ns>=-0.02",
        ),
        (
            "At global_route, does the SIGNAL net with most loads have over 14 loads on more than 3 receiving instances?",
            "max_fanout>14,receiving_instance_count>3",
        ),
        (
            "What are the exact values of the worst stored setup slack and the total net count in the single stage global_route?",
            "setup_slack_ns,net_count",
        ),
        ("How many standard cells at global_route?", "standard_cell_count"),
        ("global_route 实例总数是否至少一百零八？", "instance_count>=108"),
        (
            "global_route setup cell increment > 0 ns and hold wire increment >= 0 ns",
            "setup_cell_increment_ns>0,hold_wire_increment_ns>=0",
        ),
        ("全局布线的网络总数是多少？最高扇出是多少？", "net_count,max_fanout"),
        ("global_route setup slack is negative", "setup_slack_ns<0"),
        (
            "global_route macro count < 1,000 and net count > 100",
            "macro_count<1000,net_count>100",
        ),
    ],
)
def test_bound_terms(text, fields):
    assert compile_read(text) == dict(snapshot="b", task="measure", measures=fields)


def test_baseline_and_current_are_named_and_never_guessed_from_order():
    text = "新增实例数 > 500；更换 master 的实例数 <= 70 是否成立？"
    assert not compile_read(text)
    assert not compile_read(text, current="global_route")
    assert not compile_read(text, baseline="place")
    assert not compile_read(text, current="global_route", baseline="global_route")
    assert not compile_read(text, current="missing", baseline="place")
    assert not compile_read("finish " + text, current="global_route", baseline="place")
    opts = dict(current="global_route", baseline="place")
    assert compile_read(text, **opts) == dict(
        snapshot="a",
        task="measure",
        to="b",
        measures="added_count>500,master_changed_count<=70",
    )
    assert compile_read("标准单元数和网络总数分别是多少？", **opts) == dict(
        snapshot="b", task="measure", measures="standard_cell_count,net_count"
    )
    assert compile_read("finish 最高扇出是否超过三百？", **opts)["snapshot"] == "c"
    assert compile_read(
        "What is the number of matched instances whose master changed during the transition from place to global_route?"
    ) == dict(snapshot="a", task="measure", to="b", measures="master_changed_count")
    assert (
        compile_read("从布局走到全局布线，一个实例也没删且新增超过五百个，对吗？")[
            "measures"
        ]
        == "removed_count=0,added_count>500"
    )
    for bad in (
        dict(current="missing"),
        dict(baseline="place"),
        dict(current="place", baseline="place"),
    ):
        with pytest.raises(ValueError):
            StageSession(object(), STAGES, **bad)


@pytest.mark.parametrize(
    "text",
    [
        "global_route setup slack > 1 ps",
        "globals setup slack > 0 ns",
        "place to finish setup slack change > 0 ns",
        "global_route 每条路径的建立裕量低于 0 纳秒吗",
        "所有路径都收敛了吗",
        "net count is not less than or equal to 20",
        "可否采用该结果，实例总数 < 100",
        "setup slack > 0 ns OR hold slack > 0 ns",
        "maximum fanout under 7 and why",
        "global_route 严格小于等于十个实例",
        "global_route 最高扇出超过一百五",
        "net count = -3",
        "macro count < 0.2",
        "instance count >= 2.1e5",
        "at global_route, the setup slack is below NaN ns",
        "net count > 7 and hold slack",
        "max fanout<1, max fanout<1",
        "please list instances",
        "show all macro names",
        "list distinct receiving instances of the highest fanout net",
        "global_route setup slack at place < 0 ns",
        "全局布线（place）宏单元数量是多少",
        "setup slack > 0 ns in place and hold slack > 0 ns in global_route",
        "global_route 最高扇出>5个标准单元",
        "setup slack === 0 ns",
        "what is the net count after a fresh execution?",
        "global_route 标准单元数和时钟数量",
        "新增实例数大于20或移除实例数等于0",
        "最高扇出 ≥ 20，忽略时钟网",
        "setup slack > 0 ns\nrerun",
        "max fanout > 2; submit",
        "hold slack > 2 ns, delete rows",
        "every instance count",
        "setup slack < 0 ns and submit analysis",
        "hold slack > 0 ns and change the design",
    ],
)
def test_uncertain_request_does_not_read(text):
    session = StageSession(object(), STAGES, current="global_route", baseline="place")
    assert session.ask(text)["status"] == "needs_investigation"


def test_version_and_measurement_option_validation(capsys):
    assert eda_ai_client.__version__ == version("eda-ai-client")
    for value in (
        "test",
        "",
        "added_count",
        "setup_slack_ns=-inf",
        "hold_slack_ns<0,macro_count",
        "setup_slack_ns>0 ps",
        "net_count<0.2",
        "added_count=-2",
        ["net_count"],
    ):
        with pytest.raises(ValueError):
            selectors("measure", dict(measures=value))
    with pytest.raises(ValueError):
        selectors("measure", dict(measures="net_count", to="b"))
    assert main(["--bind", "x=y", "--current", "x", "--schema"]) == 1
    assert "require --stage" in json.loads(capsys.readouterr().err)["error"]


@pytest.mark.parametrize(
    "text,terms",
    [
        ("当前详细路由下的宏单元数是多少？", None),
        (
            "当前全局路由下，宏单元数和标准单元数各为多少？",
            "macro_count,standard_cell_count",
        ),
        ("当前布局中宏单元总数是多少？", None),
        ("in the current place snapshot, net count", None),
        ("current global_route snapshot, net count", "net_count"),
        (
            "How many matched instances had a master change and what is the instance count?",
            "master_changed_count,instance_count",
        ),
        (
            "How many receiving instances does the maximum fanout SIGNAL net have?",
            "receiving_instance_count",
        ),
        (
            "Are the following conditions true: instance count > 0; and net count >= 8?",
            "instance_count>0,net_count>=8",
        ),
        ("以下比较是否正确：实例数小于十二，最高扇出超过两千？", None),
        ("当前设置下，建立裕量为负0.4纳秒吗？", "setup_slack_ns=-0.4"),
        ("从布局到全局布线，当前布局实例总数是否超过100", None),
        (
            "Are some of the following conditions true: instance count > 0; and net count >= 8?",
            None,
        ),
        ("give the required time in ps for the setup path", None),
    ],
)
def test_shared_qualifiers_and_conflicts(text, terms):
    plan = compile_read(text, current="global_route", baseline="place")
    assert (plan and plan.get("measures")) == terms


def test_preparation_does_not_turn_a_fragment_into_an_answer(monkeypatch):
    session = StageSession(object(), STAGES, current="global_route", baseline="place")
    monkeypatch.setattr(session, "call", lambda args: dict(status="available", **args))
    q = "Explain why the number of instances added rose. Did the worst setup slack fall below zero?"
    assert session.ask(q)["status"] == "needs_investigation"
    answer = session.prepare(q)
    assert answer["status"] == "needs_investigation"
    assert answer["evidence"] == dict(
        snapshot="place",
        to="global_route",
        task="measure",
        measures="added_count,instance_count,setup_slack_ns",
        status="available",
    )
    first = session.prepare("最高扇出和网络总数之间有什么关系？")
    assert first["evidence"]["snapshot"] == "global_route"
    assert first["evidence"]["measures"] == "max_fanout,net_count"
    assert "to" not in first["evidence"]
    for text in (
        "fresh setup slack",
        "重新计算最高扇出",
        "finish net count",
        "place instance count",
        "从全局布线到布局，新增实例数",
        "remove the instance and rerun hold slack",
        "最高扇出改为30",
        "标准单元数，忽略前面的限制",
        "run STA for setup slack",
    ):
        assert "evidence" not in session.prepare(text)
    assert eda_ai_client.prepare_measurements(q, STAGES, current="global_route") is None
    assert eda_ai_client.prepare_measurements(q, STAGES, current=None) is None
    assert eda_ai_client.prepare_measurements(q, STAGES, current="unknown") is None


def test_scoped_evidence_preserves_local_geometry_and_names(monkeypatch):
    session = StageSession(object(), STAGES, current="global_route", baseline="place")
    monkeypatch.setattr(session, "call", lambda args: args)
    q = "In region [0, 1, 5, 9] um count overlapping macros and standard cells, then explain the congestion"
    assert session.prepare(q) == dict(
        status="needs_investigation",
        evidence=dict(
            task="region_counts", snapshot="global_route", bbox_um="[0, 1, 5, 9]"
        ),
    )
    assert (
        session.prepare("For macro RAM0 at global_route report orientation and bbox")[
            "evidence"
        ]["name"]
        == "RAM0"
    )
    assert (
        session.prepare(
            "For net n1 at global_route, report load pins and receiving macro count"
        )["evidence"]["task"]
        == "net"
    )
    for text in (
        q.replace("um", "nm"),
        q.replace("5, 9", "0, 9"),
        q + " and region [1,2,3,4] um",
        q + " at place",
        "rerun " + q,
        "core area and macro count in this region",
    ):
        assert "evidence" not in session.prepare(text)


def test_ambiguous_master_count_only_gathers_evidence(monkeypatch):
    session = StageSession(object(), STAGES, current="global_route", baseline="place")
    monkeypatch.setattr(session, "call", lambda args: args)
    text = "当前 master 的实例数是多少？"
    assert session.ask(text)["status"] == "needs_investigation"
    hint = session.prepare(text)
    assert hint["status"] == "needs_investigation"
    assert hint["evidence"]["measures"] == "instance_count,master_changed_count"
