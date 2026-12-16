"""Exercise the installed SDK with scoped transport responses, including bad proofs."""

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from eda_ai_client import EdaAiClient, EdaAiError

from query_agent.adapters.investigation.questions import StoredQuestions
from query_agent.domain.investigation import FixedScope, InvestigationState
from query_agent.interfaces import investigation_cli
from query_agent.interfaces.cli import main


def identity(sid: str) -> dict[str, str]:
    return dict(
        snapshot_id=sid,
        run_id="run-" + sid,
        design_id="gcd",
        revision_id="v",
        stage="finish",
    )


def packet(selectors: dict[str, str], fault: str | None) -> dict[str, Any]:
    paired = "to" in selectors
    proof: dict[str, Any] = {}
    answer: dict[str, Any] = {}
    for sid, role, ws, power in [
        ("a", "baseline", 0.04, 0.002232),
        ("b", "candidate", 0.039, 0.002227),
    ]:
        rows: dict[str, Any] = {}
        for name in selectors["names"].split(","):
            key, value, unit = {
                "POWER_TOTAL": ("finish__power__total", power, "W"),
                "WS": ("finish__timing__setup__ws", ws, "ns"),
            }[name]
            corner = "ff" if fault == "corner" and sid == "b" else "tt"
            rows[name] = dict(
                value=value, unit="mW" if fault == "unit" else unit, corner=corner
            )
            proof[(role + "." if paired else "") + name] = dict(
                snapshot=identity(sid),
                raw_key=key,
                raw_value=value,
                authoritative_source="measurement",
                sources=[]
                if fault == "source"
                else [dict(artifact_id="source", sha256="a" * 64)],
                evaluation_conditions=dict(
                    corner=corner, condition_id="c", objective_id="o"
                ),
            )
        if not paired:
            answer = rows
            break
        answer[role] = rows
    if paired:
        answer["candidate_minus_baseline"] = {
            k: (
                0
                if fault == "delta"
                else answer["candidate"][k]["value"] - answer["baseline"][k]["value"]
            )
            for k in answer["baseline"]
        }
    missing = ["POWER_TOTAL"] if fault == "missing" else []
    data: dict[str, Any] = dict(
        version=1,
        scope=identity("a"),
        snapshot_id="a",
        selectors=selectors,
        answer=answer,
        proof=proof,
        missing_fields=missing,
    )
    receipt = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    data["receipt"] = receipt
    return dict(
        tool="engineering_facts",
        contract_version="0.2",
        scope=data["scope"],
        status="partial" if missing else "available",
        missing=missing,
        data=data,
        evidence=[dict(sha256=receipt)],
    )


def setup_cli(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    paired: bool,
    fault: str | None = None,
) -> tuple[list[str], Mock]:
    def resolve(*, snapshot_id: str, origin: str) -> dict[str, Any]:
        assert origin == "all"
        return dict(data=dict(snapshot=identity(snapshot_id), fact_domains=["metrics"]))

    def read(sid: str, task: str, **kwargs: str) -> dict[str, Any]:
        assert sid == "a" and task == ("compare" if paired else "metrics")
        assert kwargs.get("to") == ("b" if paired else None)
        return packet(dict(task=task, **kwargs), fault)

    client = Mock(data_url="http://unused", timeout=30)
    client.resolve_scope.side_effect = resolve
    client.facts.side_effect = read
    monkeypatch.setattr(investigation_cli, "EdaAiClient", Mock(return_value=client))
    monkeypatch.setattr(
        investigation_cli,
        "run_model",
        Mock(side_effect=AssertionError("unexpected model call")),
    )
    monkeypatch.setattr(
        EdaAiClient,
        "facts",
        Mock(side_effect=AssertionError("unexpected online replay")),
    )
    args = [
        "--state-root",
        str(tmp_path),
        "--snapshot",
        "a",
        "--max-analyses",
        "0",
        "--output",
        "answer",
    ]
    if paired:
        args.extend(["--snapshot", "b"])
    return args, client


@pytest.mark.parametrize(
    ("question", "paired", "expected", "prefix"),
    [
        ("WS > 40 ps", False, False, "No"),
        ("建立裕量≥40皮秒", False, True, "是"),
        ("功耗至少降了 5 微瓦且建立裕量损失不超过 2 皮秒吗?", True, True, "是"),
        ("Did total power decrease by more than 5 microwatts?", True, False, "No"),
        ("功耗下降超过5微瓦或建立裕量损失不超过1ps", True, True, "是"),
    ],
)
def test_verdict_without_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    question: str,
    paired: bool,
    expected: bool,
    prefix: str,
) -> None:
    args, client = setup_cli(monkeypatch, tmp_path, paired)
    assert main(["investigate", question, *args, "--model", "codex"]) == 0
    view = json.loads(capsys.readouterr().out)
    client.facts.assert_called_once()
    assert view["status"] == "answered" and view["derivation"] == "ppa_check"
    assert view["answer"]["matched"] is expected
    assert view["answer"]["snapshot_ids"] == (["a", "b"] if paired else ["a"])
    path = tmp_path / "investigations" / view["investigation_id"] / "state.json"
    state = InvestigationState.model_validate_json(path.read_bytes())
    assert state.answer and state.answer.summary.startswith(prefix + " @tt")
    assert not state.skills and not state.analyses_used and state.tool_calls_used == 1
    assert state.answer.claims[0].evidence_ids == [view["evidence_id"]]
    assert investigation_cli.answer_view(state) == view
    assert view["answer"] == json.loads(state.answer.structured_answer_json or "")
    raw = json.loads(
        (tmp_path / "evidence" / (view["evidence_id"] + ".json")).read_bytes()
    )["data"]
    assert raw["receipt"] == view["receipt"] and "matched" not in raw["answer"]
    assert raw["answer"] == view["answer"]["measurements"]
    if paired:
        assert "Δ" in state.answer.summary
    if "微瓦" in question:
        assert "-5 µW" in state.answer.summary
    changed = state.model_copy(
        update={
            "answer": state.answer.model_copy(update={"summary": "Different verdict"})
        }
    )
    with pytest.raises(ValueError, match="no longer matches"):
        investigation_cli.answer_view(changed)
    item = state.evidence[0]
    state.evidence[0] = item.model_copy(
        update={
            "provenance": item.provenance.model_copy(update={"source_hash": "0" * 64})
        }
    )
    with pytest.raises(ValueError, match="planned read"):
        investigation_cli.answer_view(state)


@pytest.mark.parametrize("fault", ["corner", "source", "unit", "delta"])
def test_bad_measurement_never_yields_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    args, _ = setup_cli(monkeypatch, tmp_path, True, fault)
    with pytest.raises(EdaAiError):
        main(["investigate", "功耗下降超过5微瓦", *args, "--model", "codex"])
    (path,) = (tmp_path / "investigations").glob("*/state.json")
    assert json.loads(path.read_bytes())["answer"] is None


@pytest.mark.parametrize(
    ("question", "fault"),
    [
        ("功耗下降超过5微瓦", "missing"),
        ("功耗下降超过5微瓦且所有角通过", None),
        ("功耗下降超过5微瓦且采用它", None),
        ("功耗下降超过5微瓦,为什么", None),
        ("功耗下降超过5皮秒", None),
    ],
)
def test_incomplete_request_stays_active(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    question: str,
    fault: str | None,
) -> None:
    args, client = setup_cli(monkeypatch, tmp_path, True, fault)
    assert main(["investigate", question, *args, "--model", "host"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "active" and result["answer"] is None
    assert "receipt" not in result and client.facts.call_count == int(bool(fault))


def test_condition_binds_roles_not_order_or_stage() -> None:
    planner = StoredQuestions()
    a = FixedScope.model_validate(
        dict(**identity("a"), role="baseline", fact_domains=["metrics"])
    )
    b = FixedScope.model_validate(
        dict(**identity("b"), role="candidate", fact_domains=["metrics"])
    )
    question = "功耗下降超过5微瓦"
    read = planner.plan(question, [b, a])
    assert read and read.path == "/snapshots/a/facts"
    assert {v.name: v.value for v in read.arguments} == dict(
        task="compare", names="POWER_TOTAL", to="b"
    )
    assert not planner.plan(question, [a, b, b])
    for invalid in [
        dict(run_id=a.run_id),
        dict(stage="cts"),
        dict(role="supplement"),
        dict(parent_snapshot_id="other"),
        dict(design_id="other"),
        dict(snapshot_id="a"),
    ]:
        assert not planner.plan(question, [a, b.model_copy(update=invalid)])
