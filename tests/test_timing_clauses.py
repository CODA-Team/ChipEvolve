"""Composed timing instructions must preserve the scope of every operation."""

from itertools import permutations

import pytest
from eda_ai_client import compile_timing_requests

EN = (
    "Scope: all worsening setup and hold violations",
    "Select up to 3 recurring adverse wire segments per check",
    "Cover as many distinct paths as possible",
    "At least 0.9 ps loss per path",
)
CN = (
    "在所有退化的建立和保持违例中",
    "各选最多3个重复不利连线段",
    "尽量覆盖更多不同路径",
    "每条路径损失至少0.9 ps",
)
CODES = ["setup all cover-wire 3 0.9", "hold all cover-wire 3 0.9"]


@pytest.mark.parametrize(("sep", "phrases"), [(". ", EN), ("。", CN)])
def test_handoff_permutations(sep, phrases):
    cases = [sep.join(p) for p in permutations(phrases)]
    plan = compile_timing_requests(cases, check="both")
    assert plan["items"] == [dict(question=q, selections=[1, 2]) for q in cases]
    assert plan["selections"] == CODES
    assert plan["segments"] is True
    for extra in (
        "需要排除时钟域 B",
        "except nets on CLK",
        "also estimate power",
        "只看单元",
        "1 ps",
        "Only include cells",
        "Limit: 3 per check",
        *phrases,
    ):
        result = compile_timing_requests([q + sep + extra for q in cases], check="both")
        assert all(x.get("reason") == "unrecognized" for x in result["items"])
        assert not result["selections"]


@pytest.mark.parametrize(
    ("change", "replacement"),
    [
        (" and hold", " or hold"),
        ("all worsening", "all"),
        ("all worsening", "some worsening"),
        ("setup and hold", "setup and hold slow corner"),
        ("up to", "more than"),
        ("up to", "exactly"),
        ("up to", "up to -"),
        ("3 recurring", "3.5 recurring"),
        ("3 recurring", "03 recurring"),
        ("3 recurring", "3 paths per recurring"),
        ("per check", "in total"),
        (" per check", ""),
        ("adverse", "positive"),
        ("recurring", ""),
        ("wire", "clock"),
        ("distinct", "overlapping"),
        ("At least", "More than"),
        ("0.9", "-0.9"),
        ("0.9", "0.9 or 1"),
        ("ps", "ns"),
        ("per path", "in total"),
    ],
)
def test_unbound_constraint(change, replacement):
    full = ". ".join(EN)
    q = full.replace(change, replacement)
    assert q != full
    assert not compile_timing_requests([q], check="both")["selections"]


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        (
            "Focus on all worsening violations. For setup and hold checks, cover as many distinct paths as possible using up to 5 recurring adverse segments per check. Wires only.",
            ["setup all cover-wire 5", "hold all cover-wire 5"],
        ),
        (
            "每次检查最多选2个重复不利单元段，尽量覆盖更多不同路径。在全部退化的保持违例中。",
            ["hold all cover-cell 2"],
        ),
        (
            "在所有退化的建立和保持违例中，各选3个重复不利段，尽量覆盖更多不同路径。另外列出setup全部违例中裕量降幅最大的前2条路径。",
            ["setup all cover 3", "hold all cover 3", "setup all loss 2"],
        ),
        (
            ". ".join(EN)
            + ". Also independently list the top 2 all setup violations by largest slack drop.",
            [*CODES, "setup all loss 2"],
        ),
        (
            "setup new loss 3；保持全部违例中，给出目标裕量最差的前2条路径。",
            ["setup new loss 3", "hold all slack 2"],
        ),
        (
            "setup all shared >=2 0.9; hold all loss 3; setup all shared >=2 0.9",
            ["setup all shared >=2 0.9", "hold all loss 3", "setup all shared >=2 0.9"],
        ),
    ],
)
def test_multiple_selections_in_one_intact_message(text, codes):
    item = compile_timing_requests([text], check="both")
    assert [item["selections"][n - 1] for n in item["items"][0]["selections"]] == codes
    assert item["items"][0]["question"] == text
    if any(c.startswith("hold") for c in codes):
        narrower = compile_timing_requests([text], check="setup")
        assert (
            not narrower["selections"]
            and narrower["items"][0]["reason"] == "outside_review"
        )


@pytest.mark.parametrize(
    "extra",
    [
        "",
        "lose 4",
        "setup new loss 2 if possible",
        "old cell 2",
        "fix them",
        "exclude hold",
        "skip the baseline",
        "hold all loss 3; run ECO",
        "hold all loss 2 unless setup fails",
        "; hold all loss 3",
        "my approved ranking",
    ],
)
def test_never_chain_approvals_or_drop_conditions(extra):
    q = ". ".join(EN) + "; " + extra
    result = compile_timing_requests(
        [q], check="both", templates={"my approved ranking": ["hold new cell 4"]}
    )
    assert result["items"] == [dict(question=q, reason="unrecognized")]
    assert not result["selections"] and not result["segments"]
