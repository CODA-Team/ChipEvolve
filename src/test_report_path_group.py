import pytest
from main_orch import make_report_cmd


@pytest.mark.parametrize(
    ("setting", "expected"),
    [
        (None, "reg2reg"), ("all", None), ("ALL", None), ("", None),
        ("reg2out", "reg2out"), ("domain_1/clk.out:reg-2", "domain_1/clk.out:reg-2"),
    ],
)
def test_report_path_group(monkeypatch, setting, expected):
    if setting is None:
        monkeypatch.delenv("TIMINGECO_PATH_GROUP", raising=False)
    else:
        monkeypatch.setenv("TIMINGECO_PATH_GROUP", setting)

    option = f"-path_group {{{expected}}} " if expected else ""
    assert make_report_cmd("timing.rpt", 7) == (
        "report_checks -slack_max 0 -fields {slew input_pins cap fanout net} "
        f"{option}-group_path_count 7 -endpoint_path_count 1 > timing.rpt"
    )


@pytest.mark.parametrize("character", [";", "[", "]", "$", "{", "}", " ", "\t", "\n", "'", '"', "\\"])
def test_report_path_group_rejects_tcl_metacharacters(monkeypatch, character):
    monkeypatch.setenv("TIMINGECO_PATH_GROUP", f"reg{character}group")
    with pytest.raises(ValueError, match="TIMINGECO_PATH_GROUP"):
        make_report_cmd("timing.rpt")
