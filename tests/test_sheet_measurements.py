"""Host-bound scalar questions must preserve their scope, units and evidence."""

import hashlib
import json

import pytest

from eda_ai_client import EdaAiClient, read_sheet, task_outputs
from .test_links import STAGES, scope
from .test_sheet import Client, saved

VALUES = dict(
    instance_count=120,
    net_count=42,
    macro_count=3,
    standard_cell_count=117,
    max_fanout=50,
    setup_slack_ns=-0.00374,
    hold_slack_ns=0.01,
    max_slack_ns=-0.005,
    min_slack_ns=0.03,
    added_count=6,
    delta_net_count=2,
    delta_instance_count=4,
)
CONFIG = dict(
    text_design="chip",
    stages=["global_route", "place"],
    current="global_route",
    baseline="place",
    stage_measures=list(VALUES),
)


def service(monkeypatch, fault=None):
    server = Client()

    def send(self, base, path, params):
        if path == "/scope":
            return server.resolve_scope(**params)
        sid = path.split("/")[2]
        q = {k: v for k, v in params.items() if k != "detail"}
        assert q["task"] == "measure"
        keys = q["measures"].split(",")
        assert 1 <= len(keys) <= 8 and len(keys) == len(set(keys))
        server.missing = (
            ["timing"] if fault == "partial" and "setup_slack_ns" in keys else []
        )
        r = server.facts(sid, **q)
        data = r["data"]
        original = data["scope"]["stage"]
        target = next(k for k, v in STAGES.items() if v == q.get("to", sid))
        values = {k: VALUES[k] for k in keys}
        a = data["answer"] = dict(stage=target, values=values)
        if "to" in q:
            a["from_stage"] = original
            data["proof"]["end"] = dict(data["proof"]["base"], snapshot=scope(target))
        for k in keys:
            if k.startswith("delta_"):
                pair = {"from": VALUES[k[6:]] - values[k], "to": VALUES[k[6:]]}
                if target == "place":
                    pair["from"], pair["to"] = pair["to"], pair["from"]
                    values[k] *= -1
                a.setdefault("operands", {})[k[6:]] = pair
            if k.startswith(("setup_", "hold_")):
                a["timing_domain"] = "minimum slack in stored samples"
            if k in ("min_slack_ns", "max_slack_ns"):
                a["path_domain"] = (
                    "minimum stored slack across all groups per path_type"
                )
            if k == "max_fanout":
                a["net_domain"] = "highest fanout SIGNAL net"
        if fault == "partial" and server.missing:
            data["answer"] = {}
        if callable(fault):
            fault(data)
        del data["receipt"]
        digest = hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        data["receipt"] = digest
        r["evidence"] = [dict(sha256=digest)]
        if fault == "changed":
            values["max_fanout"] += 1
        return r

    monkeypatch.setattr(EdaAiClient, "_get", send)
    return EdaAiClient(), server


def test_thresholds_share_only_observations_and_replay_new_questions(monkeypatch):
    client, server = service(monkeypatch)
    qs = [
        "最高扇出至少50吗？",
        "global_route max fanout > 50",
        "请检查以下条件是否都成立：最高扇出 <= 50，建立裕量等于负3.74皮秒",
        "setup slack < -3.74 ps and setup slack >= -3.7401 ps",
        "请获取以下数值：实例总数；最高扇出",
        "max_fanout=50,instance_count>120",
    ]
    sheet = read_sheet(client, "r", qs, certified=CONFIG)
    assert sheet["summary"]["completed"] == len(qs)
    assert server.reads == [
        ("c", dict(task="measure", measures="instance_count,max_fanout,setup_slack_ns"))
    ]
    answers = {k: r["answer"] for k, r in sheet["results"].items()}
    assert [r.get("all_match") for r in answers.values()] == [
        True,
        False,
        True,
        False,
        None,
        False,
    ]
    assert answers["3"]["checks"][1]["threshold"] == "-0.00374"
    assert "timing_domain" not in answers["1"] and "net_domain" not in answers["4"]
    assert answers["5"]["values"] == dict(instance_count=120, max_fanout=50)
    assert [x["answer"] for x in task_outputs(sheet, answers)] == list(answers.values())
    with pytest.raises(ValueError):
        task_outputs(sheet, {**answers, "5": dict(answers["5"], more=True)})
    replay = read_sheet(
        None,
        "r",
        ["setup slack > -4 ps"],
        certified=CONFIG,
        offline=True,
        **saved(sheet),
    )
    assert replay["results"]["1"]["answer"]["all_match"]
    assert replay["summary"]["fact_reads"] == 0 and replay["proofs"] == sheet["proofs"]
    for q, c in (
        ("hold slack > 0 ns", CONFIG),
        ("place max fanout > 1", CONFIG),
        ("max fanout > 1", dict(CONFIG, stage_measures=["max_fanout"])),
    ):
        other = read_sheet(None, "r", [q], certified=c, offline=True, **saved(sheet))
        assert not other["summary"]["completed"] and not other["proofs"]


def test_direction_operands_and_explicit_stage(monkeypatch):
    client, server = service(monkeypatch)
    qs = [
        "从布局到全局布线，实例数和网络数都没有增加吗？",
        "新增实例数 > 2",
        "place to global_route net count increased",
        "global_route -> place delta_net_count=-2",
        "place 实例总数",
        "实例总数",
    ]
    sheet = read_sheet(client, "r", qs, certified=CONFIG)
    assert sheet["summary"]["completed"] == 6 and len(server.reads) == 4
    a = [r["answer"] for r in sheet["results"].values()]
    assert [v["all_match"] for v in a[:4]] == [False, True, True, True]
    assert a[0]["operands"] == {
        "instance_count": {"from": 116, "to": 120},
        "net_count": {"from": 40, "to": 42},
    }
    assert "operands" not in a[1]
    assert [v["stage"] for v in a[3:]] == ["place", "place", "global_route"]
    assert (
        read_sheet(None, "r", qs, certified=CONFIG, offline=True, **saved(sheet))[
            "results"
        ]
        == sheet["results"]
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(current=None),
        dict(current=["place"]),
        dict(baseline="cts"),
        dict(baseline=None),
        dict(baseline="global_route"),
        dict(tasks=[]),
        dict(stage_measures=["net_count"] * 2),
        dict(stage_measures=["max_fanout>=10"]),
        dict(stage_measures=["unknown"]),
        dict(stage_measures=[]),
        dict(stage_measures=None),
        dict(stage_measures=[{}]),
    ],
)
def test_invalid_host_config(bad):
    with pytest.raises(ValueError):
        read_sheet(None, "r", ["实例总数"], certified=dict(CONFIG, **bad))


def test_decline_whole_unapproved_or_ambiguous_questions(monkeypatch):
    client, server = service(monkeypatch)
    qs = [
        "instance count or net count",
        "最高扇出至少50或建立裕量超过5皮秒",
        "max fanout >= 20 and why",
        "hold slack in ps",
        "setup slack > 0.0000000001 ps",
        "net count > 4 ps",
        "最高扇出50以上，排除时钟网",
        "setup slack > 0.01",
        "global_route setup slack < 0 ns at place",
        "global_route hold slack ≥ -1 ns\nrun",
        "global_route net count and common instances count",
        "当前布局实例总数",
        "global_route -> global_route delta_net_count",
        "place added_count",
        "added_count=3,common_count=2",
        "instance_count>100,net_count",
        "cts net_count",
        "max_fanout>30,max_fanout>30",
        "place clocks",
        "请检查以下条件是否成立：最高扇出",
        "请给出以下数值：最高扇出 > 30",
        "net_count>1.5",
        "setup slack < 2 ps in ns",
        "place to global_route net count",
        "每条路径的建立裕量都大于0皮秒吗？",
    ]
    sheet = read_sheet(client, "r", qs, certified=CONFIG)
    assert [i["question"] for i in sheet["summary"]["pending"]] == qs
    config = {k: v for k, v in CONFIG.items() if k not in ("current", "baseline")}
    sheet = read_sheet(
        client,
        "r",
        ["实例总数", "新增实例数", "global_route added_count"],
        certified=config,
    )
    assert not sheet["summary"]["completed"]
    assert not server.lookups and not server.reads


@pytest.mark.parametrize(
    "fault",
    [
        "changed",
        lambda d: d["answer"]["values"].update(max_fanout=True),
        lambda d: d["answer"]["values"].update(max_fanout=-1),
        lambda d: d["answer"]["values"].update(max_fanout=50.0),
        lambda d: d["answer"]["values"].pop("max_fanout"),
        lambda d: d["answer"].pop("net_domain"),
        lambda d: d["answer"].update(stage="place"),
        lambda d: d["proof"].pop("end"),
        lambda d: d["answer"]["operands"]["net_count"].update(to=50),
    ],
)
def test_corrupt_read_never_becomes_a_verdict_or_retry(monkeypatch, fault):
    client, server = service(monkeypatch, fault)
    sheet = read_sheet(
        client,
        "r",
        ["added_count>0,max_fanout>=50", "delta_net_count>=0"],
        certified=CONFIG,
    )
    assert len(server.reads) == 1
    assert all(
        r["status"] == "needs_investigation" and "answer" not in r
        for r in sheet["results"].values()
    )


def test_partial_retries_whole_questions_and_preserves_proof(monkeypatch):
    client, server = service(monkeypatch, "partial")
    qs = ["最高扇出至少50", "setup slack < -1 ps and max fanout > 40", "网络总数"]
    sheet = read_sheet(client, "r", qs, certified=CONFIG)
    assert len(server.reads) == 4 and sheet["summary"]["completed"] == 2
    assert "answer" not in sheet["results"]["2"]
    assert (
        read_sheet(None, "r", qs, certified=CONFIG, offline=True, **saved(sheet))[
            "results"
        ]
        == sheet["results"]
    )


def test_pack_without_splitting_large_requests(monkeypatch):
    client, server = service(monkeypatch)
    qs = list(VALUES)[:9] + [",".join(list(VALUES)[:8])]
    sheet = read_sheet(client, "r", qs, certified=CONFIG)
    assert len(server.reads) == 2 and sheet["summary"]["completed"] == 10
    assert len(sheet["results"]["10"]["answer"]["values"]) == 8


def test_bound_condition_headers_preserve_every_quantity(monkeypatch):
    client, server = service(monkeypatch)
    texts = [
        "当前全局布线快照已选，所有测试是否满足：最高扇出>20，实例总数=120？",
        "Does the active snapshot global_route meet the constraints where net count > 42 and maximum fanout ≥ 50?",
        "Are all these tests satisfied: net count = 42, max fanout ≤ 50?",
        "在全局布线阶段，最高扇出至少50，且实例总数大于120，这些条件是否都满足？",
    ]
    invalid = [
        "当前布局快照已选，所有测试是否满足：最高扇出>20，实例总数=120？",
        "Does the active snapshot global_route meet the constraints of net count > 42 at place?",
        "Does the active snapshot place meet the constraints where net count > 42?",
        "Are all these tests satisfied: net count = 42, max fanout ≤ 50 excluding reset?",
        "当前全局布线快照已选，所有测试是否满足：最高扇出>20，实例总数",
        "当前全局布线快照已选，所有测试是否满足：最高扇出>20或网络总数<5？",
    ]
    sheet = read_sheet(client, "r", texts + invalid, certified=CONFIG)
    assert [p["question"] for p in sheet["summary"]["pending"]] == invalid
    assert [
        r["answer"]["all_match"] for r in sheet["results"].values() if "answer" in r
    ] == [True, False, True, False]
    assert len(server.reads) == 1


def test_combined_checklist_keeps_report_stage_explicit(monkeypatch):
    client, server = service(monkeypatch)
    sheet = read_sheet(
        client,
        "r",
        ["实例总数", "时钟列表", "place inventory", "最高扇出"],
        certified=dict(CONFIG, stage_sections=["clocks"]),
    )
    assert sheet["summary"]["completed"] == 2 and len(server.reads) == 1
    assert [p["id"] for p in sheet["summary"]["pending"]] == ["2", "3"]


def test_condition_lists_and_host_bound_movements(monkeypatch):
    client, server = service(monkeypatch)
    qs = [
        "这些比较都成立吗？实例数 <= 200；宏单元数 = 3。",
        "Are all the following comparisons true: net count = 42 and macro count > 3?",
        "网络数增加了吗？",
        "实例数是否都大于100？",
        "实例数为120。",
        "实例数为120吗？",
        "当前实例数为120。请确认是否为120。",
        "每条路径的建立裕量是否都大于1纳秒？",
        "这些比较都成立吗？",
    ]
    sheet = read_sheet(client, "r", qs, certified=CONFIG)
    assert [
        r.get("answer", {}).get("all_match") for r in sheet["results"].values()
    ] == [True, False, True, True, None, True, None, None, None]
    assert sheet["results"]["3"]["answer"]["from_stage"] == "place"
    assert len(server.reads) == 2
