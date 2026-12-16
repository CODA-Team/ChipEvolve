"""Prove scope pinning and low-cost reuse before trusting a formatted result."""

import hashlib
import json
from copy import deepcopy

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, StageSession, compile_inspection
from eda_ai_client.facts_cli import main

STAGES = {"place": "a", "cts": "b", "global_route": "c"}


def scope(stage):
    return dict(
        stage=stage,
        run_id="r",
        design_id="chip",
        revision_id="v",
        snapshot_id=STAGES[stage],
    )


def response(stage):
    s = scope(stage)
    return dict(
        tool="resolve_scope",
        contract_version="0.2",
        scope=s,
        missing=[],
        status="available",
        data=dict(snapshot=s, candidates=[s]),
    )


@pytest.mark.parametrize(
    "problem",
    [
        "status",
        "ambiguous",
        "contract",
        "identity",
        "blank",
        "run",
        "revision",
        "reuse",
        "stage",
        "missing",
        "tool",
        "candidate",
    ],
)
def test_require_one_exact_original_scope(monkeypatch, problem):
    def resolve(self, **kw):
        assert kw["origin"] == "flow"
        r = response(kw["stage"])
        if kw["stage"] == "place":
            return r
        assert kw["design_id"] == "chip" and kw["revision_id"] == "v"
        if problem == "status":
            r["status"] = "partial"
        if problem == "ambiguous":
            r["data"]["candidates"] *= 2
        if problem == "contract":
            r["contract_version"] = "1.0"
        if problem == "identity":
            r["data"]["snapshot"] = scope("place")
        if problem == "blank":
            r["scope"]["snapshot_id"] = " "
        if problem == "run":
            r["scope"]["run_id"] = "wrong"
        if problem == "revision":
            r["scope"]["revision_id"] = "other"
        if problem == "reuse":
            r["scope"]["snapshot_id"] = "a"
        if problem == "stage":
            r["scope"]["stage"] = "cts"
        if problem == "missing":
            r["missing"] = ["source"]
        if problem == "tool":
            r["tool"] = "facts"
        if problem == "candidate":
            r["data"]["candidates"] = [scope("place")]
        return r

    monkeypatch.setattr(EdaAiClient, "resolve_scope", resolve)
    with pytest.raises(EdaAiError):
        StageSession.from_run(EdaAiClient(), "r", ["place", "global_route"])


@pytest.mark.parametrize(
    "stages", [["place", "place"], [], [" "], ["place=a"], "place"]
)
def test_bad_input_never_resolves(stages):
    with pytest.raises(ValueError):
        StageSession.from_run(object(), "r", stages)


def test_exact_questions_and_rejections():
    q = '从布局到全局布线，复核共网 "foo/a\\[1\\]" 和 "x/b"'
    assert compile_inspection(q, STAGES) == dict(
        snapshot="a",
        to="c",
        task="shared_links",
        name=r"foo/a\[1\]",
        with_instance="x/b",
    )
    for tail in (" excluding X", " 排除时钟", " 并分析原因", " run it again"):
        assert not compile_inspection(q + tail, STAGES)
    assert compile_inspection(
        "place -> cts -> global_route macro links M", STAGES
    ) == dict(snapshot="a", via="b", to="c", name="M", task="macro_links")
    session = StageSession(object(), STAGES)
    for args in [
        dict(kind="shared"),
        dict(kind="macro", with_instance="V"),
        dict(kind="net", limit=0),
        dict(kind="macro", limit=True),
    ]:
        with pytest.raises(ValueError):
            session.links(["place"], name="U", **args)


def signed(query, wrong=False):
    a, b = scope("place"), scope("global_route")
    if wrong:
        b["design_id"] = "another"
    rows = [
        dict(
            stage=s["stage"],
            name="N",
            drivers=["u/Z"],
            load_count=n,
            macro_count=0,
            first_macros=[],
            last_macros=[],
        )
        for s, n in [(a, 10), (b, 4)]
    ]
    data = dict(
        version=1,
        scope=a,
        snapshot_id="a",
        selectors=query,
        missing_fields=[],
        answer=dict(stages=rows, load_change=-6),
        proof={"links." + s["stage"]: dict(snapshot=s) for s in (a, b)},
    )
    h = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return dict(
        tool="engineering_facts",
        contract_version="0.2",
        scope=a,
        status="available",
        missing=[],
        data=dict(data, receipt=h),
        evidence=[{"sha256": h}],
    )


@pytest.fixture
def reads(monkeypatch):
    calls = []

    def get(self, base, path, params):
        calls.append(path)
        if path == "/scope":
            return response(params["stage"])
        assert path == "/snapshots/a/facts"
        return signed({k: v for k, v in params.items() if k != "detail"})

    monkeypatch.setattr(EdaAiClient, "_get", get)
    return calls


def test_reuse_without_network_and_verify_target(reads):
    session = StageSession.from_run(EdaAiClient(), "r", ["place", "global_route"])
    r = session.links(list(session.stages), kind="net", name="N", fields="load_change")
    assert r["answer"] == dict(load_change=-6)
    key = r["receipt"]
    follow = session.select_links(
        key, fields="receiving_macro_count,first_three_macros"
    )
    assert follow["answer"]["stages"][1] == dict(
        stage="global_route", receiving_macro_count=0, first_three_macros=[]
    )
    assert session.select_links(key, fields="bad")["status"] == "needs_investigation"
    assert (
        session.select_links(key, fields="load_count,load_count")["status"]
        == "needs_investigation"
    )
    schema = dict(
        type="object",
        properties=dict(
            global_route=dict(
                type="object", properties=dict(drivers=dict(type="array", items={}))
            )
        ),
    )
    assert session.select_links(key, schema=schema)["answer"] == dict(
        global_route=dict(drivers=["u/Z"])
    )
    schema["properties"]["input"] = deepcopy(schema["properties"]["global_route"])
    assert session.select_links(key, schema=schema)["status"] == "needs_investigation"
    assert reads == ["/scope", "/scope", "/snapshots/a/facts"]
    wrong = signed(session.proof(key)["data"]["selectors"], True)
    with pytest.raises(EdaAiError, match="verification"):
        session.replay(wrong, receipt=wrong["data"]["receipt"])
    limited = session.links(
        list(session.stages), kind="net", name="N", fields="first_three_macros", limit=2
    )
    assert limited["status"] == "needs_investigation" and "answer" not in limited


def test_cli_online_and_pinned_replay(tmp_path, reads, capsys):
    out = tmp_path / "proof"
    assert (
        main(
            [
                "--run",
                "r",
                "--ask",
                "从布局到全局布线 复核网络连接 N",
                "--save",
                str(out),
                "--fields",
                "load_count",
            ]
        )
        == 0
    )
    reply = json.loads(capsys.readouterr().out)
    assert [r["load_count"] for r in reply["answer"]["stages"]] == [10, 4]
    offline = ["--replay", str(out), "--receipt", reply["receipt"]]
    assert (
        main(
            [
                "--stage",
                "place=a",
                "--stage",
                "global_route=c",
                *offline,
                "--fields",
                "load_change",
                "--answer-only",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == dict(answer=dict(load_change=-6))
    for args in (
        offline,
        ["--schema"],
        ["--question-schema"],
        ["--ask", "rerun place"],
    ):
        assert main(["--run", "r", *args]) == 1
    assert len(reads) == 3


def test_stage_after_name_preserves_case_and_rejects_unread_conditions():
    for request in [
        '实例 "place/tree[1]" 从布局到全局布线的连接如何？',
        'Could you check instance "place/tree[1]" connectivity from place to global_route?',
        'Review the connections of instance "place/tree[1]" from place to global_route.',
    ]:
        assert compile_inspection(request, STAGES) == dict(
            task="instance_links", snapshot="a", to="c", name="place/tree[1]"
        )
        for tail in (" except clock pins", " and rerun", "，解释根因"):
            assert not compile_inspection(request + tail, STAGES)
    assert not compile_inspection(
        "Check net n connectivity from place to place", STAGES
    )
    assert not compile_inspection(
        "Check net n connectivity from place to unknown", STAGES
    )
    assert (
        compile_inspection("place shared nets between a and b", STAGES)["task"]
        == "pair"
    )


def test_packet_must_evidence_each_named_stage(reads):
    session = StageSession.from_run(EdaAiClient(), "r", ["place", "global_route"])
    for target in ("b", "c"):
        result = signed(
            dict(task="net_links", name="other" if target == "c" else "N", to=target)
        )
        with pytest.raises(EdaAiError):
            StageSession(EdaAiClient(), STAGES).replay(
                result, receipt=result["data"]["receipt"]
            )
    assert session.stages == dict(place="a", global_route="c")


def test_typed_reports_need_certified_slots_and_explicit_stage_context():
    from eda_ai_client.reports import compile_report

    shape = dict(type="object", properties=dict(load_count=dict(type="integer")))
    text = 'For net "x/y[3]", report total load count.'
    assert not compile_report(text, STAGES, shape)
    assert compile_report(text, STAGES, shape, current="place") == dict(
        snapshot="a", task="net_links", name="x/y[3]"
    )
    for tail in (
        " Why?",
        " Then rerun.",
        " Only macro loads.",
        " Include drivers.",
        " At bad.",
        " In finish.",
        " Compare to cts.",
    ):
        assert not compile_report(text + tail, STAGES, shape, current="place")
    pair = "For top/A and top/B, list the first two shared SIGNAL nets at cts."
    shared = dict(
        type="object",
        properties=dict(
            first_shared_nets={"type": "array", "items": {"type": "string"}}
        ),
    )
    assert compile_report(pair, STAGES, shared) == dict(
        snapshot="b",
        task="shared_links",
        name="top/A",
        with_instance="top/B",
        limit="2",
    )
    assert not compile_report(pair.replace("first two", "last two"), STAGES, shared)
    change = dict(type="object", properties=dict(load_change=dict(type="integer")))
    assert compile_report(
        "For net n, report load change in cts and place.", STAGES, change
    ) == dict(task="net_links", name="n", snapshot="b", to="a")
    assert not compile_report(
        "For net n, report load change in cts and input.", STAGES, change
    )


def test_load_delta_accepts_per_stage_qualification_without_a_third_stage():
    from eda_ai_client.reports import compile_report

    schema = dict(type="object", properties={"load_change": {"type": "integer"}})
    question = "For net N, report load change in place and cts, drivers in each state."
    assert compile_report(question, STAGES, schema) == dict(
        task="net_links", name="N", snapshot="a", to="b"
    )
    assert not compile_report(
        question.replace("each state", "global_route"), STAGES, schema
    )
