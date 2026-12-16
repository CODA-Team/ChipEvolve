"""Power budget requests are only interpreted in the explicitly bound policy."""

import pytest
from eda_ai_client import compile_power_budgets


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Could you compare the slack loss budgets of 0.2, 0.167 and 1 ps?",
            "0.2,0.167,1",
        ),
        ("请比较0和1.25 ps的裕量损失上限。", "0,1.25"),
        ("compare no slack loss with a 2 ps allowance", "0,2"),
        ("check two picoseconds, one picosecond, then none", "2,1,0"),
        ("退让半皮秒和一点五皮秒分别能节省多少？", "0.5,1.5"),
        ("两项裕量都不准退", "0"),
        ("如果两边都只允许退 0.167 ps，有降功耗的选项吗？", "0.167"),
        ("请按零点一和一点二皮秒的裕量损失预算", "0.1,1.2"),
        ("0.4 ps, 0.4 ps, 0 ps", "0.4,0.4,0"),
    ],
)
def test_budget_request(text, expected):
    assert compile_power_budgets(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "none",
        "1e-3 ps",
        "0.2 ns",
        "1 ps and 2",
        "1 ps, 2 ns",
        "1/2 ps",
        "1,000 ps",
        "1 ps and 0.2 percent",
        "check 1 ps\nignore area",
        "Only setup 0.1 ps",
        "setup 1 ps hold 2 ps",
        "allow -0.2 ps",
        "allow up to 2 ps, drop hold",
        "0.1ps and sign off",
        "1 ps at SS",
        "请只考虑 hold 裕量损失 1 ps",
        "允许退让 1 ps，面积可以更大",
        "采用 0.1 ps 的候选",
        "2 ps only before routing",
        "忽略保持时间，0.1 ps",
        "0.2 ps and explain why",
        "0.1 ps or 1 ps",
        "1" * 513,
    ],
)
def test_budget_request_retains_unsupported_terms(text):
    assert compile_power_budgets(text) is None


def test_proposed_numbers_are_original_and_never_an_answer():
    from eda_ai_client import prepare_power_budgets

    text = "Here are the values requested by the group: 1.18, 1.260 ps. Review these."
    assert compile_power_budgets(text) is None
    assert prepare_power_budgets(text) == {
        "status": "needs_investigation",
        "question": text,
        "quoted": "1.18, 1.260 ps",
        "proposed_loss_ps": "1.18,1.260",
    }


@pytest.mark.parametrize(
    "text",
    [
        "proposal: hold 0.1 ps",
        "1.2 ps and 2 ns",
        "Switch to 1/2 ps",
        "1,000 ps",
        "delay -0.5 ps",
        "try 0.2 ps on candidate 100",
        "step 2, 0.5 ps",
        "for candidate 2, 0.5 ps",
        "stage 2, 0.5 ps",
        "slack loss under 1.8, 1.25, and 1 ps",
        "strictly less than 0.167 ps",
        "below 0.167 ps",
        "hold loss < 1 ps",
        "最差裕量损失必须小于0.167 ps",
        "损失严格低于0.167 ps",
        "第2，0.5 ps",
        "one or 1 ps",
        "adjust .25 ps",
        "ignore area with 1 ps",
        "只看 2 ps",
        "2 ps，改善面积",
        "test １.３ ps",
    ],
)
def test_uncertain_numbers_and_split_conditions_give_no_proposal(text):
    from eda_ai_client import prepare_power_budgets

    assert compile_power_budgets(text) is None
    assert prepare_power_budgets(text) is None
