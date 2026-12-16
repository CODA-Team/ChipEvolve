"""Bound stage plans, output contracts and retryable explicit endpoint tickets."""

import pytest

from eda_ai_client import (
    EdaAiClient,
    EdaAiError,
    StageSession,
    compile_inspection,
    compile_question,
)
from eda_ai_client.reports import compile_report

STAGES = {"place": "b", "finish": "a"}


@pytest.mark.parametrize(
    "request_text,task,values",
    [
        ("place→finish 位移 core/A[1]", "movement", {"name": "core/A[1]", "to": "a"}),
        ("finish -> place turnover", "turnover", {"to": "b"}),
        ("finish 实例包围盒面积前10名", "largest", {"limit": "10"}),
        ("at finish, top 7 signal fanout", "fanout", {"limit": "7"}),
        ("finish 扇出最高前 4 条", "fanout", {"limit": "4"}),
        ("place 离 U[1] 最近的3个实例", "nearest", {"limit": "3", "name": "U[1]"}),
        ("place nearest 1 to top/U", "nearest", {"limit": "1", "name": "top/U"}),
        ('finish 引脚统计 ["U2", "U1"]', "pin_counts", {"members": '["U2","U1"]'}),
        (
            'finish 共享信号网 "A[1]" 和 B',
            "pair",
            {"name": "A[1]", "with_instance": "B"},
        ),
        ('finish receivers of "a-b[9]"', "receivers", {"name": "a-b[9]"}),
        ("place 最差建立路径端点位置", "path_map", {"check": "setup"}),
        (
            "place hold peak load from Top/Q to Y[0]/D",
            "peak_load",
            {"startpoint": "Top/Q", "endpoint": "Y[0]/D"},
        ),
        (
            "finish 最差保持到 X[5]/D",
            "directed",
            {"endpoint": "X[5]/D", "check": "hold"},
        ),
    ],
)
def test_stage_requests(request_text, task, values):
    planned = compile_inspection(request_text, STAGES)
    assert planned and planned["task"] == task
    assert planned.items() >= values.items()


@pytest.mark.parametrize(
    "text",
    [
        "unknown top 5 fanout",
        "place -> place turnover",
        "place nearest 0 to u",
        "place top 11 largest instances",
        "finish top 3 fanout and explain why",
        "place top 2 fanout by area",
        'finish 引脚统计 ["q","q"]',
        "finish 引脚统计 []",
        'finish 引脚统计 ["broken',
        "finish peak load from A to Y",
        "place worst hold to x/D and y/D",
        "finish 扇出前5并修改布线",
        "place hold peak load from x to y or z",
    ],
)
def test_unresolved_writes_and_extra_clauses_do_not_read(text):
    assert StageSession(object(), STAGES).ask(text)["status"] == "needs_investigation"


def test_result_binding_uses_separate_domains():
    domains = {"physical": "p", "timing": "t"}
    assert compile_question("top 4 fanout", domains) == dict(
        snapshot="p", task="fanout", limit="4"
    )
    assert compile_question("worst hold endpoints", domains) == dict(
        snapshot="t", task="path_map", check="hold", physical="p"
    )
    assert not compile_question("worst hold endpoints", {"timing": "t"})
    assert not compile_question("top 4 fanout", domains, {"physical": "other"})
    assert not compile_question("worst setup to pin/D", domains)


def test_report_projector_and_direction(monkeypatch):
    session = StageSession(object(), STAGES)
    schema = {
        "type": "object",
        "properties": {
            "finish_count": {"type": "integer"},
            "place_count": {"type": "integer"},
            "evidence_ids": {"type": "array", "items": {"type": "string"}},
        },
    }
    monkeypatch.setattr(
        session,
        "call",
        lambda args: dict(
            status="available",
            receipt="trusted",
            answer=dict(from_count=7, to_count=15),
        ),
    )
    answer = session.ask("place to finish turnover", schema=schema)
    assert answer["answer"] == dict(
        place_count=7, finish_count=15, evidence_ids=["trusted"]
    )
    schema["properties"]["extra"] = {"type": "string"}
    assert (
        session.ask("place to finish turnover", schema=schema)["status"]
        == "needs_investigation"
    )
    schema["properties"]["extra"] = {"type": "number", "minimum": 0}
    assert "answer" not in session.ask("place to finish turnover", schema=schema)


def test_plans_respect_qualifiers():
    shape = {
        "type": "object",
        "properties": {
            "instances": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"distance_um": {"type": "number"}},
                },
            }
        },
    }
    text = "At finish, return the two closest cells to A[2], by Manhattan distance."
    assert compile_report(text, STAGES, shape) == dict(
        snapshot="a", task="nearest", name="A[2]", limit="2"
    )
    for change in (
        " Explain why.",
        " Use Euclidean distance.",
        " Within region R.",
        " Only macros.",
        " Break ties by name descending.",
    ):
        assert not compile_report(text + change, STAGES, shape)
    assert not compile_report(text.replace("finish", "unknown"), STAGES, shape)


def test_wrong_stage_and_clipped_shared_nets(monkeypatch):
    session = StageSession(object(), STAGES)
    with pytest.raises(EdaAiError):
        session._retain(
            "place",
            "turnover",
            {"data": {"scope": {"stage": "finish", "snapshot_id": "b"}, "proof": {}}},
        )
    monkeypatch.setattr(
        session,
        "call",
        lambda _: dict(
            status="available", receipt="r", answer={"examples_truncated": True}
        ),
    )
    assert (
        session.ask("finish shared nets between a and b")["status"]
        == "needs_investigation"
    )
    with pytest.raises(ValueError):
        StageSession(object(), {"place": "b", "finish": "b"})


def test_analysis_is_explicit_and_resumable(monkeypatch):
    client = EdaAiClient()
    events = []
    pending = {"run_id": "r", "status": "running", "snapshot_ids": []}
    ticket = {"run": {"run_id": "r"}, "snapshot_id": "q", "parent_snapshot_id": "a"}
    complete = dict(pending, status="succeeded")

    def post(path, data):
        events.append((path, data))
        if path.endswith("/import"):
            return dict(complete, snapshot_ids=["q"])
        return ticket

    monkeypatch.setattr(client, "_post", post)
    packet = dict(contract_version="0.2", scope={"run_id": "r"}, status="available",
                  missing=[], data=pending)
    monkeypatch.setattr(client, "_get", lambda *args, **kw: packet)
    session = StageSession(client, STAGES)
    plan = session.ask("finish worst setup to X/D")
    assert plan["status"] == "needs_analysis" and not events
    token = client.submit_endpoint(STAGES[plan["stage"]], **plan["options"])
    assert client.resume_endpoint(token, wait_seconds=1, import_result=True) == pending
    assert len(events) == 1
    pending.update(complete)
    assert client.resume_endpoint(token)["snapshot_ids"] == [] and len(events) == 1
    assert client.resume_endpoint(token, import_result=True)["snapshot_ids"] == ["q"]
    assert events[-1] == ("/timing-queries/r/import", {})
    for field, value in (("scope", {"run_id": "other"}), ("contract_version", "0"),
                         ("status", "partial"), ("missing", ["proof"])):
        original = packet[field]
        packet[field] = value
        with pytest.raises(EdaAiError):
            client.resume_endpoint(token, import_result=True)
        packet[field] = original
    pending["run_id"] = "unrelated"
    with pytest.raises(EdaAiError):
        client.resume_endpoint(token, import_result=True)
    assert len(events) == 2
    with pytest.raises(ValueError):
        client.resume_endpoint(token, wait_seconds=-1)


def test_chinese_stage_aliases_and_verbatim_tool():
    stages = {"global_route": "r", "place": "p"}
    assert compile_inspection("从布局到全局布线，实例 U2 移动了多远？", stages) == dict(
        snapshot="p", task="movement", name="U2", to="r"
    )
    assert compile_inspection("全局布线，哪条网扇出最高？", stages) == dict(
        snapshot="r", task="fanout", limit="1"
    )
    assert compile_inspection("全局布线，哪条网扇出最高？", {"place": "p"}) is None
    s = StageSession(object(), stages)
    assert set(s.question_tool()["parameters"]["properties"]) == {"question"}
    assert len(str(s.question_tool())) < len(str(s.tool())) / 4
    assert compile_question("请问哪条网扇出最大？", {"physical": "p"}) == dict(
        snapshot="p", task="fanout", limit="1"
    )


def test_trace_scopes_and_aliases():
    stages = dict(STAGES, cts="middle")
    path = compile_inspection(
        "place -> cts -> finish hold path history from A/Q to Y/D", stages
    )
    assert path == dict(
        task="path_history",
        snapshot="b",
        via="middle",
        to="a",
        check="hold",
        startpoint="A/Q",
        endpoint="Y/D",
    )
    assert compile_inspection("finish→place 网络变化 top/n[3]", stages) == dict(
        task="net_history", name="top/n[3]", snapshot="a", to="b"
    )
    assert not compile_inspection("finish→place→finish 网络变化 top/n[3]", stages)
    assert not compile_inspection("place -> cts -> finish turnover", stages)
    assert not compile_inspection("place -> cts -> finish turnover", STAGES)
    assert compile_question(
        "建立路径复核 A/Q → Y/D", dict(physical="p", timing="t")
    ) == dict(
        task="path_review",
        check="setup",
        startpoint="A/Q",
        endpoint="Y/D",
        physical="p",
        snapshot="t",
    )
    with pytest.raises(ValueError):
        StageSession(object(), stages).inspect(
            dict(
                task="net_history",
                snapshot="place",
                to="finish",
                via="foreign",
                name="n",
            )
        )


def test_preparation_remains_evidence_only(monkeypatch):
    session = StageSession(object(), STAGES)
    monkeypatch.setattr(session, "call", lambda args: dict(args, status="available"))
    text = "For the finish max path from U/Q to V/D, give the bbox union and investigate the impact."
    r = session.prepare(text)
    assert (
        r["status"] == "needs_investigation" and r["evidence"]["task"] == "path_review"
    )
    assert r["evidence"]["physical"] == "finish"
    assert "evidence" not in session.prepare(text.replace("finish ", ""))
    assert "evidence" not in session.prepare(
        "Run a fresh query for the finish path from U/Q to V/D"
    )


def test_ports_are_excluded_from_distinct_owners():
    schema = {
        "type": "object",
        "properties": {"receiving_instance_count": {"type": "integer"}},
    }
    text = (
        "At finish, for net C1, count receiving instances, excluding top-level ports."
    )
    assert compile_report(text, STAGES, schema) == dict(
        task="receivers", snapshot="a", name="C1"
    )
    assert not compile_report(text.replace("ports", "macros"), STAGES, schema)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("place → finish 阶段体检", dict(task="stage_review", snapshot="b", to="a")),
        (
            "从布局到finish，做一次阶段体检",
            dict(task="stage_review", snapshot="b", to="a"),
        ),
        (
            "place to finish inventory history",
            dict(task="inventory_history", snapshot="b", to="a"),
        ),
        (
            "finish 详查最差保持路径",
            dict(task="critical_review", check="hold", snapshot="a"),
        ),
        (
            "finish review the worst stored setup path",
            dict(task="critical_review", check="setup", snapshot="a"),
        ),
        ("finish 扇出最高的信号网的接收端", dict(task="fanout_review", snapshot="a")),
        (
            "finish region counts [-1,0,2,5.2] um",
            dict(task="region_counts", snapshot="a", bbox_um="[-1,0,2,5.2]"),
        ),
    ],
)
def test_compound_reports(text, expected):
    assert compile_inspection(text, STAGES) == expected


@pytest.mark.parametrize(
    "text",
    [
        "finish worst setup path review and fix",
        "finish 区域统计 [0,0,1,2]",
        "finish 区域统计 [0,0,NaN,1] 微米",
        "finish 区域统计 [0,0,0,1] 微米",
        "place to finish stage review and run STA",
        "place to finish inventory history excluding buffers",
        "finish receivers of the highest fanout power net",
        "finish 复核最差建立路径并解释根因",
    ],
)
def test_unknown_qualifier_never_converted_to_standard_report(text):
    assert StageSession(object(), STAGES).ask(text)["status"] == "needs_investigation"


def test_typed_region_request():
    from eda_ai_client.facts import selectors

    assert (
        selectors("region_counts", dict(bbox_um=[0, 1, 2.5, 3]))["bbox_um"]
        == "[0,1,2.5,3]"
    )
    for bad in ([True, 0, 1, 2], [0, 0, float("nan"), 1], [1, 2, 3], "[0,0,1,2] um"):
        with pytest.raises(ValueError):
            selectors("region_counts", dict(bbox_um=bad))
    with pytest.raises(ValueError):
        selectors("critical_review", dict(check="both"))


def test_stage_review_thresholds_preserve_units_and_direction():
    request = compile_inspection(
        "place→finish 阶段体检：建立裕量 < 0 ns 且 最高扇出 ≥ 50", STAGES
    )
    assert request == dict(
        snapshot="b",
        to="a",
        task="stage_review",
        criteria="setup_slack_ns<0,max_fanout>=50",
    )
    assert request == compile_inspection(
        "place to finish stage review: setup slack < 0 ns and max fanout >= 50", STAGES
    )
    for clause in (
        "hold slack < 0",
        "hold slack > 0 ps",
        "added instances = 1 ns",
        "hold slack < NaN ns",
        "max fanout > 1.2",
        "max fanout > 1 or master changes < 2",
        "最高扇出 > 9 且 自动修复",
    ):
        assert not compile_inspection("place to finish stage review: " + clause, STAGES)


def test_syntax_hints_require_no_service_or_schema_and_all_bind():
    for stages in (STAGES, {"finish": "a"}):
        for text in ("为什么时序变差了", "Can you explain a change?"):
            result = StageSession(object(), stages).ask(text)
            assert result["status"] == "needs_investigation"
            assert all(compile_inspection(q, stages) for q in result["examples"])
    expected = dict(
        task="stage_review",
        snapshot="b",
        to="a",
        criteria="hold_slack_ns>=0.1,max_fanout<20",
    )
    for q in (
        "place到finish，保持裕量不低于0.1纳秒且最高扇出小于20吗？",
        "place to finish is hold slack at least 0.1 ns and max fanout below 20?",
    ):
        assert compile_inspection(q, STAGES) == expected
    assert not compile_inspection("place to finish is hold slack below 1 ps?", STAGES)
    assert not compile_inspection(
        "place to finish max fanout below 20 and explain why", STAGES
    )
    assert (
        compile_inspection("place to finish holdBuffer 的位移", STAGES)["task"]
        == "movement"
    )
