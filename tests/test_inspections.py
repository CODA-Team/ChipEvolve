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
    monkeypatch.setattr(client, "_get", lambda *args, **kw: pending.copy())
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
