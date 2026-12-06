import pytest
from chipevolve_tui.models import (
    ClusterHealthSummary,
    DeltaDisplay,
    QorMetrics,
    compute_delta,
    extract_alerts,
    extract_qor,
    format_metric,
    timing_point_delay,
)


def test_qor_uses_exact_canonical_keys_and_top_level_route_drc():
    result = {
        "metrics": {
            "finish__timing__setup__ws": -0.15,
            "finish__timing__setup__tns": -2.3,
            "finish__timing__hold__ws": 0.051,
            "finish__timing__hold__tns": 0,
            "finish__power__total": 0.0000123,
            "finish__design__instance__area": 520.4,
            "finish__timing__drv__max_slew": 9,
            "finish__timing__drv__max_cap": 2.0,
            "finish__timing__drv__max_fanout": 3,
            "design__violations": 4,
            "route_drc": 100,
        },
        "route_drc": 5,
        "final_feasible": False,
    }
    assert extract_qor(result) == QorMetrics(
        -0.15, -2.3, 0.051, 0, 0.0000123, 520.4, 9, 2, 3, 4, 5
    )


@pytest.mark.parametrize("result", [None, {}, {"metrics": None}, {"metrics": []}])
def test_missing_metrics(result):
    assert extract_qor(result) == QorMetrics()


def test_invalid_numeric_values_are_unavailable():
    assert (
        extract_qor(
            {
                "metrics": {
                    "finish__timing__setup__ws": float("nan"),
                    "finish__timing__setup__tns": float("-inf"),
                    "finish__timing__hold__tns": "0.2",
                    "finish__power__total": -0.002,
                    "finish__design__instance__area": True,
                    "finish__timing__drv__max_cap": 0.4,
                    "design__violations": -1,
                },
                "route_drc": False,
            }
        )
        == QorMetrics()
    )
    assert format_metric(float("inf")) == "—"
    assert format_metric(-0.0) == "0"
    assert format_metric(0.0000123) == "1.23e-05"
    assert format_metric(1.2345, precision=3) == "1.23"


@pytest.mark.parametrize(
    ("candidate", "reference", "higher", "text", "polarity"),
    [
        (-0.1, -0.3, True, "+0.2", "better"),
        (-0.3, -0.1, True, "-0.2", "worse"),
        (0, 4, False, "-4", "better"),
        (4, 0, False, "+4", "worse"),
        (0, -0.0, True, "0", "neutral"),
        (None, 0, True, "—", "na"),
        (1, float("nan"), False, "—", "na"),
    ],
)
def test_delta(candidate, reference, higher, text, polarity):
    assert compute_delta(candidate, reference, higher_is_better=higher) == DeltaDisplay(
        text, polarity
    )


def test_timing_delay_requires_adjacent_source_points_with_arrivals():
    first = {"ordinal": 3, "path_section": "source_path", "arrival_ns": 0.2}
    second = {**first, "ordinal": 4, "arrival_ns": 0.35}
    assert timing_point_delay(first, second) == pytest.approx(0.15)
    assert timing_point_delay({}, first) is None
    assert timing_point_delay(first, {**second, "ordinal": 5}) is None
    assert (
        timing_point_delay(first, {**second, "path_section": "target_clock_path"})
        is None
    )
    assert timing_point_delay(first, {**second, "arrival_ns": None}) is None


def test_alerts_read_health_and_pending_work_receipts():
    health = {
        "kernel": {
            "status": "degraded",
            "workers": [{"state": "stale"}, {"state": "stopped"}],
            "queue": {"waiting": 3, "queued": 2, "retry_wait": 1},
            "capacity": {"cpu_cores": 16, "budget_cpu_cores": 10},
        },
        "data": {
            "status": "unavailable",
            "http_status": 502,
            "database": {"path": "/data/store"},
        },
    }
    cluster = ClusterHealthSummary.from_payload(health)
    assert (
        cluster.workers,
        cluster.active_workers,
        cluster.stale_workers,
        cluster.queued,
    ) == (2, 0, 1, 3)
    assert cluster.cpu_budget == 10
    assert cluster.database == {"path": "/data/store"}
    experiments = [
        {
            "design_id": "ibex",
            "key": "a",
            "status": {"status": "pending", "reason": "no_worker"},
        },
        {
            "design_id": "ibex",
            "key": "b",
            "status": {"status": "in_progress"},
            "lifecycle": [{"status": "waiting", "waiting_for": "worker claim"}],
        },
        {
            "design_id": "ibex",
            "key": "c",
            "status": {"status": "failed", "error_type": "WorkPending"},
        },
        {"design_id": "ibex", "key": "d", "status": {"status": "succeeded"}},
    ]
    runs = [
        {"run_id": "r1", "status": "timed_out", "terminal_reason": "wall budget"},
        {"run_id": "r2", "status": "failed"},
        {"run_id": "r3", "status": "queued"},
    ]
    assert [
        (alert.subject, alert.message)
        for alert in extract_alerts(health, experiments, runs)
    ] == [
        ("EF", "degraded"),
        ("DF", "unavailable (HTTP 502)"),
        ("EF workers", "No active workers"),
        ("EF workers", "1 stale"),
        ("ibex/a", "no_worker"),
        ("ibex/b", "worker claim"),
        ("ibex/c", "Work pending"),
        ("r1", "timed_out · wall budget"),
        ("r2", "failed"),
    ]
    assert extract_alerts({}, [], []) == []
