"""Shared experiment identity, navigation and receipt presentation."""

import json
from collections import Counter
from dataclasses import dataclass

from rich.text import Text
from textual.message import Message

from ..models import MISSING, JsonObject


@dataclass(frozen=True, slots=True)
class ExperimentSelection:
    design: str
    key: str
    has_result: bool


class AskAgent(Message):
    def __init__(self, selection: ExperimentSelection) -> None:
        super().__init__()
        self.selection = selection


class ExperimentJump(Message):
    def __init__(self, view: str, design: str, identifier: str) -> None:
        super().__init__()
        self.view, self.design, self.identifier = view, design, identifier


def experiment_run_id(detail: JsonObject) -> str | None:
    result = detail.get("result") or {}
    if run_id := result.get("run_id") or detail.get("status", {}).get("run_id"):
        return run_id
    runs = {row["run_id"] for row in detail.get("lifecycle", []) if row.get("run_id")}
    return next(iter(runs)) if len(runs) == 1 else None


def preferred_snapshot(snapshots: dict[str, str]) -> str | None:
    return (
        snapshots.get("opensta")
        or snapshots.get("opendb")
        or next(iter(snapshots.values()), None)
    )


def receipt_text(detail: JsonObject, *, strategy_first: bool = False) -> Text:
    status = detail["status"]
    identity = (
        f"{detail['design_id']}/{detail['key']} · {status.get('status', MISSING)}"
    )
    text = Text(identity + "\n", style="bold #e2e8f0")
    branches = detail.get("branch_outcomes") or []
    counts = Counter(branch.get("status") for branch in branches)
    result = detail.get("result") or {}
    request = detail.get("request", {})
    fields = [
        (
            f"Branch outcomes · {counts['delivered']} delivered / {counts['rejected']} rejected / {counts['pending']} pending",
            branches,
        ),
        ("Status receipt", status),
        ("Lifecycle receipts", detail.get("lifecycle")),
        (
            "Result provenance",
            {key: value for key, value in result.items() if key != "metrics"},
        ),
        ("Request and strategy overrides", request),
    ]
    if strategy_first:
        fields.insert(
            0,
            (
                "Strategy and budget",
                {
                    key: request[key]
                    for key in (
                        "strategy",
                        "operation",
                        "rounds",
                        "candidates",
                        "seconds",
                    )
                    if key in request
                },
            ),
        )
    for name, value in fields:
        text.append(f"\n{name}\n", style="bold #67e8f9")
        text.append(
            json.dumps(value, indent=2, ensure_ascii=False) if value else MISSING
        )
        text.append("\n")
    return text
