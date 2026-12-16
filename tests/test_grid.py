"""Closed grid selectors, complete semantics and replay checks."""

import hashlib
import json

import pytest
from eda_ai_client import EdaAiClient, EdaAiError, StageSession, compile_inspection
from eda_ai_client.facts import selectors


@pytest.mark.parametrize(
    ("q", "kind", "names", "n"),
    [
        ("全局布线 M2-M4 拥塞热点前3个", "hotspots", "M2,M3,M4", "3"),
        ("global_route M2,M4 routing hotspots top 10", "hotspots", "M2,M4", "10"),
        (
            "global_route metal9-metal11 grid overflow",
            "grid_rank",
            "metal9,metal10,metal11",
            "1",
        ),
        ("M10 网格溢出排名", "grid_rank", "M10", "1"),
    ],
)
def test_request(q, kind, names, n):
    assert compile_inspection(q, {"global_route": "s"}, current="global_route") == dict(
        snapshot="s", task=kind, layers=names, limit=n
    )


@pytest.mark.parametrize(
    "q",
    [
        "M10-M2 grid overflow",
        "M2-M3,M5 grid overflow",
        "M2-M2000 grid overflow",
        "M1-M2 grid overflow top 15",
        "M2 routing hotspots and explain the root cause",
        "M2 routing hotspots top 0",
        "M2,M2 grid overflow",
        "M2-X3 grid overflow",
        "M2 grid overflow except clocks",
        "M2-M8 拥塞热点并证明宏是原因",
        "M2 grid overflow top 3 excluding zero",
        "M2 grid overflow top 1 by utilization",
    ],
)
def test_unsupported_no_query(q):
    s = StageSession(object(), {"global_route": "s"}, current="global_route")
    assert s.ask(q)["status"] == "needs_investigation"


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"layers": []},
        {"layers": "M1,,M2"},
        {"layers": "M2,M2"},
        {"layers": " M2"},
        {"layers": "M2", "file": "x"},
        {"layers": "M2", "limit": 11},
        {"layers": "M2", "to": "s"},
    ],
)
def test_invalid_before_read(params):
    with pytest.raises(ValueError):
        selectors("grid_rank", params)


def packet(task="hotspots", mutate=None):
    scope = dict(
        snapshot_id="s",
        run_id="r",
        design_id="d",
        revision_id="rev",
        stage="global_route",
    )

    def ref(kind):
        return dict(
            snapshot=scope.copy(),
            sources=[dict(artifact_id="art", category=kind, sha256="a" * 64)],
        )

    grid = ref("raw_flow_metadata")
    grid["sources"][0]["logical_path"] = "inputs/native_manifest.json"
    grid.update(
        counts={"M2": 2},
        grid=dict(
            relative_path="reports/p/d/rev/global_route.congestion.tsv",
            size_bytes=20,
            sha256="b" * 64,
        ),
        selected_lines=[1],
        dbu_per_micron=1000,
    )
    proof = {"grid": grid}
    row = dict(
        layer="M2",
        x_index=0,
        y_index=0,
        capacity=1,
        usage=2,
        overflow=1,
        utilization=2,
        source_line=1,
        bbox_dbu=[0, 0, 500, 1000],
        bbox_um=[0, 0, 0.5, 1],
    )
    if task == "hotspots":
        row["overlap"] = dict(macro_count=1, standard_cell_count=1, macro_names=["ram"])
        proof["region.0"] = dict(
            ref("raw_design_database"),
            declared=2,
            bbox_dbu=[0, 0, 500, 1000],
            indexed=2,
            dbu_per_micron=1000,
            coverage=dict(
                instances="parsed", location="parsed", macro_classification="parsed"
            ),
        )
    data = dict(
        scope=scope,
        snapshot_id="s",
        version=1,
        selectors=dict(task=task, layers="M2", limit="1"),
        answer=dict(cells=[row], cell_count=2, overflow_cell_count=1, total_overflow=1),
        proof=proof,
        missing_fields=[],
    )
    if mutate:
        mutate(data)
    receipt = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    data["receipt"] = receipt
    return dict(
        status="available",
        tool="engineering_facts",
        contract_version="0.2",
        scope=scope,
        evidence=[{"sha256": receipt}],
        data=data,
        missing=[],
    )


def test_project_peak_and_replay(monkeypatch):
    s = StageSession(EdaAiClient(), {"global_route": "s"})
    p = packet("grid_rank")
    monkeypatch.setattr(EdaAiClient, "_get", lambda *a, **kw: p)
    shape = dict(
        type="object",
        properties=dict(overflow=dict(type="number"), x_index=dict(type="integer")),
        required=["overflow", "x_index"],
    )
    r = s.ask("global_route M2 grid overflow", schema=shape)
    assert r["answer"] == dict(overflow=1, x_index=0)
    assert (
        s.replay(s.proof(r["receipt"]), receipt=r["receipt"])["answer"][
            "total_overflow"
        ]
        == 1
    )
    joined = packet()
    assert s.replay(joined, receipt=joined["data"]["receipt"])["status"] == "available"


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["answer"].update(overflow_cell_count=0),
        lambda d: d["answer"].update(cell_count=3),
        lambda d: d["answer"].update(cell_count=2.0),
        lambda d: d["answer"].update(total_overflow=2),
        lambda d: d["proof"]["region.0"].update(bbox_dbu=[1, 0, 500, 1000]),
        lambda d: d["answer"]["cells"][0].update(overflow=0),
        lambda d: d["answer"]["cells"][0].update(utilization=1),
        lambda d: d["answer"]["cells"][0].update(layer="M1"),
        lambda d: d["answer"]["cells"][0].update(bbox_um=[0, 0, 500, 1000]),
        lambda d: d["answer"]["cells"][0]["overlap"].update(macro_names=[]),
        lambda d: d["proof"]["grid"]["grid"].update(
            relative_path="reports/p/d/rev/place.congestion.tsv"
        ),
        lambda d: d["proof"]["grid"]["grid"].update(sha256="missing"),
        lambda d: d["proof"]["grid"].update(selected_lines=[2]),
        lambda d: d["proof"]["grid"]["sources"][0].update(logical_path="other"),
        lambda d: d["proof"]["region.0"].update(indexed=1),
        lambda d: d["proof"]["region.0"]["snapshot"].update(run_id="other"),
        lambda d: d["proof"].pop("region.0"),
    ],
)
def test_reject_hash_valid_wrong_semantics(change):
    s = StageSession(EdaAiClient(), {"global_route": "s"})
    p = packet(mutate=change)
    with pytest.raises(EdaAiError):
        s.replay(p, receipt=p["data"]["receipt"])


def test_grid_text_cli_and_trusted_replay(monkeypatch, capsys, tmp_path):
    from eda_ai_client.facts_cli import main

    path = tmp_path / "grid.json"
    args = ["--stage", "global_route=s", "--text"]
    reads = []

    def read(*a, **kw):
        reads.append(1)
        return packet()

    monkeypatch.setattr(EdaAiClient, "_get", read)
    assert (
        main([*args, "--ask", "global_route M2 routing hotspots", "--save", str(path)])
        == 0
    )
    text = capsys.readouterr().out
    assert "1 个有溢出" in text and "宏名 ram" in text and "无法据此判定" in text
    sha = text.split()[-1]
    assert main([*args, "--replay", str(path), "--receipt", sha]) == 0
    assert "宏名 ram" in capsys.readouterr().out
    assert (
        main([*args, "--ask", "global_route M2 routing hotspots and explain why"]) == 1
    )
    assert (
        main([*args, "--ask", "global_route M2 routing hotspots", "--answer-only"]) == 1
    )
    assert len(reads) == 1


def test_report_requires_exact_ties_and_numbered_layer_family():
    from eda_ai_client.reports import compile_report

    text = (
        "Among li4-li13, find the global-routing grid cell with maximum overflow "
        "(usage-capacity clamped at zero), ties by utilization (usage/capacity) descending, "
        "then layer number and x/y grid index ascending. Zero capacity uses utilization zero for this tie rule. "
        "Give layer, indices, capacity, usage and overflow. Use the original congestion grid report."
    )
    fields = dict.fromkeys(
        ("layer", "x_index", "y_index", "capacity", "usage", "overflow"), {}
    )
    schema = dict(type="object", properties=fields)
    stages = dict(global_route="s", place="p")
    assert compile_report(text, stages, schema) == dict(
        snapshot="s",
        task="grid_rank",
        layers=",".join("li" + str(n) for n in range(4, 14)),
        limit="1",
    )
    for bad in ("li4-metal13", "li4,metal13", "M2,M2", "Pad", "li13-li4"):
        assert not compile_report(text.replace("li4-li13", bad), stages, schema)
    assert not compile_report(text.replace("descending", "ascending"), stages, schema)
    assert not compile_report(text + " Also exclude macros.", stages, schema)
    assert not compile_report(text, {"place": "p"}, schema)
    assert not compile_report(
        text, stages, dict(schema, properties=dict(fields, more={}))
    )


@pytest.mark.parametrize(
    "question",
    [
        "全局布线 M2-M4 的前3个拥塞热点",
        "global_route top 3 routing hotspots on M2-M4",
        "Show the top 3 routing hotspots on M2-M4 at global_route",
    ],
)
def test_order_variations(question):
    assert compile_inspection(question, dict(global_route="s")) == dict(
        snapshot="s", task="hotspots", layers="M2,M3,M4", limit="3"
    )


@pytest.mark.parametrize(
    ("text", "layers", "task", "number"),
    [
        (
            "Which are the top 5 grid cells in layers M2 and M6 ranked by overflow?",
            "M2,M6",
            "grid_rank",
            "5",
        ),
        (
            "Top 4 grid cells by overflow on metal4 through metal6",
            "metal4,metal5,metal6",
            "grid_rank",
            "4",
        ),
        (
            "Across layers M2, M5, and M7, top 2 grid cells by overflow",
            "M2,M5,M7",
            "grid_rank",
            "2",
        ),
        (
            "请帮我找出M2层和M6层中，按溢出量排名前五的网格单元。",
            "M2,M6",
            "grid_rank",
            "5",
        ),
        (
            "请提供M3至M5层中溢出量排名前10的网格单元，包括重叠的标准单元数量、宏单元数量以及对应的宏单元名称。",
            "M3,M4,M5",
            "hotspots",
            "10",
        ),
    ],
)
def test_explicit_grid_questions(text, layers, task, number):
    assert compile_inspection(
        text, {"global_route": "s"}, current="global_route"
    ) == dict(snapshot="s", task=task, layers=layers, limit=number)


@pytest.mark.parametrize(
    "q",
    [
        "Which are the top 2 grid cells in each of M2 and M6 ranked by overflow?",
        "Which are the top 2 grid cells in layers M2 and M6 ranked by overflow per layer?",
        "Which are the top 1 grid cells in layers M3 and M3 ranked by overflow?",
        "Top 2 grid cells by overflow on layers M2-M4 and M8",
        "Top 2 grid cells by overflow on M2 and M8, excluding macros",
        "Top 2 grid cells by overflow on M2 and M8 with names",
        "请提供M2到M6每层中溢出量排名前3的网格单元",
        "请提供M2到M6层中溢出量排名前3的网格单元，解释原因",
        "请帮我找出M2到M9层中，每个层的顶部1个网格单元，按溢出量进行排序。",
    ],
)
def test_grid_hint_does_not_drop_qualifications(q):
    s = StageSession(object(), {"global_route": "s"}, current="global_route")
    r = s.ask(q)
    assert r["status"] == "needs_investigation"
    assert len(r["examples"]) == 2
    assert all(compile_inspection(text, s.stages) for text in r["examples"])


def test_an_unrecognized_request_can_suggest_one_scoped_read_only():
    from eda_ai_client import prepare_evidence

    text = "For my design review pull the top 4 grid cells by overflow on layers M2 and M4 with intersecting macros"
    assert not compile_inspection(text, dict(global_route="p"), current="global_route")
    scope = dict(physical="p")
    assert prepare_evidence(text, scope, stage="global_route") == dict(
        snapshot="p", task="hotspots", layers="M2,M4", limit="4"
    )
    assert prepare_evidence(
        "合并看 M2到M4层中网格溢出量前3个", scope, stage="global_route"
    ) == dict(snapshot="p", task="grid_rank", layers="M2,M3,M4", limit="3")
    assert not prepare_evidence(text, scope, stage="place")
    assert not prepare_evidence(text, dict(timing="p"), stage="global_route")
    for extra in (
        " and M6",
        " except power",
        " ignoring M3",
        " per layer",
        " top 2",
        " at place",
        " at 1 ns",
        " and compare with baseline",
        " in each layer",
    ):
        assert not prepare_evidence(text + extra, scope, stage="global_route")


def test_batch_hotspot_covers_rank_but_not_new_layers_or_regions(monkeypatch):
    s = StageSession(EdaAiClient(), {"global_route": "s"}, current="global_route")
    calls = []

    def fetch(self, base, path, params):
        calls.append(params["task"])
        return packet()

    monkeypatch.setattr(EdaAiClient, "_get", fetch)
    qs = ["M2 网格溢出排名", "M2 拥塞热点"]
    batch = s.ask_many(qs)
    assert calls == ["hotspots"]
    assert batch["results"][qs[0]]["answer"] == packet("grid_rank")["data"]["answer"]
    assert "overlap" in batch["results"][qs[1]]["answer"]["cells"][0]
    assert s.ask_many(qs, saved=batch["proofs"]) == batch
    extra = [
        "M2,M9 网格溢出排名",
        "M2 拥塞热点前3个",
        "M2 网格溢出排名前2个",
        "M2 拥塞热点并证明宏是原因",
    ]
    assert all(
        "answer" not in v
        for v in s.ask_many(extra, saved=batch["proofs"])["results"].values()
    )
    rank = packet("grid_rank")
    saved = {rank["data"]["receipt"]: rank}
    assert "answer" not in s.ask_many(qs, saved=saved)["results"][qs[1]]
    assert calls == ["hotspots"]
