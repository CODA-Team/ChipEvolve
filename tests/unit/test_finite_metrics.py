import pytest

from goalevolve.core.contracts import build_contract
from goalevolve.evaluation.contest2026 import _read_metrics


@pytest.mark.parametrize(
    "metric,value",
    [
        ("tns", "NaN"),
        ("leakage_power", "-Inf"),
        ("total_power", "Inf"),
        ("slew_over_count", "NaN"),
        ("tool_runtime", "1e999"),
        ("flow_runtime", "Inf"),
        ("leakage_power", "1e308"),
    ],
)
def test_native_csv_rejects_nonfinite_metrics(tmp_path, metric, value):
    path = tmp_path / "metrics.csv"
    path.write_text(f"design,power_unit,{metric}\nunit,w,{value}\n")
    with pytest.raises(ValueError, match=f"Non-finite.*{metric}"):
        _read_metrics(path)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "-inf"])
def test_goal_contract_rejects_nonfinite_observations(value):
    contract = build_contract(
        design="unit",
        baseline_metrics={"tns_abs_ns": 10},
        target_metrics={"tns_abs_ns": 5},
        hard_metrics={"tns_abs_ns"},
    )
    for measure in (contract.evaluate, contract.hard_violations):
        with pytest.raises(ValueError, match="Non-finite Goal metric: tns_abs_ns"):
            measure({"tns_abs_ns": value})
