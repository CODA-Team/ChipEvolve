"""Raw messages are indivisible even when a request expands to two checks."""

import pytest
from eda_ai_client import compile_timing_requests


def compile_list(*texts, check="both"):
    return compile_timing_requests(list(texts), check=check)


CN = "在全部恶化的 setup 和 hold 违例中，分别选 2 和 4 个重复不利段，尽量多覆盖不同路径。"
EN = "For all worsening setup and hold violations, select repeated adverse segments to cover as many distinct paths as possible."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (CN, "both all cover 2/4"),
        (
            "所有进一步退化的建立和保持违例里，每类最多选两段重复出现的不利段，按覆盖不同路径越多越好。",
            "both all cover 2",
        ),
        (
            "只看新转负的，setup 和 hold 各选 2 个重复不利段，覆盖尽量多的不同路径。",
            "both new cover 2",
        ),
        (
            "在原有退化的建立时间和保持时间违例中，各选三个重复不利单元段，最大化不同路径覆盖，每条路径损失至少 0.02 ps。",
            "both old cover-cell 3 0.02",
        ),
        (
            "对于所有变差的建立时间和保持时间违规，请选择重复的不利段，以覆盖尽可能多的不同路径。限制：每个检查最多选2个。约束：仅限连线，每条路径必须从该段中损失至少0.9 ps。",
            "both all cover-wire 2 0.9",
        ),
        (
            EN
            + " Limit: up to 4 per check. Constraint: wires only, at least 2 ps loss on each path.",
            "both all cover-wire 4 2",
        ),
        (EN + " Limit: 3 for setup and 1 for hold.", "both all cover 3/1"),
        (
            "Choose up to 3 recurring loss segments per check to maximize distinct paths among all worsening setup and hold violations. Only include wires.",
            "both all cover-wire 3",
        ),
        (
            "Pick one shared harmful segment for setup and two for hold to reach as many different paths as possible among all worsening violations.",
            "both all cover 1/2",
        ),
        (
            "For persistent worsening setup violations, pick up to 2 recurring adverse cell segments to cover as many distinct paths as possible.",
            "setup old cover-cell 2",
        ),
    ],
)
def test_exact_scope(text, expected):
    result = compile_list(text, expected)
    assert result["segments"] is True
    assert result["items"][0]["selections"] == result["items"][1]["selections"]
    assert result["selections"]
    for extra in (
        " and rerun",
        ". Only top fanout",
        "，只看低温",
        "，解释原因",
        " except hold",
        ". Ignore missing baselines.",
        ". Limit: 2 per check.",
        ". Only include wires. Only include cells.",
    ):
        bad = compile_list(text.rstrip("。.") + extra)
        assert bad["items"][0]["reason"] == "unrecognized" and not bad["selections"]


@pytest.mark.parametrize(
    "bad",
    [
        "both all cover 2 0.5 and rerun",
        "both old cover-wire 1/0",
        "both new shared 3",
        "both all cover 1/2/3",
        "both all cover 0",
        "both new cover 1 1ns",
        "both all cover 2 -3",
        EN,
        EN + " Limit: 3 in total across both checks.",
        EN + " Choose 3.",
        EN + " Limit: 2 per check. Exclude macros.",
        EN + " Limit: 2 per check. Constraint: 1 ps total.",
        EN + " Limit: 2 per check. 3 per check.",
        EN.replace("and hold ", "") + " Limit: 3 for setup and 1 for hold.",
        EN.replace("worsening ", "") + " Limit: 3 per check.",
        EN.replace("distinct paths", "violations") + " Limit: 3 per check.",
        CN.replace("分别选 2 和 4", "选 2"),
        CN.replace("分别选", "各选"),
        CN.replace("分别选", "总共选"),
        CN.replace("全部恶化", "持续恶化"),
        CN.replace("和 hold", ""),
        CN.replace("不利", "有利"),
        CN.replace("2 和 4", "两到四"),
        CN + "每次检查最多选2个。",
        "setup " * 90,
    ],
)
def test_no_partial_interpretation(bad):
    assert compile_list(bad) == dict(
        items=[dict(question=bad, reason="unrecognized")], selections=[], segments=False
    )


def test_ordered_shared_refs_and_check_scope():
    texts = [
        CN,
        "hold all cover 4",
        "setup all shared-wire >=3 0.9",
        "unknown",
        CN,
        "setup new loss 2",
        "setup new loss 2",
    ]
    result = compile_list(*texts)
    assert result["selections"] == [
        "setup all cover 2",
        "hold all cover 4",
        texts[2],
        texts[5],
    ]
    assert [x["question"] for x in result["items"]] == texts
    assert [x.get("selections") for x in result["items"]] == [
        [1, 2],
        [2],
        [3],
        None,
        [1, 2],
        [4],
        [4],
    ]
    result = compile_list(CN, "hold new loss 3", check="hold")
    assert result["items"][0] == dict(question=CN, reason="outside_review")
    assert result["selections"] == ["hold new loss 3"] and not result["segments"]


@pytest.mark.parametrize(
    "questions", [[], {}, [1], [""], ["x\ny"], [None], "setup all cover 3"]
)
def test_malformed(questions):
    with pytest.raises(ValueError):
        compile_timing_requests(questions, check="both")
    with pytest.raises(ValueError):
        compile_timing_requests(["hold all cover 3"], check="other")


RULE = "从所有恶化的建立和保持违例中各挑最多{n}个反复出现的不利段，覆盖尽可能多的不同路径。每条路径在该段损失至少{ps}ps。"
CODES = ["setup all cover {n} {ps}", "hold all cover {n} {ps}"]


def test_literal_numeric_bindings():
    question = RULE.format(n=4, ps="0.5000")
    assert not compile_list(question)["selections"]
    bad = [
        question + "重跑",
        question.replace("所有", "原有"),
        question.replace("4", "0"),
        question.replace("0.5000", "-1"),
        question.replace("ps", "ns"),
        question.replace("4", "4或5"),
    ]
    plan = compile_timing_requests(
        [question, *bad], check="both", templates={RULE: CODES}
    )
    assert plan["selections"] == ["setup all cover 4 0.5000", "hold all cover 4 0.5000"]
    assert plan["items"][0] == dict(
        question=question, selections=[1, 2], source="template"
    )
    assert all(i["reason"] == "unrecognized" for i in plan["items"][1:])
    assert not compile_timing_requests(
        [question], check="setup", templates={RULE: CODES}
    )["selections"]


def test_ambiguous_or_malformed_rule_never_falls_back():
    q = "Check (A+B) for 2 paths."
    rules = {"Check (A+B) for {n} paths.": ["setup all shared >={n} 2"]}
    plan = compile_timing_requests(
        [q, q.replace("(A+B)", "AAAB"), q.replace("2", "1")],
        check="both",
        templates=rules,
    )
    assert plan["selections"] == ["setup all shared >=2 2"]
    assert "reason" in plan["items"][1] and "reason" in plan["items"][2]
    rules[q] = ["hold all cover 2"]
    rules["setup all loss 2"] = ["setup all slack 2"]
    plan = compile_timing_requests(
        [q, "setup all loss 2"], check="both", templates=rules
    )
    assert not plan["selections"] and all(
        i["reason"] == "ambiguous" for i in plan["items"]
    )


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {1: CODES},
        {" ": CODES},
        {"{n}": ["hold all cover {n}"]},
        {"ask {n}{ps}": CODES},
        {"ask 1{n}": ["setup all cover {n}"]},
        {"ask {n}.5": ["setup all cover {n}"]},
        {"ask {n} {n}": ["setup all cover {n}"]},
        {"ask {c}": ["hold all loss 1"]},
        {RULE: []},
        {RULE: [1]},
        {RULE: ["hold all cover {n}"]},
        {RULE: ["setup all cover {ps} {n}"]},
        {RULE: ["setup all cover {n} {ps}", "setup all cover 1 2"]},
        {RULE: ["hold old cover {n} {ps} and explain"]},
    ],
)
def test_invalid_approval(bad):
    with pytest.raises(ValueError):
        compile_timing_requests(["setup all cover 1"], check="both", templates=bad)
