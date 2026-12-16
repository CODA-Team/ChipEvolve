"""Recover explicit exact analyses without allowing reads to execute them."""

import json

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, StageSession, compile_inspection
from eda_ai_client.trace import analyze_path, main, resume_path

STAGES = {"place": "p", "global_route": "g"}
PATH = dict(startpoint="top/u[0]/Q", endpoint="out", check="setup")
PARTIAL = dict(
    status="partial", missing=["place.no_stored_match"], answer={}, receipt="123"
)
DONE = dict(
    status="available", missing=[], answer=dict(slack_change_ns=0.1), receipt="456"
)


def test_exact_stage_plan_and_question(monkeypatch, tmp_path, capsys):
    client = EdaAiClient()
    calls = []

    def read(self, args):
        calls.append(args)
        return DONE

    monkeypatch.setattr(StageSession, "call", read)
    session = StageSession(client, STAGES)
    q = '从布局到全局布线，追踪建立路径 "top/u[0]/Q" 到 out'
    assert session.ask(q) == DONE
    assert calls[-1] == dict(
        snapshot="place",
        to="global_route",
        task="path_trace",
        sections="pins,peaks,footprint,increments",
        **PATH,
    )
    assert session.trace(list(STAGES), **PATH) == DONE
    assert calls[0] == calls[1]
    assert (
        compile_inspection(
            "place -> global_route setup trace top/u[0]/Q -> out", STAGES
        )["to"]
        == "g"
    )
    assert not compile_inspection(q + "，并执行", STAGES)
    with pytest.raises(ValueError):
        session.trace(["place", "place"], **PATH)
    with pytest.raises(ValueError):
        session.trace(["place"], **PATH, supplements={"place": "stale"})
    stage = ["--stage", "place=p", "--stage", "global_route=g"]
    assert main(stage + ["--question", q, "--answer-only"]) == 0
    assert json.loads(capsys.readouterr().out) == {"answer": DONE["answer"]}
    file = tmp_path / "job"
    assert main(stage + ["--question", q, "--fresh", str(file)]) == 1
    assert not file.exists()


def test_recovery_and_supplement_binding(tmp_path, monkeypatch):
    client = EdaAiClient()
    job = tmp_path / "job.json"
    calls = []
    reads = []

    def read(self, arguments):
        reads.append(arguments)
        if "timing" in arguments:
            assert arguments["timing"] == "trace-0"
            assert self.supplements["trace-0"] == "p-query-" + calls[-1]["request_id"]
            assert "to_timing" not in arguments
            return DONE
        return PARTIAL

    monkeypatch.setattr(StageSession, "call", read)

    def post(path, data):
        assert path == "/snapshots/p/timing-queries"
        assert data["from_pin"] == PATH["startpoint"] and data["to_pin"] == "out"
        assert (
            data["request_id"]
            == json.loads(job.read_bytes())["jobs"]["place"]["request_id"]
        )
        calls.append(data)
        if len(calls) == 1:
            raise EdaAiError("reply lost")
        sid = "p-query-" + data["request_id"]
        return dict(
            snapshot_id=sid,
            parent_snapshot_id="p",
            run=dict(task_id=sid, project_id="eda-ai-timing-query", run_id="run-1"),
        )

    states = iter(["queued", "succeeded", "succeeded"])

    def resume(ticket, *, wait_seconds, import_result):
        assert ticket["run"]["run_id"] == "run-1" and import_result
        return dict(status=next(states))

    monkeypatch.setattr(client, "_post", post)
    monkeypatch.setattr(client, "resume_endpoint", resume)

    def run(stages=STAGES):
        return analyze_path(client, stages, **PATH, journal=job, mode="missing")

    with pytest.raises(EdaAiError):
        run()
    with pytest.raises(ValueError, match="original explicit command"):
        resume_path(client, job)
    assert len(calls) == 1
    with pytest.raises(ValueError):
        run(dict(reversed(list(STAGES.items()))))
    assert run()["status"] == "pending"
    assert run()["answer"] == DONE["answer"]
    with pytest.raises(ValueError, match="different service"):
        resume_path(EdaAiClient(data_url="http://localhost:9998"), job)
    assert resume_path(client, job)["runs"] == {"place": "run-1"}
    assert len(calls) == 2 and calls[0] == calls[1]
    job.write_text('{"unrelated":true}')
    with pytest.raises(ValueError):
        run()
    assert job.read_text() == '{"unrelated":true}'


def test_no_auto_retry_on_ambiguity_or_bad_evidence(tmp_path, monkeypatch):
    c = EdaAiClient()
    job = tmp_path / "job"
    for row in (
        DONE,
        dict(PARTIAL, missing=["place.unique_complete_path"]),
        dict(PARTIAL, missing=["place.no_directed_match"]),
    ):
        monkeypatch.setattr(StageSession, "call", lambda self, args: row)
        assert analyze_path(c, STAGES, **PATH, journal=job, mode="missing") == row
        assert not job.exists()
    for opts in (
        dict(check="both"),
        dict(sections="pins,pins"),
        dict(sections="unsupported"),
    ):
        with pytest.raises(ValueError):
            c.facts("s", "path_trace", **dict(PATH, **opts))


def test_minimal_trace_field_selection_and_verified_projection(
    tmp_path, monkeypatch, capsys
):
    from eda_ai_client.path_view import field_schema

    reads = []
    row = dict(stage="place", slack_ns=0.5, net_count=8, data_pin_names=["a", "b"])
    answer = dict(**PATH, stages=[row])

    def read(self, args):
        reads.append(args)
        return dict(DONE, answer=answer)

    monkeypatch.setattr(StageSession, "call", read)
    session = StageSession(EdaAiClient(), STAGES)
    schema = field_schema("stage,endpoint,net_count,evidence_ids", 1)
    report = session.trace(["place"], **PATH, schema=schema)
    assert reads[-1]["sections"] == "footprint"
    assert report["answer"] == dict(
        stage="place", endpoint="out", net_count=8, evidence_ids=["456"]
    )
    for fields in ("invalid", "slack_change_ns", "stage,stage", "net_count,"):
        with pytest.raises(ValueError):
            field_schema(fields, 1)
    with pytest.raises(ValueError):
        session.trace(["place"], **PATH, schema=schema, sections="pins")
    bad = dict(type="object", properties=dict(slack_ns=dict(type="integer")))
    with pytest.raises(ValueError):
        analyze_path(
            session.client,
            STAGES,
            **PATH,
            schema=bad,
            journal=tmp_path / "job",
            mode="fresh",
        )
    assert not (tmp_path / "job").exists() and len(reads) == 1
    row["net_count"] = False
    assert (
        session.trace(["place"], **PATH, schema=schema)["status"]
        == "needs_investigation"
    )
    row["net_count"] = 8
    answer.update(
        slack_change_ns=0.125,
        stages=[row, dict(row, stage="global_route", slack_ns=0.625)],
    )
    base = ["--stage", "place=p", "--stage", "global_route=g", "--answer-only"]
    assert (
        main(
            base
            + [
                "--question",
                "place -> global_route setup trace a -> out",
                "--fields",
                "slack_change_ns,slack_ns",
            ]
        )
        == 0
    )
    assert reads[-1]["sections"] == "timing"
    assert json.loads(capsys.readouterr().out)["answer"] == dict(
        slack_change_ns=0.125,
        stages=[
            dict(stage="place", slack_ns=0.5),
            dict(stage="global_route", slack_ns=0.625),
        ],
    )
    spec = tmp_path / "schema"
    spec.write_text(json.dumps(field_schema("net_count,data_pin_names", 2)))
    assert (
        main(base + ["--path", "a", "out", "--check", "setup", "--schema", str(spec)])
        == 0
    )
    assert reads[-1]["sections"] == "pins,footprint"
    assert json.loads(capsys.readouterr().out)["answer"]["stages"][1] == dict(
        stage="global_route", net_count=8, data_pin_names=["a", "b"]
    )


def test_directed_ticket_is_checked_before_import(monkeypatch):
    client = EdaAiClient()
    ticket = dict(
        directed=True, run={"run_id": "r"}, snapshot_id="s", parent_snapshot_id="base"
    )
    packet = dict(
        contract_version="0.2", scope={"run_id": "r"}, status="available", missing=[]
    )
    monkeypatch.setattr(client, "_get", lambda *a, **kw: packet)
    monkeypatch.setattr(
        client, "_post", lambda *a, **kw: pytest.fail("unexpected import")
    )
    for task, parent in (("other", "base"), ("s", "elsewhere"), (None, None)):
        packet["data"] = dict(
            task_id=task,
            parent_snapshot_id=parent,
            run_id="r",
            status="succeeded",
            snapshot_ids=[],
        )
        with pytest.raises(EdaAiError, match="identity mismatch"):
            client.resume_endpoint(ticket, import_result=True)


def test_import_busy_then_resume_with_smaller_view(tmp_path, monkeypatch, capsys):
    job = tmp_path / "job"
    posted = []
    row = dict(**PATH, stages=[dict(stage="place", slack_ns=0.1, source="directed")])

    def read(self, args):
        if "timing" in args:
            return dict(DONE, answer=row)
        return PARTIAL

    monkeypatch.setattr(StageSession, "call", read)

    def post(self, path, data, **kw):
        posted.append(path)
        if not path.endswith("/import"):
            task_id = "p-query-" + data["request_id"]
            return dict(
                snapshot_id=task_id,
                parent_snapshot_id="p",
                run=dict(task_id=task_id, project_id="eda-ai-timing-query", run_id="r"),
            )
        assert data["wait_seconds"] == 0
        state = dict(
            task_id=data["snapshot_id"],
            parent_snapshot_id="p",
            run_id="r",
            status="succeeded",
        )
        if len(posted) == 2:
            return dict(state, import_status="waiting_for_writer", snapshot_ids=[])
        return dict(state, snapshot_ids=[data["snapshot_id"]])

    def get(self, *args, **kwargs):
        key = json.loads(job.read_bytes())["jobs"]["place"]["request_id"]
        return dict(
            contract_version="0.2",
            scope={"run_id": "r"},
            status="available",
            missing=[],
            data=dict(
                run_id="r",
                status="succeeded",
                snapshot_ids=[],
                task_id="p-query-" + key,
                parent_snapshot_id="p",
            ),
        )

    monkeypatch.setattr(EdaAiClient, "_post", post)
    monkeypatch.setattr(EdaAiClient, "_get", get)
    assert (
        main(
            [
                "--stage",
                "place=p",
                "--check",
                "setup",
                "--path",
                "a",
                "b",
                "--fresh",
                str(job),
                "--fields",
                "stage,slack_ns",
                "--wait-seconds",
                "0",
            ]
        )
        == 2
    )
    pending = json.loads(capsys.readouterr().out)
    assert pending["status"] == "pending" and pending["execution_status"] == "succeeded"
    assert pending["import_status"] == "waiting_for_writer" and "answer" not in pending
    assert (
        main(["--resume", str(job), "--fields", "slack_ns", "--wait-seconds", "0"]) == 0
    )
    assert json.loads(capsys.readouterr().out)["answer"] == dict(slack_ns=0.1)
    assert posted == [
        "/snapshots/p/timing-queries",
        "/timing-queries/r/import",
        "/timing-queries/r/import",
    ]


def test_bound_reader_cost_and_authority(monkeypatch):
    calls = []
    row = dict(
        **PATH,
        stages=[
            dict(stage="place", slack_ns=0.25),
            dict(stage="global_route", slack_ns=0.1),
        ],
    )

    def read(self, args):
        calls.append(args)
        return dict(DONE, answer=row)

    monkeypatch.setattr(StageSession, "call", read)
    session = StageSession(EdaAiClient(), STAGES)
    order = list(STAGES)
    reader = session.path_reader(order, **PATH)
    order.reverse()
    spec = reader.tool()
    assert set(spec["parameters"]["properties"]) == {"fields"}
    assert PATH["startpoint"] not in json.dumps(spec)
    assert reader.call({"fields": []})["status"] == "needs_investigation"
    for args in (
        dict(fields=["slack_ns"], endpoint="x"),
        dict(fields=["slack_ns", "slack_ns"]),
        dict(fields=["run"]),
        dict(fields="slack_ns"),
    ):
        with pytest.raises(ValueError):
            reader.call(args)
    with pytest.raises(ValueError):
        session.path_reader(["place"], **dict(PATH, check="both"))
    assert not calls
    result = reader.call({"fields": ["slack_ns"]})
    assert result["status"] == "needs_investigation" and "answer" not in result
    assert result["evidence"]["answer"] == dict(stages=row["stages"])
    assert calls == [
        dict(
            snapshot="place",
            to="global_route",
            task="path_trace",
            sections="timing",
            **PATH,
        )
    ]
