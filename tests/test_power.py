"""Explicit power analysis saves one ticket and resumes it without resubmission."""

import json
from copy import deepcopy
import pytest
from eda_ai_client import EdaAiClient, EdaAiError
from eda_ai_client.power import main, power_answer

TICKET = dict(
    snapshot_id="s",
    name=r"hier/u\[1\]",
    request_id="request-42",
    run_id="run-1",
    request_sha256="a" * 64,
)
SCOPE = dict(
    design_id="d", revision_id="rev", snapshot_id="s", stage="finish", run_id="original"
)
POWER = dict(internal=0.4, switching=0.1, leakage=0, total=0.5)
RESPONSE = dict(
    contract_version="0.2",
    tool="instance_power",
    status="available",
    missing=[],
    scope=SCOPE,
    data=dict(
        snapshot=SCOPE,
        **{k: v for k, v in TICKET.items() if k != "name"},
        instance=dict(name=TICKET["name"], object_id="i"),
        scene=None,
        execution_status="succeeded",
        unit="W",
        power_w=POWER,
    ),
    evidence=[
        dict(
            run_id="run-1",
            artifact_id="a",
            size_bytes=4,
            metadata={"report": "native"},
            kind="analysis_report",
            sha256="1" * 64,
        )
    ],
)


def test_submit_ack_then_poll_only(monkeypatch, tmp_path, capsys):
    posted = []

    def post(self, path, payload, **kw):
        posted.append((path, payload, kw))
        return dict(
            contract_version="0.2",
            tool="instance_power",
            scope=SCOPE,
            status="available",
            missing=[],
            data=dict(snapshot_id="s", ticket=TICKET),
        )

    monkeypatch.setattr(EdaAiClient, "_post", post)
    ticket = tmp_path / "ticket.json"
    waits = []

    def get(self, url, path, params, *, timeout):
        assert json.loads(ticket.read_text()) == TICKET
        assert params["name"] == TICKET["name"] and params["run_id"] == "run-1"
        assert path == "/snapshots/s/analyses/instance-power"
        waits.append(timeout)
        if len(waits) > 1:
            return RESPONSE
        pending = deepcopy(RESPONSE)
        del pending["data"]["power_w"]
        pending["data"]["execution_status"] = "queued"
        pending.update(status="partial", missing=["power_w"], evidence=[])
        return pending

    monkeypatch.setattr(EdaAiClient, "_get", get)
    args = [
        "--snapshot",
        "s",
        "--name",
        TICKET["name"],
        "--request-id",
        "request-42",
        "--save",
        str(ticket),
    ]
    assert main(args) == 2
    reply = json.loads(capsys.readouterr().out)
    assert reply["status"] == "pending" and "answer" not in reply
    assert main(args + ["--scene", "other"]) == 1
    assert main(["--resume", str(ticket), "--wait-seconds", "120"]) == 0
    end = json.loads(capsys.readouterr().out)
    assert end["answer"] == {k + "_w": v for k, v in POWER.items()}
    assert end["artifact_id"] == "a" and end["sha256"] == "1" * 64
    assert main(args + ["--answer-only"]) == 0
    assert json.loads(capsys.readouterr().out) == {"answer": end["answer"]}
    assert waits == [75, 135, 75]
    assert posted == [
        (
            "/snapshots/s/analyses/instance-power",
            dict(name=TICKET["name"], request_id="request-42"),
            {},
        )
    ]
    EdaAiClient().create_analysis("s", "instance-power", dict(name="x"))
    assert posted[-1][2] == dict(timeout=135)


@pytest.mark.parametrize("status", ["failed", "timed_out", "lost", "cancelled"])
def test_failed_jobs_are_not_pending(status):
    msg = deepcopy(RESPONSE)
    msg.update(status="partial", missing=["power_w"])
    msg["data"]["execution_status"] = status
    with pytest.raises(EdaAiError):
        power_answer(TICKET, msg)
    del msg["data"]["power_w"]
    result = power_answer(TICKET, msg)
    assert "answer" not in result and result["status"] == "failed"


@pytest.mark.parametrize(
    "bad",
    [
        dict(unit="mW"),
        dict(request_id="other"),
        dict(snapshot_id="other"),
        dict(instance=dict(name="name")),
        dict(scene="changed"),
        dict(power_w=None),
        dict(power_w=dict(POWER, internal=float("nan"))),
        dict(power_w=dict(POWER, total=False)),
    ],
)
def test_mismatched_or_invalid_values(bad):
    msg = deepcopy(RESPONSE)
    msg["data"].update(bad)
    with pytest.raises(EdaAiError):
        power_answer(TICKET, msg)


def test_evidence_and_ticket_are_required(monkeypatch):
    msg = deepcopy(RESPONSE)
    msg["evidence"][0]["sha256"] = "broken"
    with pytest.raises(EdaAiError):
        power_answer(TICKET, msg)

    def never(*args, **kw):
        pytest.fail("no request expected")

    monkeypatch.setattr(EdaAiClient, "_get", never)
    monkeypatch.setattr(EdaAiClient, "_post", never)
    c = EdaAiClient()
    for bad in (
        dict(request_id=""),
        dict(run_id=None),
        dict(route="/other"),
        dict(request_sha256="bad"),
        dict(scene=""),
    ):
        with pytest.raises(ValueError):
            c.resume_instance_power(dict(TICKET, **bad))
    for wait in (121, -1, 0.5, True):
        with pytest.raises(ValueError):
            c.resume_instance_power(TICKET, wait_seconds=wait)
    with pytest.raises(ValueError):
        c.submit_instance_power("s", name="x", request_id="")


def test_persist_before_lost_reply_and_repeat_without_post(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "job"
    args = ["--snapshot", "s", "--name", "u", "--save", str(path)]
    calls = []

    def submit(self, snapshot_id, **request):
        calls.append(request)
        assert json.loads(path.read_bytes())["request_id"] == request["request_id"]
        if len(calls) == 1:
            raise EdaAiError("lost reply")
        return dict(TICKET, **request)

    def resume(self, ticket, *, wait_seconds):
        assert ticket == json.loads(path.read_bytes())
        return dict(status="pending")

    monkeypatch.setattr(EdaAiClient, "submit_instance_power", submit)
    monkeypatch.setattr(EdaAiClient, "resume_instance_power", resume)
    assert main(args) == 1
    before = path.read_bytes()
    assert main(["--resume", str(path)]) == 1
    assert main(args + ["--url", "http://other"]) == 1
    assert main(args + ["--name", "different"]) == 1
    assert len(calls) == 1 and path.read_bytes() == before
    assert main(args) == 2
    assert main(args) == 2
    assert len(calls) == 2 and calls[0] == calls[1]
    assert main(args + ["--request-id", "different"]) == 1
    assert main(["--resume", str(path)]) == 2
    assert len(calls) == 2
    path.write_text('{"unrelated":true}')
    assert main(args) == 1 and path.read_text() == '{"unrelated":true}'


def test_power_questions_only_plan(monkeypatch):
    from eda_ai_client import StageSession

    def never(*args, **kwargs):
        pytest.fail("a plan must not reach a service")

    monkeypatch.setattr(EdaAiClient, "_request_bytes", never)
    stages = {"global_route": "id", "place": "p"}
    s = StageSession(EdaAiClient(), stages, current="global_route")
    name = "top.unit[2]/ram_0"
    plan = dict(
        status="needs_analysis",
        operation="instance-power",
        stage="global_route",
        options={"name": name},
    )
    for q in (
        f'实例 "{name}" 的功耗是多少？',
        f"全局布线 宏单元 {name} 的功耗",
        f"global_route power for macro {name}",
    ):
        assert s.ask(q) == plan
    assert (
        StageSession(EdaAiClient(), stages).ask(f"实例 {name} 的功耗")["status"]
        == "needs_investigation"
    )
    for text in (
        " and compare to place",
        " at slow",
        " in mW",
        " and total chip power",
    ):
        assert s.ask("power of instance a" + text)["status"] == "needs_investigation"
    schema = dict(
        type="object", properties={k + "_w": {"type": "number"} for k in POWER}
    )
    q = f"Run native report_power -instances with -format json -digits 9 for macro {name} at global_route using the original clock/RC analysis."
    assert s.report(q, schema) == plan
    assert (
        s.report(
            f"report_power -instances {name} -format json -digits 9 at global_route",
            schema,
        )
        == plan
    )
    assert s.ask(q)["status"] == "needs_investigation"
    for bad in (
        q + " Explain.",
        q.replace("9", "6"),
        q.replace("global_route", "finish"),
        q.replace("original", "ideal"),
    ):
        assert s.report(bad, schema)["status"] == "needs_investigation"
    for bad in (
        dict(schema, required=["total_w"]),
        dict(schema, properties={}),
        dict(schema, additionalProperties=True),
    ):
        assert s.report(q, bad)["status"] == "needs_investigation"
