"""Display models and calculations independent of Textual."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

JsonObject = dict[str, Any]
Number = int | float
Polarity = Literal["better", "worse", "neutral", "na"]
MISSING = "—"

_METRIC_KEYS = (
    "finish__timing__setup__ws",
    "finish__timing__setup__tns",
    "finish__timing__hold__ws",
    "finish__timing__hold__tns",
    "finish__power__total",
    "finish__design__instance__area",
    "finish__timing__drv__max_slew",
    "finish__timing__drv__max_cap",
    "finish__timing__drv__max_fanout",
    "design__violations",
)


def _number(value: Any) -> Number | None:
    if type(value) is int or isinstance(value, float) and math.isfinite(value):
        return value
    return None


def _count(value: Any) -> int | None:
    number = _number(value)
    if number is not None and number >= 0 and int(number) == number:
        return int(number)
    return None


@dataclass(frozen=True, slots=True)
class QorMetrics:
    setup_wns: Number | None = None
    setup_tns: Number | None = None
    hold_wns: Number | None = None
    hold_tns: Number | None = None
    power: Number | None = None
    area: Number | None = None
    max_slew: int | None = None
    max_cap: int | None = None
    max_fanout: int | None = None
    placement_violations: int | None = None
    route_drc: int | None = None


def extract_qor(result: JsonObject | None) -> QorMetrics:
    result = result or {}
    metrics = result.get("metrics")
    if not isinstance(metrics, dict):
        metrics = {}
    timing = [_number(metrics.get(key)) for key in _METRIC_KEYS[:4]]
    physical = [_number(metrics.get(key)) for key in _METRIC_KEYS[4:6]]
    counts = [_count(metrics.get(key)) for key in _METRIC_KEYS[6:]]
    return QorMetrics(
        *timing,
        *(value if value is not None and value >= 0 else None for value in physical),
        *counts,
        _count(result.get("route_drc")),
    )


def format_metric(value: Number | None, *, precision: int = 4) -> str:
    value = _number(value)
    if value is None:
        return MISSING
    return (
        str(value) if isinstance(value, int) else format(value or 0.0, f".{precision}g")
    )


def timing_point_delay(previous: JsonObject, point: JsonObject) -> Number | None:
    """Compute the arrival increment between adjacent data-path points in ns."""
    ordinal = previous.get("ordinal")
    if (
        previous.get("path_section") != "source_path"
        or point.get("path_section") != "source_path"
        or type(ordinal) is not int
        or point.get("ordinal") != ordinal + 1
    ):
        return None
    before, after = (
        _number(previous.get("arrival_ns")),
        _number(point.get("arrival_ns")),
    )
    return _number(after - before) if before is not None and after is not None else None


@dataclass(frozen=True, slots=True)
class DeltaDisplay:
    text: str
    polarity: Polarity


def compute_delta(
    candidate: Number | None, reference: Number | None, *, higher_is_better: bool
) -> DeltaDisplay:
    candidate, reference = _number(candidate), _number(reference)
    if candidate is None or reference is None:
        return DeltaDisplay(MISSING, "na")
    if candidate == reference:
        return DeltaDisplay("0", "neutral")
    delta = candidate - reference
    polarity = "better" if (candidate > reference) == higher_is_better else "worse"
    prefix = "+" if delta > 0 else ""
    return DeltaDisplay(prefix + format_metric(delta), polarity)


@dataclass(frozen=True, slots=True)
class ClusterHealthSummary:
    ef_status: str
    df_status: str
    workers: int | None
    active_workers: int | None
    stale_workers: int
    queued: int | None
    cpu_capacity: Number | None
    cpu_budget: Number | None
    memory_capacity: Number | None
    memory_budget: Number | None
    database: JsonObject

    @classmethod
    def from_payload(cls, health: JsonObject) -> ClusterHealthSummary:
        kernel, data = health.get("kernel", {}), health.get("data", {})
        capacity = kernel.get("capacity", {})
        workers = kernel.get("workers")
        return cls(
            ef_status=kernel.get("status", "unknown"),
            df_status=data.get("status", "unknown"),
            workers=len(workers) if workers is not None else None,
            active_workers=sum(
                worker.get("state") not in {"stale", "stopped"} for worker in workers
            )
            if workers is not None
            else None,
            stale_workers=sum(
                worker.get("state") == "stale" for worker in (workers or [])
            ),
            queued=kernel.get("queue", {}).get("waiting"),
            cpu_capacity=capacity.get("cpu_cores"),
            cpu_budget=capacity.get("budget_cpu_cores"),
            memory_capacity=capacity.get("memory_bytes"),
            memory_budget=capacity.get("budget_memory_bytes"),
            database=data.get("database", {}),
        )


def format_memory(value: Number | None) -> str:
    return f"{value / 1024**3:.3g} GiB" if value is not None else MISSING


@dataclass(frozen=True, slots=True)
class ExperimentRow:
    design_id: str
    key: str
    capability: str
    status: str
    qor: QorMetrics
    final_feasible: bool | None
    has_result: bool = False

    @classmethod
    def from_payload(cls, experiment: JsonObject) -> ExperimentRow:
        result = experiment.get("result") or {}
        return cls(
            experiment["design_id"],
            experiment["key"],
            experiment["capability"],
            experiment["status"].get("status", "unknown"),
            extract_qor(result),
            result.get("final_feasible"),
            experiment.get("has_result", False),
        )


@dataclass(frozen=True, slots=True)
class RunRow:
    run_id: str
    design_id: str
    plugin_id: str | None
    status: str
    waiting_for: str | None
    task_id: str

    @classmethod
    def from_payload(cls, run: JsonObject) -> RunRow:
        return cls(
            run["run_id"],
            run["design_id"],
            run.get("plugin_id"),
            run["status"],
            run.get("waiting_for"),
            run["task_id"],
        )

    def cells(self) -> tuple[str, ...]:
        return (
            self.run_id,
            self.design_id,
            self.plugin_id or MISSING,
            self.status,
            self.waiting_for or MISSING,
            self.task_id,
        )


@dataclass(frozen=True, slots=True)
class AlertItem:
    severity: Literal["warning", "error"]
    subject: str
    message: str


def extract_alerts(
    health: JsonObject, experiments: list[JsonObject], runs: list[JsonObject]
) -> list[AlertItem]:
    summary = ClusterHealthSummary.from_payload(health)
    alerts: list[AlertItem] = []
    for label, key, status in (
        ("EF", "kernel", summary.ef_status),
        ("DF", "data", summary.df_status),
    ):
        if status not in {"ok", "unknown"}:
            http_status = health.get(key, {}).get("http_status")
            suffix = f" (HTTP {http_status})" if http_status else ""
            alerts.append(AlertItem("warning", label, status + suffix))
    if summary.active_workers == 0:
        alerts.append(AlertItem("warning", "EF workers", "No active workers"))
    if summary.stale_workers:
        alerts.append(
            AlertItem("warning", "EF workers", f"{summary.stale_workers} stale")
        )
    pending = {"pending", "workpending", "waiting", "reconnecting", "work_pending"}
    for experiment in experiments:
        receipts = [experiment["status"], *experiment.get("lifecycle", [])]
        for receipt in receipts:
            if (
                str(receipt.get("status", "")).casefold() in pending
                or str(receipt.get("state", "")).casefold() in pending
                or receipt.get("error_type") == "WorkPending"
            ):
                subject = f"{experiment['design_id']}/{experiment['key']}"
                reason = (
                    receipt.get("reason")
                    or receipt.get("waiting_for")
                    or "Work pending"
                )
                alerts.append(AlertItem("warning", subject, reason))
                break
    for run in runs:
        if run["status"] in {"failed", "timed_out"}:
            reason = run.get("terminal_reason")
            message = f"{run['status']} · {reason}" if reason else run["status"]
            alerts.append(AlertItem("error", run["run_id"], message))
    return alerts


def experiment_activity(experiment: JsonObject) -> bool:
    active = {"in_progress", "queued", "retry_wait", "running", "preparing"}
    pending = {"pending", "workpending", "waiting", "reconnecting", "work_pending"}
    return any(
        str(receipt.get("status", "")).casefold() in active | pending
        or str(receipt.get("state", "")).casefold() in pending
        or receipt.get("error_type") == "WorkPending"
        for receipt in (experiment["status"], *experiment.get("lifecycle", ()))
    )
