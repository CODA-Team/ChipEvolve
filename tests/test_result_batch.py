"""Batch reuse has to preserve the exact scope, query and provenance."""

import hashlib
import json
from copy import deepcopy

import pytest
from eda_ai_client import EdaAiClient, EdaAiError, FactSession, StageSession


def packet(snapshot, query, answer, labels, missing=(), stage=None):
    scope = dict(snapshot_id=snapshot, design_id="chip", run_id="run")
    if stage:
        scope["stage"] = stage
    proof = {
        label: dict(
            snapshot=dict(scope, snapshot_id=sid),
            sources=[dict(artifact_id="id", sha256="a" * 64)],
        )
        for label, sid in labels.items()
    }
    data = dict(
        version=1,
        scope=scope,
        snapshot_id=snapshot,
        selectors=query,
        missing_fields=list(missing),
        answer=answer,
        proof=proof,
    )
    receipt = hashlib.sha256(
        json.dumps(
            data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    return dict(
        contract_version="0.2",
        tool="engineering_facts",
        scope=scope,
        missing=list(missing),
        status="partial" if missing else "available",
        data=dict(data, receipt=receipt),
        evidence=[dict(sha256=receipt)],
    )


def archive(*packets):
    return {p["data"]["receipt"]: p for p in packets}


def session():
    return FactSession(
        object(), dict(metrics="m", physical="p", timing="t"), capacity=1
    )


def paths(check, n=1):
    return {
        "domain": "stored sample only",
        "matching": 10,
        "paths": [dict(path_id=f"{check}-{j}", slack_ns=j) for j in range(n)],
    }


def summary(**kwargs):
    selectors = dict(task="summary", check="both", timing="t", physical="p")
    data = dict(
        metrics=dict(WS=dict(value=1, unit="ns")),
        inventory=dict(indexed=dict(net_count=3)),
        timing={k: paths(k) for k in ("setup", "hold")},
    )
    labels = {"WS": "m", "inventory": "p", "setup.setup-0": "t", "hold.hold-0": "t"}
    labels.update(kwargs)
    return packet("m", selectors, data, labels)


@pytest.mark.parametrize("invalid", [None, [], [None], "area", ["WNS", 5]])
def test_require_questions(invalid):
    with pytest.raises((ValueError, TypeError)):
        session().ask_many(invalid)


def test_narrow_report_and_replay_when_earlier_proofs_evicted():
    saved = archive(
        summary(),
        packet(
            "m",
            dict(task="metrics", names="POWER_TOTAL"),
            dict(POWER_TOTAL=dict(value=5, unit="W")),
            dict(POWER_TOTAL="m"),
        ),
    )
    queries = [
        "WS",
        "inventory",
        "最差hold路径",
        "设计摘要",
        "总功耗",
        "setup slack",
        "WS",
    ]
    batch = session().ask_many(queries, saved=saved)
    rows = batch["results"]
    assert list(rows) == queries[:-1] and batch["proofs"] == saved
    assert rows["inventory"]["answer"] == {"indexed": {"net_count": 3}}
    assert set(rows["最差hold路径"]["answer"]) == {"hold"}
    assert rows["WS"]["source_receipt"] == rows["设计摘要"]["receipt"]
    assert "receipt" not in rows["WS"] and rows["WS"]["projection"] == dict(
        snapshot_id="m", selectors=dict(task="metrics", names="WS")
    )
    assert rows["总功耗"]["answer"]["POWER_TOTAL"]["value"] == 5
    rows["WS"]["answer"]["WS"]["value"] = 9
    assert rows["setup slack"]["answer"]["WS"]["value"] == 1
    assert batch["proofs"] == saved


@pytest.mark.parametrize(
    "question",
    [
        'WS at corner "SS"',
        'worst setup path from "A" to "B"',
        "top 2 hold paths",
        "worst setup path profile",
        "WS and TNS",
        "WNS",
        "实例变化",
        "how to fix WS",
        "WS but only if above 1ns",
    ],
)
def test_no_implicit_reads_or_weaker_requests(question):
    result = session().ask_many([question], saved=archive(summary()))
    assert result["results"][question]["status"] == "needs_investigation"
    assert "answer" not in result["results"][question]
    assert "answer" not in session().ask_many(["WS"], saved={})["results"]["WS"]


def test_all_saved_packets_checked_even_unused():
    bad = archive(
        summary(),
        packet(
            "m",
            dict(task="metrics", names="TNS"),
            dict(TNS=dict(value=0)),
            dict(TNS="m"),
        ),
    )
    list(bad.values())[1]["data"]["answer"]["TNS"]["value"] = 9
    with pytest.raises(EdaAiError):
        session().ask_many(["WS"], saved=bad)
    with pytest.raises(ValueError, match="outside"):
        FactSession(object(), dict(metrics="m", timing="other", physical="p")).ask_many(
            ["WS"], saved=archive(summary())
        )
    foreign = FactSession.from_results(
        object(),
        dict(run_id="other", snapshot_ids=dict(orfs="m", opensta="t", opendb="p")),
    )
    with pytest.raises(EdaAiError, match="identity"):
        foreign.ask_many(["WS"], saved=archive(summary()))


@pytest.mark.parametrize(
    ("label", "question"),
    [("WS", "WS"), ("inventory", "inventory"), ("setup.setup-0", "worst setup path")],
)
def test_mismatched_subreport_origins_are_not_narrowed(label, question):
    proof = summary(**{label: "p" if label != "inventory" else "t"})
    r = session().ask_many([question], saved=archive(proof))
    assert r["results"][question]["status"] == "needs_investigation"


def test_compare_direction_and_merged_fields():
    delta = {
        "baseline": {"WS": {"value": 1}, "TNS": {"value": -4}},
        "candidate": {"WS": {"value": 2}, "TNS": {"value": -3}},
        "candidate_minus_baseline": {"WS": 1, "TNS": 1},
        "interpretation": "observed",
    }
    calls = []

    class Client:
        def facts(self, sid, **query):
            calls.append(query)
            return packet(
                sid,
                query,
                deepcopy(delta),
                {
                    side + "." + k: origin
                    for side, origin in (("baseline", "m"), ("candidate", "n"))
                    for k in ("WS", "TNS")
                },
            )

    s = FactSession(Client(), {"metrics": "m", "candidate.metrics": "n"})
    r = s.ask_many(["compare WS", "compare TNS"])
    assert calls == [dict(task="compare", names="WS,TNS", to="n")]
    assert r["results"]["compare WS"]["answer"]["candidate_minus_baseline"] == {"WS": 1}
    reverse = FactSession(object(), {"metrics": "n", "candidate.metrics": "m"})
    assert (
        reverse.ask_many(["compare WS"], saved=r["proofs"])["results"]["compare WS"][
            "status"
        ]
        == "needs_investigation"
    )


def test_merge_exact_filters_and_fall_back_after_partial(monkeypatch):
    calls = []

    def get(self, base, path, params):
        query = dict(params)
        assert query.pop("detail") == "full"
        calls.append(query)
        keys = query["names"].split(",")
        missing = ["TNS"] if "TNS" in keys else []
        return packet(
            "m",
            query,
            {k: dict(value=0) for k in keys if k not in missing},
            {k: "m" for k in keys},
            missing,
        )

    monkeypatch.setattr(EdaAiClient, "_get", get)
    s = FactSession(EdaAiClient(), dict(metrics="m"), capacity=1)
    qs = ["WS", 'WS at corner "SS"', 'AREA at corner "SS"', "TNS", "setup slack"]
    r = s.ask_many(qs)
    assert len(calls) == 4
    assert [v for v in calls if "corner" in v] == [
        dict(task="metrics", corner="SS", names="WS,AREA")
    ]
    assert (
        r["results"]["WS"]["status"] == "available"
        and r["results"]["TNS"]["status"] == "partial"
    )
    assert s.ask_many(qs, saved=r["proofs"]) == r
    assert len(calls) == 4


def test_paths_union_matches_filters_and_limits():
    calls = []

    class Client:
        def facts(self, sid, **query):
            calls.append(query)
            kind = query["check"]
            rows = {
                k: paths(k, int(query["limit"]))
                for k in (("setup", "hold") if kind == "both" else (kind,))
            }
            refs = {
                k + "." + path["path_id"]: sid
                for k, v in rows.items()
                for path in v["paths"]
            }
            return packet(sid, query, rows, refs)

    s = FactSession(Client(), dict(timing="t"))
    out = s.ask_many(["worst setup path", "top 2 setup paths", "top 2 hold paths"])
    assert len(calls) == 1 and calls[0] == dict(
        task="critical", check="both", limit="2"
    )
    assert out["results"]["worst setup path"]["answer"] == dict(setup=paths("setup"))


def test_stage_batch_keeps_analysis_and_investigation_separate():
    s = StageSession(object(), {"place": "p", "finish": "f"})
    qs = [
        "finish 最差保持到 X[5]/D",
        "place power of instance A",
        "place 设计规模并分析原因",
    ]
    rows = {q: s.ask(q) for q in qs}
    assert [v["status"] for v in rows.values()] == [
        "needs_analysis",
        "needs_analysis",
        "needs_investigation",
    ]
    for saved in (None, {}):
        assert s.ask_many(qs, saved=saved) == {"results": rows, "proofs": {}}


def test_stage_sections_and_pair_limits_remain_bound():
    calls = []

    class Client:
        def facts(self, sid, **query):
            calls.append(query)
            if query["task"] == "pair":
                return packet(
                    sid,
                    query,
                    {"examples_truncated": True},
                    {"pair": sid},
                    stage="finish",
                )
            return packet(
                sid,
                query,
                {"clocks": [{"name": "clk"}], "max": {"slack_ns": -2}},
                {"clocks": sid, "worst.max": sid},
                stage="finish",
            )

    s = StageSession(Client(), {"place": "p", "finish": "f"}, current="finish")
    qs = ["时钟列表", "最差最大延迟路径", "finish shared nets between a and b"]
    batch = s.ask_many(qs)
    assert len(calls) == 2
    assert batch["results"][qs[0]]["answer"] == {"clocks": [{"name": "clk"}]}
    assert batch["results"][qs[2]]["status"] == "needs_investigation"
    assert s.ask_many(qs, saved=batch["proofs"]) == batch
    missing = s.ask_many(
        ["place 时钟列表", "finish 最差最小延迟路径"], saved=batch["proofs"]
    )
    assert all("answer" not in v for v in missing["results"].values())
    assert len(calls) == 2


def test_conflicting_receipts_for_identical_read_rejected():
    good = summary()
    other = summary(WS="p")
    with pytest.raises(ValueError, match="conflicting receipts"):
        session().ask_many(["WS"], saved=archive(good, other))
