"""A ranking cannot let known pairs stand in for a larger target cohort."""

from copy import deepcopy

import pytest

from eda_ai_client import compile_timing_focus, explain_timing, focus_timing

from .test_timing_breakdown import fixture, sha

QUESTIONS = [
    ("setup new loss 3 0.5", "setup 新转负违例中，裕量降幅最大的前 3 条，至少 0.5 ps"),
    ("setup new loss 3", "列出前三条，setup，新增违例，裕量降幅最大"),
    ("hold old wire 2", "保持持续违例，连线项损失最大的前2条"),
    ("hold all slack 7", "Top 7 all hold violations by worst target slack"),
    (
        "setup new cell 1",
        "show the top 1 new setup violations by largest adverse cell contribution",
    ),
    (
        "setup all required 2 3",
        "For setup paths, within all target violations, list the top 2 paths by largest adverse slack contribution of the required-time term, at least 3 ps.",
    ),
    (
        "setup old loss 4",
        "Top 4 paths, by largest slack drop, setup violations already present in the baseline only.",
    ),
    (
        "setup new wire 3",
        "对于新出现的建立时间违规路径（基线松弛度非负），按连线延迟的最差松弛贡献列出前3条路径。",
    ),
]


@pytest.mark.parametrize(("code", "text"), QUESTIONS)
def test_complete_phrases_only(code, text):
    plan = compile_timing_focus(code)
    assert plan and compile_timing_focus(text) == plan
    for extra in (
        " and explain why",
        " and sort by name",
        " for clock clk2",
        " at least 2 ns",
        " not new",
        " old violations",
        " 5ps",
        "从小到大",
        "并重算",
        "只看时钟域B",
        " hold",
        " setup",
        " first 6",
        " top 10",
        " and slack loss",
        " all target violations new violations",
    ):
        assert compile_timing_focus(text + extra) is None, extra


@pytest.mark.parametrize(
    "bad",
    [
        None,
        True,
        "",
        "all slack 2",
        "hold old wire",
        "setup all loss -1",
        "hold all loss 0",
        "setup all loss 2 NaN",
        "setup all loss 0.5",
        "setup all loss 3 -3",
        "setup all loss 3 1e6",
        "setup all loss 3\n",
        "setup all loss 3 5ps",
        "setup new loss 1 2 3",
        "setup old wire 1 1. 2",
        "x" * 513,
        "top 1 setup violations sorted by name",
        "top 3 new setup violations by worst target slack above 5 ps",
        "top 3 paths, setup and hold, all target violations, largest slack loss",
        "请列出setup所有目标违规路径按裕量降幅最大前1 2条",
        "setup 全部违例路径裕量降幅最大的前3条，只要宏",
        "top 3 paths, setup violations already present in the baseline, largest slack drop, only endpoints A",
        "按setup所有目标违例中连线项损失最大的前2条，至少0.8ps，至少0.6ps",
    ],
)
def test_no_implicit_completion(bad):
    assert compile_timing_focus(bad) is None


def test_real_hold_sign_and_threshold(tmp_path):
    raw, client, calls = fixture(tmp_path)
    original = explain_timing(
        raw, sha(raw), reports=tmp_path / "reports", client=client
    )
    copy = deepcopy(original)
    for term, magnitude in (
        ("cell", 6),
        ("required", 1),
        ("slack", 5.4),
        ("loss", 5.4),
    ):
        result = focus_timing(original, f"hold new {term} 1 {magnitude}")
        assert result["status"] == "available" and result["matches"] == 1
        assert result["paths"] == [dict(path_id="x", signed_ps=-magnitude)]
    for code in (
        "hold new cell 4 6.0000000000000001",
        "hold all wire 1",
        "hold old loss 3",
    ):
        assert focus_timing(original, code)["paths"] == []
    with pytest.raises(ValueError, match="outside"):
        focus_timing(original, "setup new loss 1")
    assert original == copy and len(calls) == 2


def data():
    return dict(
        summary=dict(checks=dict(setup=dict(negative=3, unresolved=1))),
        rows=[
            dict(path_id="x", source="missing", slack_ps=-9, check="setup"),
            dict(
                path_id="b",
                source="stored",
                slack_ps=-8,
                before_ps=-1,
                delta_ps=-7,
                newly_negative=False,
                check="setup",
            ),
            dict(
                path_id="a",
                source="directed",
                slack_ps=-8,
                before_ps=0,
                delta_ps=-8,
                newly_negative=True,
                check="setup",
            ),
        ],
    )


def test_gaps_block_only_when_the_missing_measurement_could_change_the_answer():
    payload = data()
    result = focus_timing(payload, "setup all slack 2")
    assert result["matches"] == 3 and result["unresolved"] == 1
    assert [x["path_id"] for x in result["paths"]] == ["x", "a"]
    for q in [
        "new slack",
        "old slack",
        "all loss",
        "new wire",
        "old required",
        "all cell",
    ]:
        pending = focus_timing(payload, f"setup {q} 3")
        assert (
            pending["status"] == "needs_baseline"
            and "paths" not in pending
            and "matches" not in pending
        )
    payload["rows"].pop(0)
    payload["summary"]["checks"]["setup"].update(negative=2, unresolved=0)
    assert focus_timing(payload, "setup old loss 3")["paths"] == [
        dict(path_id="b", signed_ps=-7)
    ]
    payload["rows"][0]["newly_negative"] = True
    with pytest.raises(ValueError):
        focus_timing(payload, "setup new loss 3")


@pytest.mark.parametrize(
    "change",
    [
        dict(path_id="b"),
        dict(source="stored"),
        dict(slack_ps=True),
        dict(slack_ps=float("inf")),
        dict(slack_ps=0),
        dict(source="made-up"),
    ],
)
def test_invalid_rows_rejected(change):
    payload = data()
    payload["rows"][0].update(change)
    with pytest.raises(ValueError):
        focus_timing(payload, "setup all slack 3")


def test_order_does_not_hide_additional_filters_or_duplicate_roles():
    from itertools import permutations

    fields = [
        "setup",
        "new violations",
        "largest slack loss",
        "top 3",
        "at least 4.2 ps",
    ]
    expected = compile_timing_focus("setup new loss 3 4.2")
    for order in permutations(fields):
        question = ", ".join(order)
        assert compile_timing_focus(question) == expected
        for extra in (
            "in clock clk_core",
            "old violations",
            "hold",
            "top 4",
            "at least 4.2 ps",
            "worst target slack",
            "except macros",
            "by delay",
        ):
            assert compile_timing_focus(question + ", " + extra) is None


@pytest.mark.parametrize(
    ("phrase", "code"),
    [
        (
            "All target violations. Setup violations. Top 1. Biggest target negative slack magnitude.",
            "setup all slack 1",
        ),
        (
            "所有目标违规。保持违规。前3。整体松弛度最大降幅，要求降幅至少为100 ps。",
            "hold all loss 3 100",
        ),
        (
            "new violations only (baseline slack ≥0). hold violations. top 4. biggest adverse slack contribution of wire delays.",
            "hold new wire 4",
        ),
        ("保持时间全部违例，目标裕量最差的前2条", "hold all slack 2"),
    ],
)
def test_technical_phrases(phrase, code):
    assert compile_timing_focus(phrase) == compile_timing_focus(code)


def segment_data(tmp_path):
    raw, client, _ = fixture(tmp_path)
    cache = tmp_path / "reports"
    result = explain_timing(raw, sha(raw), reports=cache, client=client, segments=True)
    original = explain_timing(raw, sha(raw), reports=cache)
    assert dict(original, adverse_segments=result["adverse_segments"]) == result
    with pytest.raises(ValueError, match="segments=True"):
        focus_timing(original, "hold new shared 1")
    first = result["rows"][0]
    result["rows"].append(dict(first, path_id="a"))
    result["summary"]["checks"]["hold"]["negative"] = 2
    index = result["adverse_segments"]
    index["a"] = deepcopy(index["x"])
    return result


def test_shared_hold_and_per_path_threshold(tmp_path):
    data = segment_data(tmp_path)
    text = (
        "保持新增退化违例中，列出覆盖路径最多的前2个重复不利单元段，每条路径损失至少6ps"
    )
    result = focus_timing(data, text)
    assert result == focus_timing(data, "hold new shared-cell 2 6")
    assert result["regressions"] == result["matches"] + 1 == 2
    (hit,) = result["segments"]
    assert (hit["from_pin"], hit["to_pin"], hit["kind"]) == ("u", "p", "cell")
    assert hit["path_count"] == 2 and hit["sum_signed_ps"] == -12
    assert hit["paths"] == [dict(path_id=x, signed_ps=-6) for x in ("a", "x")]
    assert focus_timing(data, "hold new shared 1")["segments"] == [hit]
    for q in ("old shared", "all shared-wire"):
        assert focus_timing(data, f"hold {q} 2")["segments"] == []
    assert focus_timing(data, "hold all shared 1 6.000000000000001")["matches"] == 0
    for extra in ("，为什么", "只看时钟A", "，至少3ps", "，重跑"):
        assert compile_timing_focus(text + extra) is None
    data["adverse_segments"]["a"][0]["signed_ps"] = "-5.99999999999999999999"
    assert focus_timing(data, text)["matches"] == 0


@pytest.mark.parametrize(
    "field",
    [
        "source_clock",
        "target_clock",
        "source_clock_edge",
        "target_clock_edge",
        "analysis",
        "corner",
        "group",
        "delta_ps",
    ],
)
def test_shared_respects_conditions_and_total_regression(tmp_path, field):
    data = segment_data(tmp_path)
    data["rows"][0][field] = 0 if field == "delta_ps" else "other"
    result = focus_timing(data, "hold all shared 2")
    assert result["matches"] == 0 and result["segments"] == []
    assert result["regressions"] == (1 if field == "delta_ps" else 2)


def test_multiple_effects_sort_by_coverage_then_total_then_key(tmp_path):
    d = segment_data(tmp_path)
    d["rows"].append(dict(d["rows"][0], path_id="c"))
    d["summary"]["checks"]["hold"]["negative"] += 1
    index = d["adverse_segments"]
    for pid in ("a", "x", "c"):
        index.setdefault(pid, []).append(
            dict(from_pin="z", to_pin="p", kind="wire", signed_ps="-0.1")
        )
    for pid in ("a", "x"):
        index[pid].extend(
            dict(from_pin=k, to_pin="p", kind="wire", signed_ps="-8")
            for k in ("b", "a")
        )
    r = focus_timing(d, "hold all shared 3")
    assert r["matches"] == 4
    assert [s["from_pin"] for s in r["segments"]] == ["z", "a", "b"]
    assert r["segments"][0]["sum_signed_ps"] == -0.3
    index["x"].append(index["x"][0])
    with pytest.raises(ValueError, match="duplicate"):
        focus_timing(d, "hold all shared 1")
    del index["x"]
    with pytest.raises(ValueError, match="missing"):
        focus_timing(d, "hold all shared 1")


def test_no_partial_ranking_and_no_ambiguous_loop(tmp_path):
    pending = focus_timing(data(), "setup all shared 10")
    assert pending["status"] == "needs_baseline" and "segments" not in pending
    raw, client, _ = fixture(tmp_path, "repeat")
    d = explain_timing(
        raw, sha(raw), reports=tmp_path / "reports", client=client, segments=True
    )
    assert d["adverse_segments"] == {"x": []}
    assert focus_timing(d, "hold all shared 10")["matches"] == 0


@pytest.mark.parametrize(
    ("text", "short"),
    [
        (
            "检查所有退化的 setup 违例。有没有一段连线在至少16条路径上分别带来至少0.9 ps的不利贡献？",
            "setup all shared-wire >=16 0.9",
        ),
        (
            "新增退化的保持违例中，是否有一个单元段在不少于2条路径上各损失至少6 ps？",
            "hold new shared-cell >=2 6",
        ),
        (
            "原有退化的建立违例中是否存在同一段在至少3条路径上分别造成不低于1ps的损失？",
            "setup old shared >=3 1",
        ),
        (
            "Across all worsening hold violations, does any one segment cost at least 4 ps each on at least 20 paths?",
            "hold all shared >=20 4",
        ),
        (
            "Among persistent worsening setup violations does a single cell segment reduce slack by at least 3 ps per path on 3 or more paths?",
            "setup old shared-cell >=3 3",
        ),
    ],
)
def test_coverage_is_an_explicit_two_minimum_question(text, short):
    query = compile_timing_focus(short)
    assert query and query["limit"] == 1 and query["min_paths"] >= 2
    assert (
        compile_timing_focus(text)
        == compile_timing_focus(short.replace(">=", "≥"))
        == query
    )
    for phrase in (
        "，说明原因",
        " all corners",
        "，只算宏",
        " ignoring unknowns",
        "，用总和",
        "，且重跑",
        " excluding block A",
    ):
        assert compile_timing_focus(text.rstrip("？?") + phrase) is None


@pytest.mark.parametrize(
    "text",
    [
        "setup new shared >=1 1",
        "hold new shared >=0 0",
        "hold old shared >4 0.2",
        "setup all wire >=2 4",
        "setup all shared-cell >=2",
        "setup all shared-cell >=2 -1",
        "setup all shared-wire >=5 1ns",
        "setup all shared-wire >=5 1.0 2",
        "setup all shared-wire >=2.5 1.0",
        "所有退化的setup违例，是否有一段连线在至少2条路径上合计损失至少5ps？",
        "所有退化的setup违例，是否有一段连线在恰好2条路径上各损失至少5ps？",
        "所有退化的setup违例，是否有一段连线在至少2条路径上各带来至少5ps？",
        "Across all worsening hold violations, does any segment cost at least 4 ps on at least 20 paths?",
    ],
)
def test_decision_rejects_wrong_or_ambiguous_conditions(text):
    assert compile_timing_focus(text) is None


def test_coverage_false_differs_from_unknown_and_keeps_the_witness(tmp_path):
    d = segment_data(tmp_path)
    assert "meets" not in focus_timing(d, "hold new shared-cell 2 6")
    hit = focus_timing(d, "hold new shared-cell >=2 6")
    miss = focus_timing(d, "hold new shared-cell >=3 6")
    assert hit["meets"] is True and miss["meets"] is False
    assert hit["segments"] == miss["segments"] and hit["matches"] == 1
    empty = focus_timing(d, "hold new shared-cell >=2 6.001")
    assert empty["meets"] is False and empty["segments"] == []
    pending = focus_timing(data(), "setup all shared >=2 0")
    assert pending["status"] == "needs_baseline" and "meets" not in pending


@pytest.mark.parametrize(
    ("question", "code"),
    [
        (
            "Across all worsening hold violations, does any one segment cost at least 4 ps on each of at least 20 paths?",
            "hold all shared >=20 4",
        ),
        (
            "Across all worsening setup violations, find whether any segment reduces slack by at least 8.5ps each on 18 or more paths.",
            "setup all shared >=18 8.5",
        ),
        (
            "For all worsening setup violations is there a wire segment with at least 0.8 ps adverse effect per path on at least 11 paths?",
            "setup all shared-wire >=11 0.8",
        ),
        (
            "所有进一步退化的 hold 违例里，是否存在一个单元段，使至少20条路径的裕量各损失至少3.9ps？",
            "hold all shared-cell >=20 3.9",
        ),
        (
            "Among new setup violations does a cell arc cost at least 1 ps each on at least 2 paths?",
            "setup new shared-cell >=2 1",
        ),
    ],
)
def test_explicit_per_path_phrases(question, code):
    assert compile_timing_focus(question) == compile_timing_focus(code)
    for bad, changed in [
        ("worsening ", ""),
        ("adverse effect", "delay"),
        ("each", "all"),
        ("各损失", "合计损失"),
        ("至少", "恰好"),
        ("at least", "more than"),
    ]:
        if bad in question:
            assert compile_timing_focus(question.replace(bad, changed)) is None
