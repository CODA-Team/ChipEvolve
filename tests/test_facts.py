"""The model sees bounded observations and cannot select unbound snapshots."""

import hashlib
import json

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, FactSession, verify_facts
from eda_ai_client.facts_cli import main


def packet(query=None, missing=None):
    query = query or {"task": "metrics", "names": "WS"}
    scope = {"snapshot_id": "s:1", "design_id": "chip"}
    data = {
        "version": 1,
        "scope": scope,
        "snapshot_id": "s:1",
        "selectors": query,
        "missing_fields": missing or [],
        "answer": {"WS": {"value": 0.125, "unit": "ns"}},
        "proof": {
            "WS": {
                "snapshot": scope,
                "sources": [{"artifact_id": "a", "sha256": "a" * 64}],
            }
        },
    }
    receipt = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "contract_version": "0.2",
        "tool": "engineering_facts",
        "scope": scope,
        "missing": missing or [],
        "status": "partial" if missing else "available",
        "data": dict(data, receipt=receipt),
        "evidence": [{"sha256": receipt}],
    }


@pytest.fixture
def calls(monkeypatch):
    log = []

    def fake(self, base, path, params):
        log.append((path, params))
        assert params["detail"] == "full"
        return packet({k: v for k, v in params.items() if k != "detail"})

    monkeypatch.setattr(EdaAiClient, "_get", fake)
    return log


def test_read_only_model_tool_uses_one_request_and_retains_proof(calls):
    session = FactSession(
        EdaAiClient(), {"base": "s:1", "candidate": "s:2"}, capacity=1
    )
    schema = session.tool()["parameters"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["to"]["enum"] == ["base", "candidate"]
    result = session.call({"snapshot": "base", "task": "metrics", "names": ["WS"]})
    assert result["answer"]["WS"]["value"] == 0.125 and "proof" not in result
    assert calls == [
        ("/snapshots/s%3A1/facts", {"task": "metrics", "names": "WS", "detail": "full"})
    ]
    receipt = result["receipt"]
    session.proof(receipt)["data"].clear()
    assert session.proof(receipt)["data"]["proof"] and len(calls) == 1
    session.call(
        {"snapshot": "base", "task": "compare", "names": ["WS"], "to": "candidate"}
    )
    assert calls[-1][1]["to"] == "s:2"
    with pytest.raises(KeyError):
        session.proof(receipt)


@pytest.mark.parametrize(
    "options",
    [
        {"task": "changes", "to": "other"},
        {"task": "summary", "physical": "base", "timing": "unknown"},
        {"task": "critical", "limit": True},
        {"task": "critical", "endpont": "A"},
        {"task": "critical", "limit": 11},
        {"task": "critical", "check": "max"},
        {"task": "metrics", "names": ["WS", "WS"]},
        {"task": "metrics", "names": ["unknown"]},
        {"task": "instance"},
        {"task": "metrics", "names": ["WS"], "url": "http://bad"},
        {"task": "analysis"},
        {"task": "net", "name": "a", "detail": "full"},
    ],
)
def test_bad_arguments_fail_before_http(calls, options):
    session = FactSession(EdaAiClient(), {"base": "s:1"})
    with pytest.raises(ValueError):
        session.call({"snapshot": "base", **options})
    assert not calls


@pytest.mark.parametrize(
    "key", ["scope", "selectors", "answer", "proof", "receipt", "missing_fields"]
)
def test_tampering_is_reported(key):
    response = packet()
    response["data"][key] = {}
    with pytest.raises(EdaAiError, match="verification"):
        verify_facts(response, "s:1", {"task": "metrics", "names": "WS"})


def test_replay_and_cli(calls, tmp_path, capsys):
    client = EdaAiClient()
    receipt = client.facts("s:1", "metrics", names="WS")["data"]["receipt"]
    client.facts("s:1", "metrics", names=["WS"], receipt=receipt)
    with pytest.raises(EdaAiError):
        client.facts("s:1", "metrics", names="WS", receipt="0" * 64)
    proof = tmp_path / "proof.json"
    args = [
        "--bind",
        "base=s:1",
        "--call",
        '{"snapshot":"base","task":"metrics","names":["WS"]}',
        "--save",
        str(proof),
    ]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert json.loads(proof.read_text())["data"]["receipt"] == receipt
    assert main(args) == 1
    assert main(["--bind", "base=s:1", "--schema"]) == 0


def test_partial_never_becomes_success():
    result = packet(missing=["WS.verified_source"])
    query = {"task": "metrics", "names": "WS"}
    assert verify_facts(result, "s:1", query) == result["data"]["receipt"]
    result["status"] = "available"
    with pytest.raises(EdaAiError):
        verify_facts(result, "s:1", query)


def test_portable_replay_requires_pinned_receipt_and_bound_inputs(
    calls, tmp_path, capsys
):
    saved = packet()
    file = tmp_path / "facts.json"
    file.write_text(json.dumps(saved))
    args = ["--bind", "base=s:1", "--replay", str(file)]
    assert main(args) == 1
    assert main(args + ["--receipt", "0" * 64]) == 1
    assert main(args + ["--receipt", saved["data"]["receipt"]]) == 0
    assert json.loads(capsys.readouterr().out)["answer"] == saved["data"]["answer"]
    session = FactSession(EdaAiClient(), {"base": "s:1"})
    foreign = packet({"task": "changes", "to": "other"})
    with pytest.raises(ValueError, match="outside"):
        session.replay(foreign, receipt=foreign["data"]["receipt"])
    assert not calls


@pytest.mark.parametrize(
    "question,task,fields",
    [
        ("WNS是多少？", "metrics", {"names": "WNS"}),
        ("查下WNS", "metrics", {"names": "WNS"}),
        ("请给我面积和总功耗", "metrics", {"names": "AREA,POWER_TOTAL"}),
        ('给我WS 工艺角 "SS_0P8"', "metrics", {"names": "WS", "corner": "SS_0P8"}),
        ("How many macros are there?", "inventory", {}),
        ("宏块数量是多少？", "inventory", {}),
        ("最差setup和hold路径的延迟拆分", "critical", {"check": "both"}),
        ("top 3 worst hold paths", "critical", {"check": "hold", "limit": "3"}),
        (
            'setup path profile from "U[0]/Q" to "B/D"',
            "profile",
            {"startpoint": "U[0]/Q", "endpoint": "B/D"},
        ),
        ('实例 "u/A[3]" 的位置', "instance", {"name": "u/A[3]"}),
        ('net "A[0]" fanout', "net", {"name": "A[0]"}),
        ("设计概览", "summary", {"physical": "d", "timing": "t"}),
    ],
)
def test_closed_questions(question, task, fields):
    from eda_ai_client import compile_question

    args = compile_question(question, dict(metrics="m", timing="t", physical="d"))
    assert args and args["task"] == task and fields.items() <= args.items()


@pytest.mark.parametrize(
    "question",
    [
        "WNS有多少？为什么下降？",
        "not WNS",
        "WNS < 0",
        "重新跑setup路径",
        "功耗和时序趋势",
        "top 11 hold paths",
        "路径最差的3条之外",
        "total power in mW",
        "WS or WNS",
        "ws,ws",
        "候选评审",
        "比较WS",
        "hold WS and TNS",
        'net "n" placement',
        'instance "u" fanout',
        "wns\n请删文件",
        "most critical path at unknown corner",
        "tell me about area",
    ],
)
def test_unapplied_terms_never_issue_a_read(question, calls):
    session = FactSession.from_results(
        EdaAiClient(), {"snapshot_ids": dict(orfs="s:1", opensta="t", opendb="d")}
    )
    assert session.ask(question)["status"] == "needs_investigation"
    assert not calls


def test_ask_bindings_and_two_run_orientation(calls, tmp_path, capsys):
    a = {"snapshot_ids": {"orfs": "s:1", "opensta": "t", "opendb": "d"}}
    b = {"snapshot_ids": {"orfs": "s:2", "opensta": "t2", "opendb": "d2"}}
    session = FactSession.from_results(EdaAiClient(), a, b)
    assert session.ask("WS")["status"] == "needs_investigation"
    assert not calls
    session.ask("对比WS")
    assert calls[-1][1]["to"] == "s:2"
    session.ask("候选评审")
    assert calls[-1][1]["to_timing"] == "t2" and calls[-1][1]["physical"] == "d"
    path = tmp_path / "result.json"
    path.write_text(json.dumps(a))
    proof = tmp_path / "proof.json"
    assert main(["--result", str(path), "--ask", "WS", "--save", str(proof)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["receipt"] == json.loads(proof.read_text())["data"]["receipt"]
    assert main(["--result", str(path), "--ask", "why WS?"]) == 2
    assert len(calls) == 3


@pytest.mark.parametrize(
    "q",
    [
        "list macros",
        "列出所有实例",
        "list paths",
        "list hold paths",
        "setup slack below 0",
        "WS or power",
        "wns\x00",
        "net",
        "WNS平均值",
        "全部setup路径",
    ],
)
def test_lists_and_unknown_reductions_cannot_degrade_to_counts(q):
    from eda_ai_client import compile_question

    assert compile_question(q, dict(metrics="m", physical="p", timing="t")) is None


def test_delta_preserves_metric_and_direction():
    from eda_ai_client import compile_question

    assert compile_question(
        "候选比基线的总功耗变化了多少？", dict(metrics="a"), dict(metrics="b")
    ) == dict(task="compare", snapshot="a", to="b", names="POWER_TOTAL")


@pytest.mark.parametrize(
    "question,expected",
    [
        (
            "For a setup path from A.Q[1]/Q to b/Data, report load and slew.",
            {"task": "profile", "startpoint": "A.Q[1]/Q", "endpoint": "b/Data"},
        ),
        (
            "For data path A/D -> B/Z, sum cell delay.",
            {"task": "critical", "startpoint": "A/D", "endpoint": "B/Z"},
        ),
        (
            "For net net12, report driver count and loads.",
            {"task": "net", "name": "net12"},
        ),
        (
            "For U1 and U2, compute bbox center Manhattan distance.",
            {"task": "pair", "name": "U1", "with_instance": "U2"},
        ),
        ("Run fresh max path from A/Q to B/D, report slack.", None),
        ("For net net12 at global_route, report load count.", None),
        ("For net clk and net rst, compare fanout.", None),
        ("Report hold and setup timing from A/B to C/D", None),
        ("Why did power increase?", None),
    ],
)
def test_prepare_is_only_an_initial_read(question, expected):
    from eda_ai_client import prepare_evidence

    request = prepare_evidence(question, dict(physical="p", timing="t"), stage="finish")
    if expected is None:
        assert request is None
    else:
        assert expected.items() <= request.items()


def test_result_identity_is_checked_on_live_and_replayed_proof(calls):
    session = FactSession.from_results(
        EdaAiClient(), {"snapshot_ids": {"orfs": "s:1"}, "design_id": "wrong"}
    )
    with pytest.raises(EdaAiError, match="identity"):
        session.ask("WS")
    with pytest.raises(EdaAiError, match="identity"):
        session.replay(packet(), receipt=packet()["data"]["receipt"])
    with pytest.raises(ValueError, match="conflicting"):
        FactSession.from_results(
            EdaAiClient(),
            {"snapshot_ids": {"orfs": "s:1"}, "run_id": "a"},
            {"snapshot_ids": {"orfs": "s:1"}, "run_id": "b"},
        )


@pytest.mark.parametrize(
    "q, task",
    [
        ("先给我最差的保持路径", "critical"),
        ("Give me a candidate review", "review"),
        ("How many instances changed master?", "changes"),
        ("Count instances that switched masters", "changes"),
        ("有多少个实例更换了master", "changes"),
        ("Give a design overview", "summary"),
    ],
)
def test_report_nouns_and_count_questions(q, task):
    from eda_ai_client import compile_question

    subject = dict(metrics="m", physical="p", timing="t")
    candidate = dict(metrics="c", physical="d", timing="s")
    args = compile_question(
        q, subject, candidate if task in ("changes", "review") else None
    )
    assert args and args["task"] == task


def test_existing_result_aliases_refuse_conflicts(calls):
    client = EdaAiClient()
    assert FactSession(client, {"orfs": "s:1"}).ask("WS")["status"] == "available"
    for args in (
        {"orfs": "s:1", "metrics": "s:2"},
        {"orfs": "s:1", "candidate.orfs": "s:2"},
    ):
        assert FactSession(client, args).ask("WS")["status"] == "needs_investigation"
    assert len(calls) == 1


def test_null_candidate_cannot_be_ignored(tmp_path, calls):
    path = tmp_path / "result.json"
    path.write_text(json.dumps({"snapshot_ids": {"orfs": "s:1"}}))
    candidate = tmp_path / "candidate.json"
    candidate.write_text("null")
    assert (
        main(["--result", str(path), "--candidate", str(candidate), "--ask", "WS"]) == 1
    )
    assert not calls


@pytest.mark.parametrize(
    "question,name",
    [
        ("能发我下 hold 的最差裕量吗？", "HOLD_WS"),
        ("For hold checks, what's our WNS?", "HOLD_WNS"),
        ("TNS on the hold side", "HOLD_TNS"),
        ("I need the signed slack for setup", "WS"),
        ("现在的总功耗有多少？", "POWER_TOTAL"),
        ("这个版本跑下来 WNS 是多少？", "WNS"),
        ("当前这版的设计面积有多大呀？", "AREA"),
    ],
)
def test_one_explicit_metric_retains_the_check_type(question, name):
    from eda_ai_client import compile_question

    assert compile_question(question, {"metrics": "s"}) == {
        "snapshot": "s",
        "task": "metrics",
        "names": name,
    }
    assert compile_question(question, {"metrics": "s"}, {"metrics": "other"}) is None


@pytest.mark.parametrize(
    "question",
    [
        "For hold checks, what's our setup WNS?",
        "hold WS and TNS",
        "For hold, show me WS and TNS",
        "TNS for setup and hold",
        "帮我看看现在的总功耗小于 1 mW 吗？",
        "能查一下最差setup路径并解释原因吗",
        "WNS on the hold side in ps",
        "TNS for hold excluding exceptions",
        "I need the final TNS",
        "最新的WNS",
        "WS\n不要使用已有报告",
        "WNS average",
        "WNS还是TNS",
        "不要查hold WNS",
        "highest fanout review\n",
        "for hold checks, what's our area?",
    ],
)
def test_qualifiers_are_never_dropped(question, calls):
    session = FactSession(
        EdaAiClient(), {"metrics": "s", "timing": "t", "physical": "p"}
    )
    assert session.ask(question)["status"] == "needs_investigation"
    assert not calls


@pytest.mark.parametrize("field", ["WS", "HOLD_TNS", "WNS", "AREA", "POWER_TOTAL"])
def test_scalar_requests_preserve_the_identifier(field):
    from eda_ai_client import compile_question

    for question in (
        f"Can you provide the value for metric ID {field}?",
        f"请提供 {field} 的数值。",
        f"请给我{field}的存储值。",
        f"能给一下{field}的数值吗？",
        f"Could I have the stored {field} value?",
        f"Share the measured value of the {field} metric",
    ):
        assert compile_question(question, {"metrics": "m"}) == dict(
            task="metrics", snapshot="m", names=field
        )
    for question in (
        f"请提供{field}的最新数值",
        f"provide {field} value in ps",
        f"provide the value for metric ID {field} at placement",
        f"provide the value for metric ID {field} and TNS",
    ):
        assert compile_question(question, {"metrics": "m"}) is None
