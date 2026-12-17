"""Typed selectors for bounded conjunctions and observations."""

from __future__ import annotations

import re

CHANGES = {"added_count", "removed_count", "master_changed_count", "common_count"}
TIMING = {
    kind + "_" + metric + "_ns"
    for kind in ("setup", "hold")
    for metric in ("slack", "arrival", "required", "cell_increment", "wire_increment")
}
PHYSICAL = CHANGES | {
    "instance_count",
    "standard_cell_count",
    "macro_count",
    "net_count",
    "max_fanout",
    "receiving_instance_count",
}


_STAGE_TIMING = {
    "min_period_ns",
    "max_period_ns",
    "virtual_clock_count",
    "physical_clock_count",
    "max_slack_ns",
    "min_slack_ns",
}
_STAGE_PHYSICAL = {
    "macro_area_percent",
    "instance_count",
    "standard_cell_count",
    "macro_count",
    "net_count",
}
_DELTAS = {"delta_" + k for k in _STAGE_TIMING | _STAGE_PHYSICAL}
TRANSITIONS = CHANGES | _DELTAS
FIELDS = TIMING | PHYSICAL | _STAGE_TIMING | _STAGE_PHYSICAL | _DELTAS


def origin_domains(measures: str) -> set[str]:
    fields = measure_fields(measures)
    initial = {k.removeprefix("delta_") for k in fields & _DELTAS}
    result = {"physical"} if fields & CHANGES or initial & _STAGE_PHYSICAL else set()
    if initial & _STAGE_TIMING:
        result.add("timing")
    return result


def measure_fields(measures: str) -> set[str]:
    return {field for field, _, _ in measure_terms(measures)}


def measure_terms(measures: str) -> list[tuple[str, str | None, str | None]]:
    if not isinstance(measures, str):
        raise ValueError("expected comma-separated field names or comparisons")
    terms = measures.split(",")
    if not 1 <= len(terms) <= 8 or len(set(terms)) != len(terms):
        raise ValueError("expected 1..8 distinct observations")
    parsed = []
    tests = set()
    for term in terms:
        match = re.fullmatch(
            r"([a-z_]+)(?:(<=|>=|<|>|=)(-?[0-9]{1,12}(?:\.[0-9]{1,12})?))?", term
        )
        if not match or match[1] not in FIELDS:
            raise ValueError("invalid measurement field or comparison")
        if (
            match[2]
            and not match[1].endswith(("_ns", "_percent"))
            and not (
                match[3].removeprefix("-") if match[1] in _DELTAS else match[3]
            ).isdigit()
        ):
            raise ValueError("expected an integer count (signed for changes)")
        parsed.append(match.groups())
        tests.add(bool(match[2]))
    if len(tests) != 1:
        raise ValueError("cannot mix measurements and comparisons")
    return parsed


def measurement_domains(measures: str) -> set[str]:
    """Required destination capabilities. See origin_domains for transitions."""
    fields = measure_fields(measures)
    fields.update(k.removeprefix("delta_") for k in fields & _DELTAS)
    return {
        key
        for key, names in (
            ("timing", TIMING | _STAGE_TIMING),
            ("physical", PHYSICAL | _STAGE_PHYSICAL),
        )
        if fields & names
    }
