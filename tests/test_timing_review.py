"""A review survives lost replies without rerunning a different snapshot or request."""

import hashlib
import json

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, replay_timing, review_timing
from eda_ai_client.timing_cli import main

SCOPE = dict(design_id="chip", revision_id="r", run_id="original")
A = dict(SCOPE, snapshot_id="a", stage="place")
B = dict(SCOPE, snapshot_id="b", stage="cts")
COMMON = dict(contract_version="0.2", status="available", missing=[], scope=A)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def sample(query, reason):
    gap = dict(
        startpoint="u",
        endpoint="v",
        path_id="x",
        group="g",
        source_clock="c",
        target_clock="c",
        source_clock_edge="rise",
        target_clock_edge="rise",
        corner="ff",
        analysis="std",
        check="hold",
        path_type="min",
        report=dict(artifact_id="ref", path_index=0),
        reason=reason,
        slack_ps=-5.4,
    )
    stats = dict(count=1, unpaired={reason: 1}, negative=0, unmatched_negative=0)
    counts = dict(
        paired=0,
        improved=0,
        worsened=0,
        unchanged=0,
        newly_negative=0,
        worst_new_negative=None,
        regressions=[],
        before=stats,
        after=dict(stats, negative=1, unmatched_negative=1),
    )
    ctx = dict(
        ideal_clocks=True, parasitic_mode="placement", analysis="std", corner="ff"
    )
    answer = dict(
        from_stage="place",
        to_stage="cts",
        changed_conditions=[],
        conditions=[ctx, ctx],
        checks=dict(hold=counts),
    )
    proof = {}
    for side, scope in (("before", A), ("after", B)):
        e = dict(snapshot=scope, sources=[dict(artifact_id="ref")])
        proof[side + ".inputs"] = dict(e, conditions=ctx)
        proof[side + ".sample"] = dict(
            e,
            count=1,
            negative_pairs=dict(hold=[]),
            negative_gaps=dict(hold=[] if scope == A else [gap]),
        )
    data = dict(
        version=1,
        scope=A,
        snapshot_id="a",
        selectors=query,
        answer=answer,
        missing_fields=[],
        proof=proof,
    )
    data["receipt"] = sha(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    )
    return dict(
        COMMON,
        tool="engineering_facts",
        data=data,
        evidence=[dict(sha256=data["receipt"])],
    )


class Service(EdaAiClient):
    def __init__(self):
        super().__init__()
        self.posts = []
        self.polls = []
        self.reason = "absent_endpoints"
        self.state = "succeeded"
        self.lose = False

    def resolve_scope(self, **kw):
        scope = A if kw["stage"] == "place" else B
        return dict(
            COMMON,
            scope=scope,
            tool="resolve_scope",
            data=dict(snapshot=scope, candidates=[scope]),
        )

    def facts(self, snapshot_id, **kw):
        assert snapshot_id == "a" and kw["coverage"] == "negative"
        return sample(kw, self.reason)

    def _post(self, path, payload, **kw):
        assert path == "/snapshots/a/analyses/timing-gaps"
        self.posts.append(payload)
        if self.lose:
            raise TimeoutError
        self.ticket = dict(
            payload, snapshot_id="a", run_id="job", request_sha256="e" * 64
        )
        return dict(
            COMMON,
            tool="timing_gaps",
            data=dict(scope=A, snapshot_id="a", ticket=self.ticket),
        )

    def _get(self, base, path, params, **kw):
        self.polls.append(params)
        assert path == "/snapshots/a/analyses/timing-gaps" and params["run_id"] == "job"
        data = dict(self.ticket, scope=A, execution_status=self.state)
        out = dict(COMMON, tool="timing_gaps", data=data)
        if self.state != "succeeded":
            return dict(out, status="partial", missing=["baselines"])
        data.update(
            baselines=[
                dict(
                    path_id="x",
                    json_pointer="/0/1",
                    slack_ps=0,
                    arrival_ps=12,
                    required_ps=12,
                    point_count=3,
                )
            ]
        )
        return dict(
            out,
            evidence=[
                dict(
                    artifact_id="out",
                    kind="analysis_report",
                    run_id="job",
                    store_key="reports/timing_pairs.json",
                    metadata=dict(report="timing_pairs"),
                    sha256="1" * 64,
                    size_bytes=99,
                )
            ],
        )


def test_retry_and_replay(tmp_path):
    p = tmp_path / "report"
    c = Service()

    def call(**kw):
        return review_timing(c, "original", "place", "cts", p, check="hold", **kw)

    assert call()["summary"]["checks"]["hold"]["unresolved"] == 1
    assert not c.posts and not c.polls
    with pytest.raises(ValueError):
        call(complete_missing=True)
    c.lose = True
    with pytest.raises(TimeoutError):
        call(resume=True, complete_missing=True)
    assert call(resume=True)["summary"]["execution"] == "prepared" and len(c.posts) == 1
    c.lose = False
    c.state = "running"
    assert (
        call(resume=True, complete_missing=True, wait_seconds=0)["summary"]["execution"]
        == "pending"
    )
    assert len(c.posts) == 2 and c.posts[0] == c.posts[1]
    c.state = "succeeded"
    result = call(resume=True)
    assert result["rows"][0]["delta_ps"] == -5.4 and result["rows"][0]["newly_negative"]
    assert result["summary"]["checks"]["hold"]["directed"] == 1
    assert call(resume=True, complete_missing=True) == result
    assert replay_timing(p.read_bytes(), result["receipt"]) == result
    assert main(["--save", str(p), "--replay", result["receipt"]]) == 0
    assert len(c.posts) == len(c.polls) == 2
    c.data_url = "http://elsewhere"
    with pytest.raises(ValueError):
        call(resume=True)
    assert main(["--save", str(p), "--replay", "bad"]) == 2


@pytest.mark.parametrize(
    "fault",
    [
        "job",
        "sha",
        "scope",
        "entry",
        "bool",
        "order",
        "ticket",
        "receipt",
        "worksheet",
        "missing",
    ],
)
def test_mixed_or_corrupt_results(tmp_path, fault):
    p = tmp_path / "review"
    review_timing(
        Service(), "original", "place", "cts", p, check="hold", complete_missing=True
    )
    record = json.loads(p.read_bytes())
    result = record["result"]
    row = result["data"]["baselines"][0]
    if fault == "job":
        result["evidence"][0]["run_id"] = "other"
    elif fault == "sha":
        result["evidence"][0]["sha256"] = "error"
    elif fault == "scope":
        result["scope"] = B
    elif fault == "entry":
        row["path_id"] = "different"
    elif fault == "bool":
        row["slack_ps"] = True
    elif fault == "order":
        row["json_pointer"] = "/1/1"
    elif fault == "ticket":
        record["submission"]["data"]["ticket"]["request_id"] = "1" * 32
    elif fault == "receipt":
        record["stored"]["data"]["receipt"] = "a" * 64
    elif fault == "worksheet":
        record["worksheet"]["rows"] = []
    else:
        result.update(status="partial", missing=["x"])
        result["data"]["baselines"] = [
            dict(path_id="x", json_pointer="/0/1", reason="no_reported_path")
        ]
    raw = json.dumps(record).encode()
    with pytest.raises(EdaAiError):
        replay_timing(raw, sha(raw))


def test_unresolved_and_failed_are_not_zero_or_retried(tmp_path):
    c = Service()
    args = (c, "original", "place", "cts")
    c.reason = "ambiguous"
    report = review_timing(
        *args, tmp_path / "skip", check="hold", complete_missing=True
    )
    assert report["summary"]["checks"]["hold"]["unresolved"] == 1 and not c.posts
    assert "delta_ps" not in report["rows"][0]
    c.reason = "absent_endpoints"
    c.state = "failed"
    path = tmp_path / "failed"
    report = review_timing(*args, path, check="hold", complete_missing=True)
    assert report["summary"]["execution"] == "failed"
    assert "before_ps" not in report["rows"][0]
    assert (
        review_timing(*args, path, check="hold", complete_missing=True, resume=True)
        == report
    )
    assert len(c.posts) == 1


def test_brief_replays_offline_with_visible_unknowns(tmp_path, capsys):
    p = tmp_path / "r"
    report = review_timing(Service(), "original", "place", "cts", p, check="hold")
    assert main(["--save", str(p), "--replay", report["receipt"], "--brief"]) == 3
    assert "hold 共 1 条，新转负 0，原已为负 0，待查 1" in capsys.readouterr().out


def test_counts_keep_check_order_and_missing_values(tmp_path, capsys):
    from eda_ai_client import timing_counts

    summary = dict(checks=dict(hold=dict(unresolved=20), setup=dict(unresolved=0)))
    assert timing_counts(summary, ["unresolved"]) == [[0], [20]]
    with pytest.raises(ValueError):
        timing_counts(summary, [])
    p = tmp_path / "r"
    report = review_timing(Service(), "original", "place", "cts", p, check="hold")
    args = [
        "--save",
        str(p),
        "--replay",
        report["receipt"],
        "--columns",
        "newly_negative",
        "already_negative",
        "unresolved",
    ]
    assert main(args) == 3 and capsys.readouterr().out == "0 0 1\n"
    with pytest.raises(SystemExit):
        main(args + ["unresolved"])
