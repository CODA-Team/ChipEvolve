"""Bound distinct path coverage against exhaustive selection on small sets."""

from itertools import combinations
from random import Random

import pytest

from eda_ai_client import compile_timing_focus, focus_timing

from .test_timing_focus import data, segment_data


def select(paths, budget):
    pids = sorted(set("z").union(*paths))
    rows = [
        dict(
            check="setup",
            path_id=p,
            source="stored",
            slack_ps=-1,
            delta_ps=-1,
            group="g",
            corner="tt",
            analysis="max",
            source_clock="clk",
            target_clock="clk",
            source_clock_edge="rise",
            target_clock_edge="rise",
        )
        for p in pids
    ]
    evidence = dict(
        summary=dict(checks=dict(setup=dict(negative=len(rows), unresolved=0))),
        rows=rows,
        adverse_segments={
            p: [
                dict(from_pin=f"u{i}", to_pin="p", kind="wire", signed_ps="-1")
                for i, s in enumerate(paths)
                if p in s
            ]
            for p in pids
        },
    )
    return focus_timing(evidence, f"setup all cover {budget}")


def test_membership_and_bounds():
    result = select(["abcd", "abc", "bc", "cde", "abcd", "ef", "z"], 2)
    assert [s["rank"] for s in result["segments"]] == [1, 6]
    assert result["covered"] == result["coverable"] == 6
    assert result["top_covered"] == 4 and result["proven_optimal"]
    assert result["uncovered"] == [
        dict(path_id="z", reason="no_repeated_segment", delta_ps=-1)
    ]
    result = select(["abcd", "abe", "cdf"], 2)
    assert result["covered"] == 5 and result["upper_bound"] == 6
    assert not result["proven_optimal"]
    assert result["segments"][1]["additional_paths"] == ["e"]
    assert result["uncovered"][0]["reason"] == "budget"
    result = select(["abcdkl", "abefg", "cdhij", "efhi"], 3)
    assert result["method"] == "frequency"
    assert result["covered"] == result["top_covered"] == 12


def test_exhaustive_oracle():
    rng = Random(154)
    for _ in range(180):
        paths = [
            set(rng.sample("abcdefgh", rng.randrange(1, 8)))
            for _ in range(rng.randrange(10))
        ]
        ranked = sorted((s for s in paths if len(s) > 1), key=lambda s: -len(s))
        budget = rng.choice([1, 2, 3, 4, 999999999])
        result = select(paths, budget)
        assert result["matches"] == len(ranked)
        possible = set().union(*ranked)
        assert result["coverable"] == len(possible)
        assert len(result["segments"]) <= budget
        selected = set()
        for segment in result["segments"]:
            members = ranked[segment["rank"] - 1]
            assert members == {h["path_id"] for h in segment["paths"]}
            assert segment["additional_paths"] == sorted(members - selected)
            assert segment["additional_paths"]
            selected.update(members)
        assert result["covered"] == len(selected)
        assert result["top_covered"] == len(set().union(*ranked[:budget]))
        best = max(
            len(set().union(*comb))
            for comb in combinations(ranked, min(budget, len(ranked)))
        )
        assert (
            result["top_covered"]
            <= len(selected)
            <= best
            <= result["upper_bound"]
            <= len(possible)
        )
        assert result["proven_optimal"] == (len(selected) == result["upper_bound"])
        expected = set("z").union(*paths) - selected
        assert result["uncovered"] == [
            dict(
                path_id=p,
                delta_ps=-1,
                reason="budget" if p in possible else "no_repeated_segment",
            )
            for p in sorted(expected)
        ]


def test_scope_and_exact_minimum(tmp_path):
    d = segment_data(tmp_path)
    query = "hold new cover-cell 3 6"
    assert focus_timing(d, query)["covered"] == 2
    for code in [
        query + ".000000000000001",
        "hold all cover-wire 3",
        "hold old cover 1",
    ]:
        assert focus_timing(d, code)["covered"] == 0
    d["rows"][0].update(source_clock_edge="other", delta_ps=-50)
    result = focus_timing(d, query)
    assert result["regressions"] == 2 and result["matches"] == result["covered"] == 0
    assert result["uncovered"][0]["delta_ps"] == -50
    with pytest.raises(ValueError, match="outside"):
        focus_timing(d, "setup all cover 1")
    d["adverse_segments"]["x"][0]["signed_ps"] = "NaN"
    with pytest.raises(ValueError, match="range"):
        focus_timing(d, query)
    del d["adverse_segments"]["x"]
    with pytest.raises(ValueError, match="missing"):
        focus_timing(d, query)
    pending = focus_timing(data(), "setup all cover 3")
    assert pending["status"] == "needs_baseline" and "covered" not in pending


@pytest.mark.parametrize(
    ("text", "short"),
    [
        (
            "保持时间新增退化违例中，最多选 3 个重复不利单元段，尽量覆盖更多不同路径，每条路径损失至少 6 ps",
            "hold new cover-cell 3 6",
        ),
        (
            "建立全部退化违例中，最多检查2个重复段，尽可能多地覆盖不同路径",
            "setup all cover 2",
        ),
        (
            "For persistent worsening setup violations, pick up to 1 repeated wire segment to cover as many distinct paths as possible with at least 1.5 ps loss per path.",
            "setup old cover-wire 1 1.5",
        ),
        (
            "Among all worsening hold violations choose up to 3 repeated segments to cover as many distinct paths as possible",
            "hold all cover 3",
        ),
    ],
)
def test_questions(text, short):
    assert compile_timing_focus(short)
    assert compile_timing_focus(text) == compile_timing_focus(short)
    for suffix in ("，并且找出根因", " and rerun", " excluding clk1", " for corner TT"):
        assert compile_timing_focus(text.rstrip(".") + suffix) is None
    for bad in (
        "hold all cover >=2 6",
        "hold new cover-cell 0",
        "setup all cover 2 1ns",
    ):
        assert compile_timing_focus(bad) is None
