"""Execute a bounded list of scalar observations over the requested sources."""

import math
import operator
import re
from decimal import Decimal

from . import inspection_index

_CHANGES = {"added_count", "removed_count", "master_changed_count", "common_count"}
_INVENTORY = {"instance_count", "net_count", "macro_count", "standard_cell_count"}
_NET = {"max_fanout", "receiving_instance_count"}
_PATH = {
    "slack_ns",
    "cell_increment_ns",
    "wire_increment_ns",
    "arrival_ns",
    "required_ns",
}
_TIMING = {kind + "_" + key for kind in ("setup", "hold") for key in _PATH}
_CLOCK = {
    "max_period_ns",
    "min_period_ns",
    "virtual_clock_count",
    "physical_clock_count",
}
_STAGE = {
    "macro_area_percent": "core",
    **dict.fromkeys(_CLOCK, "clocks"),
    "max_slack_ns": "max",
    "min_slack_ns": "min",
}
_DELTAS = {"delta_" + k for k in _INVENTORY | _STAGE.keys()}
_FIELDS = _CHANGES | _INVENTORY | _NET | _TIMING | _STAGE.keys() | _DELTAS
_COMPARE = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "=": operator.eq,
}


def parse(raw, fields=_FIELDS, *, conditions_only=False):
    terms = raw.split(",")
    if not 1 <= len(terms) <= 8 or len(set(terms)) != len(terms):
        raise ValueError("expected 1..8 distinct observations")
    result = []
    for term in terms:
        match = re.fullmatch(
            r"([a-z_]+)(?:(<=|>=|<|>|=)(-?[0-9]{1,12}(?:\.[0-9]{1,12})?))?", term
        )
        if not match or match[1] not in fields:
            raise ValueError("invalid field, relation or threshold")
        key, op, value = match.groups()
        if (
            op
            and not key.endswith(("_ns", "_percent"))
            and not (
                value[1:] if key in _DELTAS and value.startswith("-") else value
            ).isdigit()
        ):
            raise ValueError("expected an integer count (signed for changes)")
        if (conditions_only and not op) or (result and bool(op) != bool(result[0][1])):
            raise ValueError("supply only comparisons or only field names")
        result.append((key, op, value))
    return result


def compare(book, values, terms):
    checks = []
    for key, op, threshold in terms:
        value = values[key]
        if type(value) not in (int, float) or not math.isfinite(value):
            book.missing.append("measurement." + key)
            return []
        checks.append(
            dict(
                field=key,
                observed=value,
                relation=op,
                threshold=threshold,
                matched=_COMPARE[op](Decimal(str(value)), Decimal(threshold)),
            )
        )
    return checks


def _inventory(book, target, fields):
    sid = target["snapshot_id"]
    meta = inspection_index.catalog(book.store.connection_for(sid), sid)
    summary = target.get("run_summary", {})
    coverage = target.get("coverage", {})
    values = {}
    classification = bool({"macro_count", "standard_cell_count"} & fields)
    for kind in ("instance", "net"):
        field = kind + "_count"
        if field not in fields and not (kind == "instance" and classification):
            continue
        n = meta[kind + "s"] if meta else None
        if n is None:
            n = book.store.count_records(
                sid, "entities", where="json_extract(payload,'$.kind')=?", params=[kind]
            )
        if (
            type(summary.get(field)) is not int
            or summary[field] != n
            or coverage.get(kind + "s") != "parsed"
        ):
            book.missing.append("population." + field)
        values[field] = n
    if classification:
        conn = book.store.connection_for(sid)
        if meta and meta["instances"] is not None:
            sql = "SELECT is_macro,count(*) FROM main.inspection_cells_v1 WHERE snapshot_id=? GROUP BY 1"
        else:
            sql = f"""SELECT {inspection_index.CLASS},count(*) FROM records o WHERE snapshot_id=?
                     AND record_type='entities' AND json_extract(payload,'$.kind')='instance' GROUP BY 1"""
        counts = dict(conn.execute(sql, (sid,)).fetchall())
        if (
            set(counts) - {0, 1}
            or sum(counts.values()) != values["instance_count"]
            or coverage.get("macro_classification") != "parsed"
        ):
            book.missing.append("population.macro_classification")
        values.update(
            macro_count=counts.get(1, 0), standard_cell_count=counts.get(0, 0)
        )
    refs = [
        r
        for r in target.get("source_artifacts", [])
        if r.get("category") == "raw_design_database"
    ]
    if len(refs) != 1:
        book.missing.append("population.database")
    book.cite(
        target,
        "population",
        refs,
        verified_counts=values,
        basis="declared and indexed population, native is_macro for class counts",
    )
    return values


def measure(book, main):
    terms = parse(book.query["measures"])
    fields = {key for key, _, _ in terms}
    if bool(fields & (_CHANGES | _DELTAS)) != ("to" in book.query):
        raise ValueError("specify a destination exactly when measuring changes")
    values = {}

    def read(label, snapshot, task, **options):
        child = type(book)(book.store, dict(task=task, **options))
        if task == "measure":
            response = child.ranked(snapshot, label)
            if snapshot.get("coverage", {}).get("timing") != "parsed":
                child.missing.append("timing.coverage")
            answer = response["paths"][0] if response["paths"] else {}
        else:
            answer = child.answer(task, snapshot)
        book.proof.update({label + "." + k: v for k, v in child.proof.items()})
        book.missing.extend(label + "." + k for k in child.missing)
        return answer if not child.missing else {}

    target = main
    if fields & _CHANGES:
        # turnover validates both stage IDs and the design/run/revision.
        change = read("changes", main, "turnover", to=book.query["to"])
        values.update(change)
        target = book.store.snapshot(book.query["to"])
    elif fields & _DELTAS:
        from .inspections import destination

        target = destination(book, main)

    def sample(label, snap, requested):
        sampled = {}
        if requested & _INVENTORY:
            child = type(book)(book.store, {})
            sampled.update(_inventory(child, snap, requested))
            prefix = "" if label == "target" else label + "."
            book.proof.update({prefix + k: v for k, v in child.proof.items()})
            book.missing.extend(prefix + k for k in child.missing)
        sections = {_STAGE[k] for k in requested if k in _STAGE}
        if sections:
            record = read(
                label, snap, "stage_facts", sections=",".join(sorted(sections))
            )
            if not record:
                return {}
            if "core" in sections:
                sampled["macro_area_percent"] = record["macro_area_percent"]
            for kind in sections & {"max", "min"}:
                sampled[kind + "_slack_ns"] = record[kind]["slack_ns"]
            if "clocks" in sections:
                clocks = record["clocks"]
                periods = [c["period_ns"] for c in clocks]
                n = sum(c["virtual"] for c in clocks)
                sampled.update(
                    min_period_ns=min(periods),
                    max_period_ns=max(periods),
                    virtual_clock_count=n,
                    physical_clock_count=len(clocks) - n,
                )
        return sampled

    delta = {k.removeprefix("delta_") for k in fields & _DELTAS}
    values.update(sample("target", target, fields | delta))
    operands = {}
    if delta:
        initial = sample("origin", main, delta)
        if book.missing:
            return {}
        for key in sorted(delta):
            a, b = initial[key], values[key]
            operands[key] = {"from": a, "to": b}
            values["delta_" + key] = (
                b - a
                if type(a) is type(b) is int
                else float(Decimal(str(b)) - Decimal(str(a)))
            )

    if "receiving_instance_count" in fields:
        net = read("signal", target, "fanout_review")
        if net:
            values.update(
                max_fanout=net["load_pin_count"],
                receiving_instance_count=net["receiving_instance_count"],
            )
    elif "max_fanout" in fields:
        nets = read("signal", target, "fanout", limit="1").get("nets")
        if nets:
            values["max_fanout"] = nets[0]["load_pin_count"]
    for check in ("setup", "hold"):
        if any(key.startswith(check + "_") for key in fields):
            path = read(check, target, "measure")
            values.update(
                {check + "_" + key: path[key] for key in _PATH if key in path}
            )
    selected = {}
    for key, _, _ in terms:
        value = values.get(key)
        if type(value) not in (int, float) or not math.isfinite(value):
            book.missing.append("measurement." + key)
        else:
            selected[key] = value
    if book.missing:
        return {}
    answer = dict(stage=target["stage"])
    if target is not main:
        answer["from_stage"] = main["stage"]
    if operands:
        answer["operands"] = operands
    if (fields | delta) & {"max_slack_ns", "min_slack_ns"}:
        answer["path_domain"] = "minimum stored slack across all groups per path_type"
    if fields & _TIMING:
        answer["timing_domain"] = "minimum slack in stored samples"
    if fields & _NET:
        answer["net_domain"] = "highest fanout SIGNAL net"
    if terms[0][1]:
        checks = compare(book, selected, terms)
        return dict(answer, checks=checks, all_match=all(c["matched"] for c in checks))
    return dict(answer, values=selected)
