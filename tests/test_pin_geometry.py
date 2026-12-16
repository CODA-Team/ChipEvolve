"""Scoped plans, no POST on read or resume, and verified native positions."""

from copy import deepcopy

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, read_sheet
from eda_ai_client.pin_geometry import pin_answer
from .test_power import RESPONSE, SCOPE
from .test_sheet import Client

NAME = "bank/a[3]/Q[2]"
ARGS = dict(name=NAME, object_id="iterm:123", request_id="key")
TICKET = dict(ARGS, snapshot_id="s", run_id="run-1", request_sha256="a" * 64)
SCHEMA = dict(
    type="object",
    properties={
        k: dict(type=t)
        for k, t in zip(
            ("x_um", "y_um", "orientation", "net"),
            ("number", "number", "string", "string"),
        )
    },
)
QUESTION = (
    f"Get the native getAvgXY block coordinates for macro pin {NAME}, its parent orientation and connected net. "
    "Use native transformed geometry, not the local library pin shape. "
    'Return {"answer": ...} using the supplied schema. Names must retain hierarchy and bus indices.'
)


def test_planning_and_transfer_never_executes():
    c = Client()
    template = dict(id="pin", question=QUESTION, answer_schema=SCHEMA)
    spec = dict(stages=["place", "global_route"], current="place", reports=[template])
    result = read_sheet(c, "r", certified=spec)
    plan = dict(
        status="needs_analysis",
        stage="place",
        operation="pin-engineering",
        options=dict(name=NAME),
    )
    assert result["results"]["pin"] == plan
    assert (
        read_sheet(c, "r", certified=[template])["results"]["pin"]["status"]
        == "needs_investigation"
    )
    replacement = QUESTION.replace(NAME, "new/Q[4]")
    assert read_sheet(c, "r", [replacement], certified=spec)["results"]["1"] == dict(
        plan, options=dict(name="new/Q[4]")
    )
    for bad in (
        replacement + " Explain why.",
        replacement.replace("block", "local"),
        replacement.replace("net.", "net in nm."),
        replacement.replace("macro pin", "port"),
    ):
        assert (
            read_sheet(c, "r", [bad], certified=spec)["results"]["1"]["status"]
            == "needs_investigation"
        )
    for schema in (
        dict(SCHEMA, required=["net"]),
        dict(SCHEMA, additionalProperties=True),
        dict(SCHEMA, properties=dict(SCHEMA["properties"], net=dict(type="number"))),
    ):
        bad = dict(spec, reports=[dict(template, answer_schema=schema)])
        assert (
            read_sheet(c, "r", certified=bad)["results"]["pin"]["status"]
            == "needs_investigation"
        )
    duplicate = dict(spec, reports=[template, dict(template, id="other")])
    assert (
        read_sheet(c, "r", [replacement], certified=duplicate)["results"]["1"]["status"]
        == "needs_investigation"
    )
    short = [
        f'布局 宏引脚 "{NAME}" 的原生坐标、方向和连接网',
        f"place getAvgXY of macro pin {NAME}",
    ]
    rows = read_sheet(
        c, "r", short + [short[0] + "并解释原因", "getAvgXY of macro pin a/b"]
    )["results"]
    assert rows["1"] == rows["2"] == plan
    assert rows["3"]["status"] == rows["4"]["status"] == "needs_investigation"
    assert not c.reads


def response():
    return dict(
        contract_version="0.2",
        tool="pin_engineering",
        status="available",
        missing=[],
        scope=SCOPE,
        evidence=deepcopy(RESPONSE["evidence"]),
        data=dict(
            snapshot=SCOPE,
            snapshot_id="s",
            execution_status="succeeded",
            object_facts_source=dict(
                snapshot=SCOPE,
                database=[dict(category="raw_design_database", sha256="d" * 64)],
            ),
            request_id="key",
            request_sha256=TICKET["request_sha256"],
            run_id="run-1",
            pin=dict(
                name=NAME,
                object_id=ARGS["object_id"],
                parent_id="inst:5",
                net="n[3]",
                orientation="R90",
                dbu_per_micron=2000,
                position_basis="OpenDB dbITerm.getAvgXY",
            ),
            position_dbu=[-20, 0],
            position_um=[-0.01, 0],
            position_success=True,
        ),
    )


def test_only_submit_creates_a_job(monkeypatch):
    c = EdaAiClient()
    posted = []
    packet = response()

    def post(path, body, **kw):
        posted.append((path, body, kw))
        return dict(packet, data=dict(snapshot_id="s", ticket=TICKET))

    def get(base, path, query, timeout):
        assert path == posted[0][0] and timeout >= 135
        assert query == dict(
            {k: v for k, v in TICKET.items() if k != "snapshot_id"}, wait_seconds=120
        )
        return packet

    monkeypatch.setattr(c, "_post", post)
    monkeypatch.setattr(c, "_get", get)
    assert c.submit_pin_geometry("s", **ARGS) == TICKET
    assert c.resume_pin_geometry(TICKET, wait_seconds=120)["answer"] == dict(
        x_um=-0.01, y_um=0, orientation="R90", net="n[3]"
    )
    for bad in (
        dict(scene="wrong"),
        dict(object_id="bterm:123"),
        dict(run_id=""),
        dict(request_sha256=""),
    ):
        with pytest.raises(ValueError):
            c.resume_pin_geometry(dict(TICKET, **bad))
    packet.update(status="partial", missing=["position_um"])
    data = packet["data"]
    data.pop("position_dbu")
    data.pop("position_um")
    data["position_success"] = False
    assert pin_answer(TICKET, packet)["status"] == "unavailable"
    data.pop("position_success")
    data.update(execution_status="running")
    assert pin_answer(TICKET, packet)["status"] == "pending"
    assert posted == [("/snapshots/s/analyses/pin-engineering", ARGS, {})]


@pytest.mark.parametrize(
    "bad",
    [
        "scope",
        "tool",
        "database",
        "duplicate",
        "id",
        "net",
        "scale",
        "dbu",
        "um",
        "success",
        "key",
    ],
)
def test_reject_wrong_evidence_or_units(bad):
    msg = response()
    data = msg["data"]
    changes = {
        "scope": (msg, "scope", dict(SCOPE, run_id="other")),
        "tool": (msg, "tool", "instance_power"),
        "database": (data, "object_facts_source", None),
        "duplicate": (msg, "evidence", msg["evidence"] * 2),
        "id": (data["pin"], "object_id", "iterm:456"),
        "net": (data["pin"], "net", None),
        "scale": (data["pin"], "dbu_per_micron", 1000),
        "dbu": (data, "position_dbu", [-20, False]),
        "um": (data, "position_um", [-0.01, float("nan")]),
        "success": (data, "position_success", False),
        "key": (data, "request_id", "other"),
    }
    where, k, val = changes[bad]
    where[k] = val
    with pytest.raises(EdaAiError):
        pin_answer(TICKET, msg)


def test_power_transfer_keeps_the_approved_role_and_stage():
    text = (
        "Run native report_power -instances with -format json -digits 9 for macro bank/A "
        "at global_route using the original clock/RC analysis."
    )
    schema = dict(
        type="object",
        properties={
            k + "_w": dict(type="number")
            for k in ("internal", "switching", "leakage", "total")
        },
    )
    spec = dict(
        stages=["global_route", "place"],
        current="place",
        reports=[dict(id="power", question=text, answer_schema=schema)],
    )
    new = text.replace("bank/A", "bank/B[0]")
    rows = read_sheet(
        Client(),
        "r",
        [new, new.replace("macro", "cell"), new.replace("global_route", "place")],
        certified=spec,
    )["results"]
    assert rows["1"] == dict(
        status="needs_analysis",
        operation="instance-power",
        stage="global_route",
        options=dict(name="bank/B[0]"),
    )
    assert rows["2"]["status"] == rows["3"]["status"] == "needs_investigation"
