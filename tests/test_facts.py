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
