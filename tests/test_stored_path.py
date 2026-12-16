"""Stored trace integrity, ordered scope, field interpretation and CLI boundaries."""

import hashlib
import json
from copy import deepcopy

import pytest

from eda_ai_client import (
    EdaAiClient,
    EdaAiError,
    StageSession,
    StoredPath,
    compile_path_question,
)
from eda_ai_client.facts_cli import main as facts
from eda_ai_client.path_view import field_schema
from eda_ai_client.trace import main

PINS = dict(startpoint="core/i[1]$_DFF/Q", endpoint="a/b[4]/D", check="setup")
ORDER = ["place", "global_route"]
STAGES = {"place": "p", "global_route": "g"}


def seal(packet):
    data = packet["data"]
    data.pop("receipt", None)
    receipt = hashlib.sha256(
        json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()
    data["receipt"] = receipt
    packet["evidence"] = [dict(sha256=receipt)]
    return receipt


def make(*, directed=False, gap=False):
    q = dict(task="path_trace", **PINS, sections="pins,footprint", to="g")
    rows = []
    proof = {}
    for i, (stage, sid) in enumerate(STAGES.items()):
        scope = dict(
            stage=stage, snapshot_id=sid, design_id="d", run_id="run", revision_id="rev"
        )
        entry = dict(snapshot=scope, sources=[dict(artifact_id="m", sha256="0" * 64)])
        proof[stage + ".original"] = entry
        proof[stage + ".footprint"] = entry
        if directed and i:
            q["to_timing"] = "supplement"
            entry = dict(entry, snapshot=dict(scope, snapshot_id="supplement"))
            proof[stage + ".analysis"] = entry
        proof[stage + ".mapping"] = entry
        proof[stage + ".setup.path:12"] = entry
        rows.append(
            dict(
                stage=stage,
                source="directed" if directed and i else "stored",
                group="clk",
                corner="ss",
                slack_ns=0.125 * (i + 1),
                arrival_ns=0.375,
                required_ns=0.5,
                data_pin_names=[PINS["startpoint"], "int", PINS["endpoint"]],
                instance_count=i + 1,
                macro_count=0,
                net_count=1,
                bbox_um=[0.0, 0.0, 1.0, 1.0],
                ideal_clocks=True,
                parasitic_mode="estimate",
            )
        )
    answer = dict(**PINS, stages=rows, slack_change_ns=0.125, domain="last minus first")
    root = proof["place.original"]["snapshot"]
    missing = ["place.no_stored_match"] if gap else []
    doc = dict(
        contract_version="0.2",
        tool="engineering_facts",
        scope=root,
        status="partial" if gap else "available",
        missing=missing,
        data=dict(
            version=1,
            snapshot_id="p",
            scope=root,
            proof=proof,
            answer={} if gap else answer,
            missing_fields=missing,
            selectors=q,
        ),
    )
    return doc, seal(doc)


@pytest.mark.parametrize("directed", [False, True])
def test_scoped_projection_is_repeatable_and_cannot_change_packet(directed):
    p, r = make(directed=directed)
    path = StoredPath(p, receipt=r)
    assert path.stages == tuple(ORDER)
    p.clear()
    selected = path.select(at="global_route", fields="endpoint,slack_ns,source")
    assert selected["source_receipt"] == r and "receipt" not in selected
    assert selected["answer"] == dict(
        slack_ns=0.25,
        endpoint=PINS["endpoint"],
        source="directed" if directed else "stored",
    )
    full = path.select()
    full["answer"]["stages"][0]["data_pin_names"].clear()
    assert len(path.ask("data pins", at="place")["answer"]["data_pin_names"]) == 3
    assert path.ask("各阶段的裕量和实例数")["answer"]["stages"][0] == dict(
        stage="place", slack_ns=0.125, instance_count=1
    )
    assert path.ask("slack change from first to last")["answer"] == dict(
        slack_change_ns=0.125
    )
    assert path.ask("各阶段的裕量", at="place")["status"] == "needs_investigation"
    unavailable = path.ask("slack and maximum capacitance")
    assert "answer" not in unavailable and unavailable["missing"] == ["peaks"]
    for query in [
        dict(at="cts"),
        dict(at="place", fields="slack_change_ns"),
        dict(fields="bad"),
        dict(fields="corner", schema={}),
    ]:
        with pytest.raises(ValueError):
            path.select(**query)


@pytest.mark.parametrize(
    "change",
    [
        "receipt",
        "names",
        "order",
        "stages",
        "check",
        "pins",
        "conditions",
        "source",
        "difference",
        "task",
        "identity",
        "proof",
        "incomplete",
        "mapping",
    ],
)
def test_wrong_trace_rejected_even_after_rehash(change):
    p, r = make(directed=True)
    d = p["data"]
    a = d["answer"]
    first = a["stages"][0]
    if change == "receipt":
        first["slack_ns"] = 12
    elif change == "names":
        a["startpoint"] = "wrong"
    elif change == "order":
        a["stages"].reverse()
    elif change == "stages":
        first["stage"] = "global_route"
    elif change == "pins":
        first["data_pin_names"][0] = "other"
    elif change == "conditions":
        first["corner"] = "ff"
    elif change == "source":
        first["source"] = "directed"
    elif change == "difference":
        a["slack_change_ns"] = -0.125
    elif change == "task":
        d["selectors"]["task"] = "path_map"
    elif change == "identity":
        d["proof"]["global_route.original"]["snapshot"]["run_id"] = "someone"
    elif change == "proof":
        d["proof"].pop("place.setup.path:12")
    elif change == "incomplete":
        p["status"] = "partial"
        d["missing_fields"] = p["missing"] = ["some"]
    elif change == "mapping":
        d["proof"]["global_route.mapping"] = d["proof"]["place.original"]
    else:
        d["selectors"]["check"] = "hold"
    with pytest.raises(EdaAiError):
        StoredPath(p, receipt=r if change == "receipt" else seal(p))


def test_partial_trace_never_answers_or_fills_missing_fields():
    packet, r = make(gap=True)
    path = StoredPath(packet, receipt=r)
    assert path.stages == ()
    assert path.ask("slack") == dict(
        status="partial", source_receipt=r, missing=packet["missing"], check="setup"
    )
    with pytest.raises(EdaAiError):
        StoredPath(packet, receipt="")


@pytest.mark.parametrize(
    "q",
    [
        "slack and reason",
        "Compare another path",
        "What if slack improves?",
        "时序裕量和原因",
        "实例数量和时序裕量，忽略宏",
        "裕量增加10ps",
        "三阶段的网络数",
        "do not show slack",
        "last minus first slack and why",
        "arrival time, required time in ps",
        "power",
        "max capacitance if over 1",
        "data pins\nrun",
        "网数、网络数",
    ],
)
def test_no_partial_interpretation(q):
    assert compile_path_question(q, count=2) is None


@pytest.mark.parametrize(
    "q,f",
    [
        ("请给出每个阶段的单元延迟和连线延迟", "cell_increment_ns,wire_increment_ns"),
        (
            "List arrival time and required time for each stage.",
            "arrival_ns,required_ns",
        ),
        ("各阶段的最大电容和对应引脚", "max_capacitance_ff,max_capacitance_pin"),
        ("how many macros does this path touch at each stage?", "macro_count"),
        ("逐阶段的工艺角、实例数、网络数", "corner,instance_count,net_count"),
        (
            "Show maximum slew and the associated pin per stage",
            "max_slew_ns,max_slew_pin",
        ),
    ],
)
def test_complete_field_requests(q, f):
    assert compile_path_question(q, count=2) == f


def test_host_contract_and_read_scope(monkeypatch):
    seen = []
    packet, _ = make()

    def fake(self, args):
        seen.append(deepcopy(args))
        return dict(status="available", receipt="r", answer=packet["data"]["answer"])

    monkeypatch.setattr(StageSession, "call", fake)
    s = StageSession(None, STAGES, current="global_route")
    spec = field_schema("slack_ns,slack_change_ns", 2)
    q = f"For exact max path {PINS['startpoint']} -> {PINS['endpoint']}, report slack per stage."
    assert (
        s.report(q, spec, path_check="setup", stage_order=ORDER)["answer"][
            "slack_change_ns"
        ]
        == 0.125
    )
    assert seen == [
        dict(
            **PINS,
            task="path_trace",
            snapshot="place",
            to="global_route",
            sections="timing",
        )
    ]
    for changes in [
        dict(path_check="hold", stage_order=ORDER),
        dict(path_check="setup"),
        dict(path_check="setup", stage_order=ORDER[::-1]),
        dict(path_check="setup", stage_order=ORDER + ["cts"]),
        dict(),
    ]:
        assert s.report(q, spec, **changes)["status"] == "needs_investigation"
    for suffix in [
        " at cts",
        " and rerun",
        " only for corner ss",
        " with ties last",
        " and explain why",
        " for another path",
        " first-minus-last",
    ]:
        assert (
            s.report(q + suffix, spec, path_check="setup", stage_order=ORDER)["status"]
            == "needs_investigation"
        )
    assert len(seen) == 1


def test_cli_does_not_submit_or_require_original_arguments_for_saved_path(
    tmp_path, monkeypatch, capsys
):
    packet, r = make()
    seen = []

    def get(self, base, path, params):
        seen.append(path)
        return packet

    monkeypatch.setattr(EdaAiClient, "_get", get)

    def forbidden(*args, **kw):
        pytest.fail("unexpected network call")

    monkeypatch.setattr(EdaAiClient, "_post", forbidden)
    out = tmp_path / "out.json"
    stages = ["--stage", "place=p", "--stage", "global_route=g"]
    args = [
        *stages,
        "--path",
        PINS["startpoint"],
        PINS["endpoint"],
        "--check",
        "setup",
        "--sections",
        "pins,footprint",
        "--save",
        str(out),
    ]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == r
    assert json.loads(out.read_bytes()) == packet
    assert len(seen) == 1
    monkeypatch.setattr(EdaAiClient, "_get", forbidden)
    replay = ["--replay", str(out), "--receipt", r]
    assert main([*replay, "--at", "place", "--ask", "实例数", "--answer-only"]) == 0
    assert json.loads(capsys.readouterr().out) == {"answer": {"instance_count": 1}}
    assert main([*replay, "--ask", "why?"]) == 2
    assert main([*replay, "--fields", "max_slew_ns"]) == 2
    capsys.readouterr()
    assert facts([*stages, *replay, "--fields", "slack_change_ns"]) == 0
    assert json.loads(capsys.readouterr().out)["answer"] == {"slack_change_ns": 0.125}
    for flags in [
        stages,
        ["--save", "target"],
        ["--check", "hold"],
        ["--fresh", str(tmp_path / "job")],
        ["--complete-missing", str(tmp_path / "job")],
        ["--run", "other"],
    ]:
        assert main([*replay, *flags]) == 1
    assert main(replay[:-2]) == 1
    assert main([*args, "--fresh", str(tmp_path / "job")]) == 1
    assert not (tmp_path / "job").exists()


def install_path_service(monkeypatch, *, missing=None):
    calls = []

    def fixture(self, base, path, params):
        q = dict(params)
        assert q.pop("detail") == "full"
        calls.append((path, q))
        packet, _ = make(directed="timing" in q or "to_timing" in q)
        data = packet["data"]
        data["selectors"] = q
        if "to" not in q:
            assert path == "/snapshots/g/facts"
            data["snapshot_id"] = "g"
            packet["scope"] = data["scope"] = data["proof"]["global_route.original"][
                "snapshot"
            ]
            data["proof"] = {
                k: v for k, v in data["proof"].items() if k.startswith("global_route.")
            }
            data["answer"] = dict(**PINS, stages=data["answer"]["stages"][1:])
        if missing and (reason := missing(q)):
            packet["status"] = "partial"
            data["answer"] = {}
            data["missing_fields"] = packet["missing"] = [reason]
        seal(packet)
        return packet

    monkeypatch.setattr(EdaAiClient, "_get", fixture)
    return calls


def test_batch_retains_proofs_across_scope_gaps(monkeypatch):
    calls = install_path_service(
        monkeypatch, missing=lambda q: "place.no_stored_match" if "to" in q else None
    )
    s = StageSession(
        EdaAiClient(), STAGES, capacity=1, supplements={"extra": "supplement"}
    )
    reader = s.path_reader(ORDER, **PINS, supplements={"global_route": "extra"})
    out = reader.reports(
        {
            "route": dict(at="global_route", question="实例数和网数"),
            "all": dict(fields="slack_change_ns"),
            "pins": dict(at="global_route", schema=field_schema("data_pin_names", 1)),
            "cause": dict(question="为什么裕量差"),
        }
    )
    assert out["pending"] == ["all", "cause"] and out["status"] == "partial"
    assert out["results"]["all"]["missing"] == ["place.no_stored_match"]
    assert "answer" not in out["results"]["all"]
    assert out["results"]["route"]["answer"] == dict(instance_count=2, net_count=1)
    assert (
        out["results"]["pins"]["source_receipt"]
        == out["results"]["route"]["source_receipt"]
    )
    assert len(out["proofs"]) == len(calls) == 2
    assert calls[0][1]["to_timing"] == calls[1][1]["timing"] == "supplement"
    assert calls[1][1]["sections"] == "footprint,pins"
    for receipt, packet in out["proofs"].items():
        StoredPath(packet, receipt=receipt)


def test_batch_can_reuse_complete_scope(monkeypatch):
    calls = install_path_service(monkeypatch)
    reader = StageSession(EdaAiClient(), STAGES).path_reader(ORDER, **PINS)
    out = reader.reports(
        {
            "route": dict(at="global_route", question="实例数"),
            "count": dict(fields="instance_count"),
            "full": dict(question="各阶段的数据路径引脚"),
        }
    )
    assert len(calls) == 1 and calls[0][1]["sections"] == "footprint,pins"
    assert not out["pending"] and out["status"] == "available"
    assert out["results"]["route"]["answer"] == {"instance_count": 2}
    assert len({v["source_receipt"] for v in out["results"].values()}) == 1


def test_batch_retries_only_independent_requests(monkeypatch):
    calls = install_path_service(
        monkeypatch,
        missing=lambda q: (
            "place.connectivity" if "footprint" in q["sections"] else None
        ),
    )
    reader = StageSession(EdaAiClient(), STAGES).path_reader(ORDER, **PINS)
    out = reader.reports(
        {
            "trend": dict(fields="slack_change_ns"),
            "timing": dict(question="各阶段的时序裕量"),
            "counts": dict(fields="instance_count"),
        }
    )
    assert out["pending"] == ["counts"]
    assert [q["sections"] for _, q in calls] == ["footprint", "timing"]
    assert out["results"]["trend"]["answer"] == {"slack_change_ns": 0.125}


def test_batch_rejects_invalid_contracts_before_io(monkeypatch):
    calls = install_path_service(monkeypatch)
    reader = StageSession(EdaAiClient(), STAGES).path_reader(ORDER, **PINS)
    for bad in [
        None,
        {},
        dict(fields="unknown"),
        dict(fields="corner", at="cts"),
        dict(fields="corner", question="foo"),
        dict(schema={}),
        dict(question=5),
    ]:
        with pytest.raises(ValueError):
            reader.reports({"valid": dict(question="实例数"), "invalid": bad})
    assert reader.reports({"why": dict(question="why?")})["pending"] == ["why"]
    assert not calls


def test_live_question_cannot_submit_or_partially_answer(monkeypatch, tmp_path, capsys):
    calls = install_path_service(monkeypatch)
    args = [
        "--stage",
        "place=p",
        "--stage",
        "global_route=g",
        "--path",
        PINS["startpoint"],
        PINS["endpoint"],
        "--check",
        "setup",
        "--ask",
    ]
    assert main([*args, "裕量和原因"]) == 2
    assert main([*args, "实例数", "--fresh", str(tmp_path / "job")]) == 1
    assert not calls and not (tmp_path / "job").exists()
    capsys.readouterr()
    assert main([*args, "各阶段的实例数", "--answer-only"]) == 0
    assert (
        json.loads(capsys.readouterr().out)["answer"]["stages"][1]["instance_count"]
        == 2
    )
    assert calls[0][1]["sections"] == "footprint"


def test_separator_in_sum_is_not_a_conjunction():
    assert (
        compile_path_question("逐阶段列出单元延迟增量总和和连线延迟增量总和。", count=2)
        == "cell_increment_ns,wire_increment_ns"
    )


@pytest.mark.parametrize(
    "name,value",
    [("slack_ns", True), ("bbox_um", [0]), ("group", ""), ("ideal_clocks", 0)],
)
def test_malformed_advertised_fields_rejected(name, value):
    packet, _ = make()
    packet["data"]["answer"]["stages"][0][name] = value
    with pytest.raises(EdaAiError):
        StoredPath(packet, receipt=seal(packet))


def test_collect_imported_job_is_read_only(monkeypatch, tmp_path, capsys):
    job = tmp_path / "job.json"
    out = tmp_path / "proof"
    service = EdaAiClient().data_url
    req = "a" * 32
    sid = "g-query-" + req
    packet, _ = make(directed=True)
    packet["data"]["selectors"]["to_timing"] = sid
    packet["data"]["proof"]["global_route.analysis"]["snapshot"]["snapshot_id"] = sid
    receipt = seal(packet)
    journal = dict(
        request=dict(
            **PINS,
            stages=list(STAGES.items()),
            sections="pins,footprint",
            mode="missing",
            service=hashlib.sha256(service.encode()).hexdigest(),
        ),
        jobs={"global_route": dict(request_id=req, run_id="valid")},
    )
    raw = json.dumps(journal)
    job.write_text(raw)
    reads = []

    def get(self, base, path, params):
        reads.append(path)
        return packet

    def forbidden(*a, **kw):
        pytest.fail("collection may not invoke analysis or import")

    monkeypatch.setattr(EdaAiClient, "_get", get)
    monkeypatch.setattr(EdaAiClient, "_post", forbidden)
    monkeypatch.setattr(EdaAiClient, "resume_endpoint", forbidden)
    args = ["--collect", str(job), "--receipt", receipt]
    assert (
        main([*args, "--ask", "实例数", "--at", "global_route", "--save", str(out)])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["source_receipt"] == receipt
    assert out.read_text() and json.loads(out.read_text()) == packet
    assert main([*args[:-1], "0" * 64]) == 1
    assert job.read_text() == raw
    for extra in [
        ["--fresh", "x"],
        ["--complete-missing", "x"],
        ["--stage", "place=k"],
        ["--url", "http://localhost:1"],
        ["--sections", "timing"],
    ]:
        assert main([*args, *extra]) == 1
    journal["jobs"]["global_route"].pop("run_id")
    job.write_text(json.dumps(journal))
    assert main(args) == 1
    assert reads == ["/snapshots/p/facts"] * 2
