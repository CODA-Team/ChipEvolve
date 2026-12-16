"""Verify signed contributions, reference checks and report-only replay."""

import json

import pytest

from eda_ai_client import (
    EdaAiError,
    compile_timing,
    explain_timing,
    review_timing,
    timing_brief,
)
from eda_ai_client.timing_cli import main
from .test_timing_review import Service, sha


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def native(before):
    return dict(
        type="check",
        startpoint="u",
        endpoint="v",
        path_group="g",
        source_clock="c",
        target_clock="c",
        source_clock_edge="rise",
        target_clock_edge="rise",
        path_type="min",
        slack=0 if before else -5.4e-12,
        required_time=12e-12 if before else 13e-12,
        data_arrival_time=12e-12 if before else 7.5e-12,
        source_path=[
            dict(pin="u", instance="x", arrival=1e-12),
            dict(pin="p", instance="x", arrival=9e-12 if before else 3e-12),
            dict(pin="v", instance="y", arrival=12e-12 if before else 7e-12),
        ],
    )


def fixture(tmp_path, fault=None):
    file = tmp_path / "review"
    service = Service()
    review_timing(
        service, "original", "place", "cts", file, check="hold", complete_missing=True
    )
    record = json.loads(file.read_bytes())
    packet = record["stored"]
    data = packet["data"]
    proof = data["proof"]
    before, after = native(True), native(False)
    if fault == "endpoint":
        after["endpoint"] = "other"
    elif fault == "clock":
        before["target_clock_edge"] = "fall"
    elif fault == "slack":
        after["slack"] = -9e-12
    elif fault == "number":
        before["source_path"][1]["arrival"] = True
    elif fault == "count":
        before["source_path"].insert(1, dict(before["source_path"][1]))
    elif fault == "repeat":
        after["source_path"][2:2] = after["source_path"][:2]
    elif fault == "angle":
        proof["after.inputs"]["conditions"]["corner"] = "ss"
    elif fault == "identity":
        proof["after.inputs"]["snapshot"]["revision_id"] = "other"
    batch = encoded([[1 if fault == "order" else 0, dict(checks=[before])]])
    target = encoded(dict(checks=[after]))
    ref = proof["after.sample"]["sources"][0]
    ref.update(run_id="original", sha256=sha(target), category="raw_timing_report")
    if fault == "reference":
        ref["run_id"] = ".."
    del data["receipt"]
    data["receipt"] = sha(encoded(data))
    packet["evidence"][0]["sha256"] = data["receipt"]
    record["submission"]["data"]["ticket"]["receipt"] = data["receipt"]
    record["result"]["data"]["receipt"] = data["receipt"]
    record["result"]["evidence"][0].update(
        sha256=sha(batch), size_bytes=len(batch) + (fault == "size")
    )
    raw = encoded(record)
    file.write_bytes(raw)
    calls = []

    def download(run, artifact):
        calls.append((run, artifact))
        if fault == "digest":
            return b"{}"
        return {("job", "out"): batch, ("original", "ref"): target}[run, artifact]

    service.artifact_bytes = download
    return raw, service, calls


def test_hold_change_and_replay(tmp_path, capsys):
    raw, service, calls = fixture(tmp_path)
    cache = tmp_path / "reports"
    result = explain_timing(raw, sha(raw), reports=cache, client=service)
    detail = result["rows"][0]["breakdown"]
    assert detail["same_pin_sequence"] and detail["shared_segments"] == 2
    assert detail["most_adverse_segment"] == dict(
        kind="cell", from_pin="u", to_pin="p", increment_change_ps=-6
    )
    assert detail["slack_contributions_ps"] == dict(
        required=-1, first=0, cell=-6, wire=1, arrival_residual=0.5, slack_residual=0.1
    )
    focus = result["summary"]["breakdown"]["hold"]
    assert focus["worst_new"] == focus["largest_loss"] == "x"
    assert list(focus["paths"]) == ["x"]
    assert timing_brief(result["summary"]).count("u → v") == 1
    assert explain_timing(raw, sha(raw), reports=cache) == result
    assert explain_timing(raw, sha(raw), reports=cache, client=service) == result
    assert calls == [("job", "out"), ("original", "ref")]
    args = [
        "--save",
        str(tmp_path / "review"),
        "--replay",
        sha(raw),
        "--explain",
        str(cache),
    ]
    assert main(args + ["--rows"]) == 0
    assert json.loads(capsys.readouterr().out)["rows"] == result["rows"]
    assert main(args + ["--brief"]) == 0
    assert "补查基线" in capsys.readouterr().out
    for extra in (
        ["--kernel", "http://localhost"],
        ["--columns", "negative"],
        ["--complete-missing"],
    ):
        with pytest.raises(SystemExit):
            main(args + extra)
    file = next(cache.glob("*.json"))
    file.write_bytes(b"{}")
    with pytest.raises(EdaAiError):
        explain_timing(raw, sha(raw), reports=cache, client=service)
    assert len(calls) == 2


def test_repeated_segment_is_omitted(tmp_path):
    raw, service, _ = fixture(tmp_path, "repeat")
    report = explain_timing(raw, sha(raw), reports=tmp_path / "reports", client=service)
    b = report["rows"][0]["breakdown"]
    assert not b["same_pin_sequence"] and b["shared_segments"] == 1
    assert b["most_adverse_segment"] is None


@pytest.mark.parametrize(
    "fault",
    [
        "endpoint",
        "clock",
        "slack",
        "number",
        "count",
        "angle",
        "identity",
        "order",
        "reference",
        "digest",
        "size",
    ],
)
def test_rejects_inconsistent_evidence(tmp_path, fault):
    raw, service, _ = fixture(tmp_path, fault)
    with pytest.raises((EdaAiError, ValueError)):
        explain_timing(raw, sha(raw), reports=tmp_path / "reports", client=service)


def test_no_baseline_or_no_evidence(tmp_path):
    p = tmp_path / "sample"
    service = Service()
    review_timing(service, "original", "place", "cts", p, check="hold")
    raw = p.read_bytes()
    cache = tmp_path / "reports"
    result = explain_timing(raw, sha(raw), reports=cache)
    assert not cache.exists() and "breakdown" not in result["rows"][0]
    assert "下限" in timing_brief(result["summary"])
    assert result["summary"]["breakdown"]["hold"]["paths"] == {}
    raw, service, calls = fixture(tmp_path)
    with pytest.raises(ValueError, match="receipt"):
        explain_timing(raw, "bad", reports=cache, client=service)
    assert not calls
    with pytest.raises(ValueError, match="offline"):
        explain_timing(raw, sha(raw), reports=cache)
    cache.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        explain_timing(raw, sha(raw), reports=cache, client=service)
    assert not calls


@pytest.mark.parametrize(
    "question,check",
    [
        ("从布局到全局布线，分解新转负路径和裕量降幅", "both"),
        ("从布局到全局布线，保持负裕量分解", "hold"),
        ("place -> global_route setup negative slack breakdown", "setup"),
        ("place to global_route break down negative slack changes", "both"),
    ],
)
def test_questions(question, check):
    assert compile_timing(question) == dict(
        before="place", after="global_route", check=check
    )
    for extra in ("，解释原因", "，并重算", "，只看 ss 角", " top 3", " and submit"):
        assert compile_timing(question + extra) is None


@pytest.mark.parametrize(
    "question",
    [
        "从布局到全局布线，不要分解负裕量",
        "从布局到布局，分解负裕量",
        "全局布线，分解负裕量",
        "place to cts to finish negative slack breakdown",
        "从布局到全局布线，检查时序退化",
        "从布局到全局布线，分解全部路径",
        "不允许从布局到全局布线，分解负裕量",
    ],
)
def test_incomplete_or_different_request(question):
    assert compile_timing(question) is None


@pytest.mark.parametrize(
    "question,kind",
    [
        ("place global_route both", "both"),
        ("从布局到全局布线，建立和保持负裕量变化分解", "both"),
        (
            "针对全局布线阶段出现负裕量的建立路径，列出从布局到全局布线的裕量变化明细。",
            "setup",
        ),
        (
            "For hold samples with negative slack at global_route, break down the slack change from place to global_route.",
            "hold",
        ),
    ],
)
def test_check_and_destination_are_explicit(question, kind):
    assert compile_timing(question) == dict(
        before="place", after="global_route", check=kind
    )


@pytest.mark.parametrize(
    "question",
    [
        "place global_route submit",
        "place place hold",
        "place unknown both",
        "place global_route both and submit",
        "针对布局阶段出现负裕量的建立路径，列出从布局到全局布线的裕量变化明细。",
        "For hold samples with negative slack at global_route, break down the slack change from global_route to place.",
    ],
)
def test_rejects_changed_target_or_extra_action(question):
    assert compile_timing(question) is None


def test_missing_flow_explains_binding_without_submission(tmp_path):
    client = Service()
    client.resolve_scope = lambda **kwargs: dict(status="not_found", scope={})
    with pytest.raises(EdaAiError, match="registered parent flow run ID"):
        review_timing(
            client,
            "original",
            "place",
            "cts",
            tmp_path / "saved",
            complete_missing=True,
        )
    assert not client.posts


@pytest.mark.parametrize(
    "question,kind",
    [
        (
            "对全局布线阶段出现负松弛值的保持时间路径，提供从放置到全局布线的松弛值变化数值分解。",
            "hold",
        ),
        (
            "从布局到全局布线，setup 和 hold，目标阶段裕量为负的路径，裕量变化由哪些分量构成？",
            "both",
        ),
        ("从布局到全局布线，建立负裕量样本的裕量降幅怎么分解？", "setup"),
    ],
)
def test_signed_contribution_questions(question, kind):
    assert compile_timing(question) == dict(
        before="place", after="global_route", check=kind
    )
    assert compile_timing(question.rstrip("？。") + "并解释原因") is None


@pytest.mark.parametrize(
    "question",
    [
        "在place阶段检查hold，哪些路径裕量为负？相对于global_route阶段，裕量变化由哪些分量构成？",
        "从global_route到place阶段，检查hold时序，列出裕量为负的路径，并说明其相对于基准的各分量变化。",
    ],
)
def test_baseline_in_either_order(question):
    assert compile_timing(question) == dict(
        before="global_route", after="place", check="hold"
    )
    assert compile_timing(question.replace("为负", "变负")) is None
    assert compile_timing(question.replace("global_route", "place")) is None
    assert compile_timing(question + "另查原因") is None
