"""Host sees the prepared packet, then cites it from a fresh CLI invocation."""

import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from query_agent.interfaces import investigation_cli
from query_agent.interfaces.cli import main


def test_measurements_survive_host_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    identity = dict(
        snapshot_id="chip",
        run_id="r",
        design_id="gcd",
        revision_id="rev",
        stage="finish",
    )
    client = Mock(data_url="http://df", timeout=30)
    client.resolve_scope.return_value = {
        "data": {
            "snapshot": identity,
            "fact_domains": ["physical", "timing", "metrics"],
        }
    }
    client.facts.return_value = {
        "tool": "engineering_facts",
        "status": "available",
        "data": {
            "snapshot_id": "chip",
            "selectors": {
                "task": "summary",
                "physical": "chip",
                "timing": "chip",
                "check": "both",
            },
            "receipt": "a" * 64,
            "missing_fields": [],
            "proof": {"POWER_TOTAL": {"snapshot": identity}},
            "answer": {
                "metrics": {
                    "POWER_TOTAL": {"value": 0.0021007, "unit": "W", "corner": "tt"}
                }
            },
        },
    }
    monkeypatch.setattr(investigation_cli, "EdaAiClient", Mock(return_value=client))
    background = tmp_path / "background.json"
    background.write_text(
        json.dumps(
            dict(
                text="Verified inputs.",
                design_id="gcd",
                snapshots=[dict(snapshot_id="chip", run_id="r")],
            )
        )
    )
    options = ["--state-root", str(tmp_path), "--model", "host"]
    assert (
        main(
            [
                "investigate",
                "Report power and explain the limits.",
                "--snapshot",
                "chip",
                "--background",
                str(background),
                "--prepare-review",
                "--output",
                "answer",
                *options,
            ]
        )
        == 0
    )
    opened = json.loads(capsys.readouterr().out)
    assert opened["answer"] is None
    observed = opened["evidence_only"]
    assert "2.1007000 mW" in observed["readings"]
    uid = opened["investigation_id"]
    assert main(["context", uid, "--opening", *options]) == 0
    prompt = capsys.readouterr().out
    assert "measurements_from" in prompt and "Verified inputs." in prompt
    sample = next(
        line for line in prompt.splitlines() if line.startswith('{"action":"answer"')
    )
    action = json.loads(sample)
    action.update(reasoning_summary="Only one measured corner.")
    action["answer"]["summary"] = "Power at tt only. No other corners established."
    path = tmp_path / "decision.json"
    path.write_text(json.dumps(action))
    assert (
        main(["act", uid, "--decision", str(path), "--output", "answer", *options]) == 0
    )
    final = json.loads(capsys.readouterr().out)
    assert final["status"] == "answered" and "receipt" not in final
    (claim,) = final["answer"]["claims"]
    assert claim["text"] == "[chip] POWER_TOTAL=0.0021007 W @tt"
    assert claim["evidence_ids"] == [observed["measurements_from"]]
    saved = json.loads((tmp_path / "investigations" / uid / "state.json").read_text())
    (evidence,) = saved["evidence"]
    path = tmp_path / "evidence" / (evidence["evidence_id"] + ".json")
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == evidence["provenance"]["source_hash"]
    )
    client.facts.assert_called_once()
