"""The host owns report coverage, the user owns the complete wording and stage."""

import hashlib
import json

import pytest

from eda_ai_client import EdaAiClient, read_sheet, task_outputs
from .test_sheet import Client, saved

CONFIG = dict(
    text_design="chip",
    stages=["place", "global_route"],
    stage_sections=["inventory", "clocks", "min"],
)
COUNTS = dict(instance_count=120, standard_cell_count=117, macro_count=3, net_count=42)
CLOCKS = dict(clocks=[dict(name="c", period_ns=0.5, virtual=False)])
PATH = dict(min=dict(startpoint="A", endpoint="B", slack_ns=-0.2))
QUESTIONS = [
    "全局布线阶段的实例、标准单元、宏、网络各有多少？",
    "How many instances, standard cells, macros and nets are there at global_route?",
    "global_route 时钟表、最差 min 路径",
    "place clocks",
]


class Reports(Client):
    def facts(self, sid, **q):
        assert q["task"] == "stage_facts"
        packet = super().facts(sid, **q)
        data = packet["data"]
        data["answer"] = {}
        for name in q["sections"].split(","):
            data["answer"].update(dict(inventory=COUNTS, clocks=CLOCKS, min=PATH)[name])
        data.pop("receipt")
        h = hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        data["receipt"] = h
        packet["evidence"] = [dict(sha256=h)]
        return packet


def test_combined_read_preserves_projection_scope_and_offline_replay():
    c = Reports()
    sheet = read_sheet(c, "r", QUESTIONS, certified=CONFIG)
    assert not sheet["summary"]["pending"]
    assert c.reads == [
        ("c", dict(task="stage_facts", sections="inventory,clocks,min")),
        ("a", dict(task="stage_facts", sections="clocks")),
    ]
    assert len(sheet["proofs"]) == 2
    assert sheet["results"]["1"]["receipt"] == sheet["results"]["3"]["receipt"]
    answers = {k: r["answer"] for k, r in sheet["results"].items()}
    assert task_outputs(sheet, answers) == [
        dict(answer=x) for x in (COUNTS, COUNTS, {**CLOCKS, **PATH}, CLOCKS)
    ]
    replay = read_sheet(
        None, "r", QUESTIONS, certified=CONFIG, offline=True, **saved(sheet)
    )
    assert replay["items"] == sheet["items"] and replay["results"] == sheet["results"]
    with pytest.raises(ValueError):
        task_outputs(sheet, {**answers, "1": dict(COUNTS, **CLOCKS)})


@pytest.mark.parametrize(
    "question",
    [
        "clocks",
        "cts clocks",
        "place clocks and worst max path",
        "place stage brief",
        "place -> global_route inventory history",
        "place clocks sorted by period",
        "全局布线时钟列表，排除虚拟时钟",
        "place clocks, period in ps",
        "place clocks after global_route",
        "place clocks\nexplain",
        "place 时钟表和核心区几何",
        "place clocks and clocks",
        "place 时钟表，原因是什么",
        "place power of instance top/chip",
        "How many nets, instances, macros and macros at place?",
        "How many standard cells, macros, nets and instances are there at place excluding test?",
        "At place, report max and min delays",
        "place region counts [1,2,3,4] um",
        "place 时钟表" + " " * 1024,
    ],
)
def test_unknown_or_disallowed_stops_before_reads(question):
    c = Reports()
    s = read_sheet(c, "r", [question], certified=CONFIG)
    assert s["results"]["1"]["status"] == "needs_investigation"
    assert not c.reads and not c.lookups
    with pytest.raises(ValueError):
        task_outputs(s, {"1": COUNTS})


@pytest.mark.parametrize(
    "change",
    [
        dict(stages=["place", "place"]),
        dict(stages=[]),
        dict(stage_sections=["clocks", "clocks"]),
        dict(stage_sections=["clocks,min"]),
        dict(stage_sections=["all"]),
        dict(stage_sections=[]),
        dict(stage_sections=None),
        dict(stage_sections=[{}]),
        dict(text_design=" "),
        dict(current="place"),
        dict(tasks=[]),
        dict(reports=[]),
    ],
)
def test_configuration_does_not_mix_or_relax_contracts(change):
    with pytest.raises(ValueError):
        read_sheet(None, "r", QUESTIONS, certified={**CONFIG, **change})


def test_no_user_schema_or_mismatched_registered_design():
    for value in (None, [], [""], {"question": "place clocks"}, ["place clocks", {}]):
        with pytest.raises(ValueError):
            read_sheet(None, "r", value, certified=CONFIG)
    c = Reports()
    with pytest.raises(ValueError, match="design differ"):
        read_sheet(
            c, "r", ["other", *QUESTIONS], certified=dict(CONFIG, text_design="wrong")
        )
    assert c.lookups and not c.reads


def test_partial_combination_can_still_yield_independently_verified_counts():
    class Partial(Reports):
        def facts(self, sid, **q):
            self.missing = ["clocks"] if "clocks" in q["sections"] else []
            return super().facts(sid, **q)

    c = Partial()
    qs = [QUESTIONS[0], "global_route clocks"]
    sheet = read_sheet(c, "r", qs, certified=CONFIG)
    assert len(c.reads) == 3
    assert sheet["results"]["1"]["answer"] == COUNTS
    assert "answer" not in sheet["results"]["2"]
    replay = read_sheet(None, "r", qs, certified=CONFIG, offline=True, **saved(sheet))
    assert sheet["results"] == replay["results"]


def test_tampered_joint_proof_cannot_trigger_per_question_retries(monkeypatch):
    server = Reports()

    def send(self, base, path, params):
        if path == "/scope":
            return server.resolve_scope(**params)
        assert path == "/snapshots/c/facts"
        r = server.facts("c", **{k: v for k, v in params.items() if k != "detail"})
        r["data"]["answer"]["net_count"] += 1
        return r

    monkeypatch.setattr(EdaAiClient, "_get", send)
    s = read_sheet(EdaAiClient(), "r", QUESTIONS[:3], certified=CONFIG)
    assert len(server.reads) == 1 and not s["proofs"]
    assert all(
        v["status"] == "needs_investigation" and "answer" not in v
        for v in s["results"].values()
    )


@pytest.mark.parametrize(
    ("question", "parts"),
    [
        (
            "Stage place. Please provide the clock names, periods in ns and virtual flags for each clock.",
            "clocks",
        ),
        (
            "Stage place: How many standard cells, instances, nets, and macros are there in total?",
            "inventory",
        ),
        (
            "At place, need the min-slack path from stored max checks, with startpoint, endpoint and slack in ns.",
            "max",
        ),
        (
            "请提供全局布线阶段的core矩形坐标（单位为微米）、合并后的宏 bounding box 面积（单位为平方微米）及其占core面积的百分比。",
            "core",
        ),
        (
            "在全局布线阶段，请提供存储的 min checks 中的 minimum-slack 路径，包括其起点、终点和以 ns 为单位的 slack 值。",
            "min",
        ),
    ],
)
def test_complete_fields_and_explicit_check_type(question, parts):
    from eda_ai_client import compile_inspection

    parsed = compile_inspection(question, {s: s for s in CONFIG["stages"]})
    assert parsed and parsed["sections"] == parts
    for extra in (" in ps", " 忽略虚拟时钟", " unless missing", " at cts"):
        assert (
            compile_inspection(question + extra, {s: s for s in CONFIG["stages"]})
            is None
        )
