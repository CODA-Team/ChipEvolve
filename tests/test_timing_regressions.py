import pytest

from eda_ai_client import compile_inspection
from eda_ai_client.facts import selectors
from eda_ai_client.timing_regressions import verified

STAGES = dict(place="a", cts="b", global_route="c")


def test_review_plans():
    default = dict(task="timing_regressions", snapshot="a", to="c")
    assert compile_inspection("从布局到全局布线，检查时序退化", STAGES) == default
    assert (
        compile_inspection("place to global_route review timing regressions", STAGES)
        == default
    )
    assert compile_inspection("布局→全局布线 保持时序退化前 3 条", STAGES) == dict(
        default, check="hold", limit="3"
    )
    assert compile_inspection(
        "global_route -> place setup timing regressions top 10", STAGES
    ) == dict(default, snapshot="c", to="a", check="setup", limit="10")
    for text in (
        "检查时序退化并解释原因",
        "检查时序退化并重跑",
        "时序退化前2条",
        "时序退化，限于ss角",
        "setup时序退化前11条",
        "timing regressions and fix it",
    ):
        assert compile_inspection("从布局到全局布线，" + text, STAGES) is None
    for prefix in (
        "place -> cts -> global_route",
        "place -> place",
        "place",
        "finish -> global_route",
    ):
        assert compile_inspection(prefix + " timing regressions", STAGES) is None
    for opts in (
        {},
        {"to": "c", "corner": "ff"},
        {"to": "c", "via": "b"},
        {"to": "c", "limit": 0},
    ):
        with pytest.raises(ValueError):
            selectors("timing_regressions", opts)


def test_reject_swapped_proofs_and_bad_math():
    q = dict(task="timing_regressions", to="c", check="setup")
    row = dict(
        check="setup",
        before_ps=100,
        after_ps=60,
        delta_ps=dict(
            slack=-40,
            required=-10,
            arrival=30,
            slack_residual=0,
            first=6,
            cell=4,
            wire=20,
            arrival_residual=0,
        ),
    )
    stats = dict(
        count=1, unpaired=dict(absent_endpoints=0), negative=0, unmatched_negative=0
    )
    totals = dict(
        paired=1,
        worsened=1,
        unchanged=0,
        improved=0,
        newly_negative=0,
        worst_new_negative=None,
        regressions=[row],
        before=stats,
        after=stats,
    )
    ctx = dict(ideal_clocks=True, parasitic_mode="placement")
    identity = dict(design_id="chip", run_id="r", revision_id="rev")
    data = dict(
        snapshot_id="a",
        scope=identity,
        missing_fields=[],
        proof={},
        answer=dict(
            from_stage="place",
            to_stage="global_route",
            checks=dict(setup=totals),
            conditions=[ctx, ctx],
        ),
    )
    for side, sid, stage in [("before", "a", "place"), ("after", "c", "global_route")]:
        entry = dict(
            snapshot=dict(identity, snapshot_id=sid, stage=stage),
            sources=[{"artifact_id": "f"}],
        )
        data["proof"][side + ".inputs"] = dict(entry, conditions=ctx)
        data["proof"][side + ".sample"] = dict(
            entry, count=1, negative_gaps=dict(setup=[])
        )
        data["proof"][side + ".setup.0"] = dict(entry, sequence_sha256="a" * 64)
    assert verified(data, q)
    row["delta_ps"]["wire"] = 19
    assert not verified(data, q)
    row["delta_ps"]["wire"] = 20
    totals["paired"] = 2
    assert not verified(data, q)
    totals["paired"] = 1
    data["proof"]["after.setup.0"] = data["proof"]["before.setup.0"]
    assert not verified(data, q)


def test_follow_up_preserves_missing_context(monkeypatch):
    from eda_ai_client import EdaAiClient, StageSession

    session = StageSession(EdaAiClient(), STAGES)
    assert session.ask("place -> cts timing regressions and assign cause")[
        "examples"
    ] == ["place -> cts timing regressions"]
    reply = dict(
        status="available",
        data=dict(
            selectors=dict(task="timing_regressions"),
            answer=dict(checks=dict(setup={})),
            proof={
                "after.sample": dict(negative_gaps=dict(setup=[{"path_id": "p"}])),
                "before.sample": dict(negative_gaps=dict(setup=[])),
            },
        ),
    )
    monkeypatch.setattr(session, "proof", lambda _: reply)
    assert session.select_timing_gaps("r", check="setup") == [{"path_id": "p"}]
    assert session.select_timing_gaps("r", check="setup", side="before") == []
    for args in (
        dict(check="setup", side="left"),
        dict(check="hold"),
        dict(check="both"),
    ):
        with pytest.raises(ValueError):
            session.select_timing_gaps("r", **args)
    reply["status"] = "partial"
    with pytest.raises(ValueError):
        session.select_timing_gaps("r", check="setup")
