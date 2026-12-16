"""Compositional report questions must account for the whole request."""

from itertools import permutations

import pytest

from eda_ai_client import EdaAiClient, StageSession, compile_inspection
from eda_ai_client.facts_cli import main

STAGES = {"place": "a", "global_route": "b"}


@pytest.mark.parametrize(
    ("question", "parts"),
    [
        (
            "At place I want the complete inventory broken down by instance, net, macro and standard cell.",
            "inventory",
        ),
        ("Please list the clocks and the worst min path at place.", "clocks,min"),
        ("布局的设计规模以及最差 max 路径，时钟表", "inventory,clocks,max"),
        (
            "布局阶段所有时钟的名称、是否为虚拟时钟和周期（单位为ns）；同时提供网络总数、宏数、标准单元总数和实例数",
            "inventory,clocks",
        ),
        (
            "Show me the core rectangle coordinates in um, total macro bbox area in um², and its percentage of core area at place",
            "core",
        ),
        (
            "At place, list the worst max path. Also, give the worst min path at the same stage.",
            "max,min",
        ),
        (
            "Could you give me the lowest slack sample from the stored max checks at place?",
            "max",
        ),
    ],
)
def test_complete_section_combinations(question, parts):
    assert compile_inspection(question, STAGES) == dict(
        snapshot="a", task="stage_facts", sections=parts
    )


@pytest.mark.parametrize("kind", ["max", "min"])
def test_path_order_and_units_are_independent_of_check_type(kind):
    stem = f"Give me the minimum-slack path in the stored {kind} checks at place, including "
    for names in permutations(("startpoint", "endpoint", "slack in ns")):
        q = stem + ", ".join(names)
        assert compile_inspection(q, STAGES) == dict(
            snapshot="a", task="stage_facts", sections=kind
        )
        for wrong in (
            "slack in ps",
            "clock",
            "startpoint",
            "slack without uncertainty",
        ):
            assert compile_inspection(q.replace("slack in ns", wrong), STAGES) is None


@pytest.mark.parametrize(
    ("q", "start", "end", "measures"),
    [
        (
            "从place到global_route阶段，实例数量和网络数量都没有增加，对吗？",
            "a",
            "b",
            "delta_instance_count<=0,delta_net_count<=0",
        ),
        (
            "Was the worst min slack strictly lower at place than at global_route?",
            "b",
            "a",
            "delta_min_slack_ns<0",
        ),
        (
            "From place to global_route, did neither the net count nor the macro count decrease?",
            "a",
            "b",
            "delta_net_count>=0,delta_macro_count>=0",
        ),
        (
            "全局布线后的最差松弛时间，在最大检查和最小检查中是否都大于等于0纳秒？",
            "b",
            None,
            "max_slack_ns>=0,min_slack_ns>=0",
        ),
        (
            "At place, are both worst max and min slacks greater than -0.125 ns?",
            "a",
            None,
            "max_slack_ns>-0.125,min_slack_ns>-0.125",
        ),
        (
            "Can you confirm if the place has both virtual and non-virtual clocks?",
            "a",
            None,
            "physical_clock_count>0,virtual_clock_count>0",
        ),
        (
            "请提供关于布局阶段是否同时包含虚拟和非虚拟时钟的信息。",
            "a",
            None,
            "physical_clock_count>0,virtual_clock_count>0",
        ),
    ],
)
def test_exact_predicate(q, start, end, measures):
    expected = dict(snapshot=start, task="measure", measures=measures)
    if end:
        expected["to"] = end
    assert compile_inspection(q, STAGES) == expected


@pytest.mark.parametrize(
    "q",
    [
        "At place, list the clock table and the clock table",
        "At place, list clocks at global_route",
        "Why does place have the worst max path?",
        "Show me only the fastest clock at place",
        "At place, worst min path excluding asynchronous checks",
        "Please provide the clock names, periods in ps and virtual flags for every clock at place.",
        "Give me the worst min path at the same stage",
        "From place to global_route, did both net and net counts decrease?",
        "From place to global_route, did both net and instance counts increase by 2?",
        "At place are both worst min and max slacks greater than -0.2 ps?",
        "At place are both worst min and max slacks greater than 10?",
        "At place are both worst min and max slacks greater than -1 ns or 0 ns?",
        "At place, report the maximum slack path",
        "布局后的最大裕量和最小裕量是否都大于0纳秒",
        "给出布局的核心区范围、宏面积和宏面积的并集",
        "布局阶段的时钟表和全局布线的设计规模",
        "列出布局的时钟周期并重跑",
        "从布局到全局布线，实例数和网数没有增加，但只看宏单元",
        "全局布线的时钟周期" + "和设计规模" * 100,
    ],
)
def test_modifiers_and_unknowns_cannot_be_dropped(q):
    assert compile_inspection(q, STAGES) is None


def test_pin_copy_requires_complete_original_identity(monkeypatch):
    with pytest.raises(ValueError):
        StageSession(EdaAiClient(), STAGES).pinned_scopes()

    def resolve(self, **kwargs):
        row = dict(
            design_id="chip",
            revision_id="v",
            run_id="r",
            stage=kwargs["stage"],
            snapshot_id=STAGES[kwargs["stage"]],
        )
        return dict(
            contract_version="0.2",
            tool="resolve_scope",
            status="available",
            missing=[],
            scope=row,
            data=dict(snapshot=row, candidates=[row]),
        )

    monkeypatch.setattr(EdaAiClient, "resolve_scope", resolve)
    session = StageSession.from_run(EdaAiClient(), "r", list(STAGES))
    pins = session.pinned_scopes()
    assert [r["snapshot_id"] for r in pins] == ["a", "b"]
    pins[0]["design_id"] = "other"
    assert session.pinned_scopes()[0]["design_id"] == "chip"


@pytest.mark.parametrize(
    "question,current,baseline",
    [
        ("place clocks", "global_route", None),
        ("place clocks", None, "global_route"),
        ("current clocks", None, None),
        ("list clocks and explain their periods", "place", None),
        ("从布局到全局布线，网数是否增加？", "place", "global_route"),
    ],
)
def test_no_run_lookup_on_unknown_or_conflict(monkeypatch, question, current, baseline):
    def unexpected(*args, **kwargs):
        pytest.fail("should reject before contacting data service")

    monkeypatch.setattr(EdaAiClient, "resolve_scope", unexpected)
    with pytest.raises(ValueError):
        StageSession.for_question(
            EdaAiClient(), "r", question, current=current, baseline=baseline
        )


def test_resolve_run_in_declared_direction(monkeypatch):
    calls = []

    def resolve(self, **kwargs):
        calls.append(kwargs["stage"])
        s = dict(
            design_id="chip",
            revision_id="v",
            run_id="r",
            stage=kwargs["stage"],
            snapshot_id=STAGES[kwargs["stage"]],
        )
        return dict(
            contract_version="0.2",
            tool="resolve_scope",
            status="available",
            missing=[],
            scope=s,
            data=dict(snapshot=s, candidates=[s]),
        )

    monkeypatch.setattr(EdaAiClient, "resolve_scope", resolve)
    session = StageSession.for_question(EdaAiClient(), "r", "时钟表", current="place")
    assert session.current == "place" and calls == ["place"]
    calls.clear()
    q = "Check if the worst min slack was strictly higher at place than at global_route."
    session = StageSession.for_question(EdaAiClient(), "r", q)
    assert calls == ["global_route", "place"]
    assert session.stages == STAGES
    assert compile_inspection(q, STAGES) == dict(
        snapshot="b", to="a", task="measure", measures="delta_min_slack_ns>0"
    )


def test_handoff_does_not_erase_constraints():
    q = "Stage place: collect the clock table; retrieve the worst min path."
    assert compile_inspection(q, STAGES) == dict(
        snapshot="a", task="stage_facts", sections="clocks,min"
    )
    assert compile_inspection(q + " Only virtual clocks.", STAGES) is None
    assert (
        compile_inspection(
            "检查 global_route 阶段的最差最大 slack 是否严格高于 place 阶段的最差最小 slack。",
            STAGES,
        )
        is None
    )


def test_binary_frame_preserves_field_and_requires_a_predicate():
    assert compile_inspection(
        "Yes/no: place, every clock period <= 7.2 ns", STAGES
    ) == dict(snapshot="a", task="measure", measures="max_period_ns<=7.2")
    assert compile_inspection(
        "从布局到全局布线，网络数未减少，是/否？", STAGES
    ) == dict(snapshot="a", to="b", task="measure", measures="delta_net_count>=0")
    assert compile_inspection(
        "是否在布局阶段的最差最小松弛度严格低于全局布线阶段的最差最小松弛度？", STAGES
    ) == dict(snapshot="b", to="a", task="measure", measures="delta_min_slack_ns<0")
    for q in (
        "Yes/no: place clocks",
        "Yes/no: place, every clock period <= 7 ps",
        "Yes/no: place, every clock period <= 7 ns except virtual clocks",
        "布局阶段的宏数，是/否？",
    ):
        assert compile_inspection(q, STAGES) is None


def test_check_kind_is_distinct_from_rank_in_a_chinese_field_list():
    q = "布局阶段，请提供存储的最大延迟检查中的最小 Slack 路径，包括其终点、起点和以 ns 为单位的 Slack 值。"
    assert compile_inspection(q, STAGES) == dict(
        snapshot="a", task="stage_facts", sections="max"
    )
    for wrong in ("最大裕量检查", "最小延迟检查和保持检查"):
        assert compile_inspection(q.replace("最大延迟检查", wrong), STAGES) is None


def test_cli_selected_stage_without_repeating_stage_flag(monkeypatch, capsys):
    def ask(self, question, **kwargs):
        assert self.current == "place" and question == "时钟表"
        return {"status": "available", "answer": {"clocks": []}}

    def resolve(self, **kwargs):
        assert kwargs == dict(run_id="r", stage="place", origin="flow")
        s = dict(
            design_id="chip",
            revision_id="v",
            run_id="r",
            stage="place",
            snapshot_id="a",
        )
        return dict(
            contract_version="0.2",
            tool="resolve_scope",
            status="available",
            missing=[],
            scope=s,
            data=dict(snapshot=s, candidates=[s]),
        )

    monkeypatch.setattr(EdaAiClient, "resolve_scope", resolve)
    monkeypatch.setattr(StageSession, "ask", ask)
    args = ["--run", "r", "--current", "place", "--ask"]
    assert main([*args, "时钟表"]) == 0
    assert "available" in capsys.readouterr().out
    assert main([*args, "global_route clocks"]) == 1
    assert "conflicts" in capsys.readouterr().err
