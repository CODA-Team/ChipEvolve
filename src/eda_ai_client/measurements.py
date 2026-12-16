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


def measure_fields(measures: str) -> set[str]:
    if not isinstance(measures, str):
        raise ValueError("expected comma-separated field names or comparisons")
    terms = measures.split(",")
    if not 1 <= len(terms) <= 8 or len(set(terms)) != len(terms):
        raise ValueError("expected 1..8 distinct observations")
    fields = set()
    tests = set()
    for term in terms:
        match = re.fullmatch(
            r"([a-z_]+)(?:(<=|>=|<|>|=)(-?[0-9]{1,12}(?:\.[0-9]{1,12})?))?", term
        )
        if not match or match[1] not in (TIMING | PHYSICAL):
            raise ValueError("invalid measurement field or comparison")
        if match[2] and match[1] not in TIMING and not match[3].isdigit():
            raise ValueError("count thresholds require unsigned integers")
        fields.add(match[1])
        tests.add(bool(match[2]))
    if len(tests) != 1:
        raise ValueError("cannot mix measurements and comparisons")
    return fields


def measurement_domains(measures: str) -> set[str]:
    """Required destination capabilities. A transition also needs a physical origin."""
    fields = measure_fields(measures)
    return {
        key
        for key, names in (("timing", TIMING), ("physical", PHYSICAL))
        if fields & names
    }
