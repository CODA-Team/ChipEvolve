"""Read-only, bounded engineering questions over explicitly named snapshots.

The compact answer and the replayable proof have the same content address.
No path resolution, auto-import, implicit sibling selection or execution here.
"""

from __future__ import annotations

import hashlib
import json
import math
import re

from . import inspection_index, inspections
from .engineering import (
    instance_engineering,
    net_engineering,
    object_statistics,
    point_extrema,
)
from .identity import snapshot_identity
from .instance_changes import instance_changes
from .instance_pair import instance_pair
from .metadata import TIME_TO_NS, point_si
from .metrics import CANONICAL_METRICS, project_run
from .path_increments import data_path_increments
from .queries import list_timing_paths

_METRICS = {"names", "corner", "scene"}
_TIMING = {"corner", "check", "startpoint", "endpoint", "group", "limit"}
_TASKS = {
    **inspections.TASKS,
    "grid_rank": ({"layers", "limit"}, {"layers"}),
    "hotspots": ({"layers", "limit"}, {"layers"}),
    "metrics": (_METRICS, {"names"}),
    "critical": (_TIMING, set()),
    "profile": (_TIMING, set()),
    "review": (
        {"to", "timing", "physical", "to_timing", "to_physical", "names", "check"},
        {"to", "timing", "physical", "to_timing", "to_physical"},
    ),
    "instance": ({"name"}, {"name"}),
    "net": ({"name", "limit"}, {"name"}),
    "inventory": (set(), set()),
    "pair": ({"name", "with_instance", "limit"}, {"name", "with_instance"}),
    "changes": ({"to", "limit"}, {"to"}),
    "compare": (_METRICS | {"to"}, {"names", "to"}),
    "summary": (
        {"names", "timing", "physical", "corner", "check"},
        {"timing", "physical"},
    ),
}
_DEFAULT_NAMES = "WS,WNS,TNS,HOLD_WS,AREA,POWER_TOTAL"


def parse_parameters(path, raw):
    from urllib.parse import parse_qs, unquote

    strict = unquote(path.rstrip("/").rsplit("/", 1)[-1]) == "facts"
    parts = [unquote(part) for part in path.split("/") if part]
    power = parts[2:] == ["analyses", "instance-power"]
    strict = strict or power or parts[2:] in (["analyses", "timing-gaps"], ["analyses", "pin-engineering"])
    query = parse_qs(raw, keep_blank_values=strict, strict_parsing=strict)
    if strict and any(len(values) != 1 for values in query.values()):
        raise ValueError("duplicate power selector" if power else "duplicate fact selector")
    return {key: values[0] for key, values in query.items()}


def _validate(query):
    task = query.get("task")
    if task not in _TASKS:
        raise ValueError("task must be one of " + ",".join(_TASKS))
    allowed, required = _TASKS[task]
    unknown = set(query) - allowed - {"task", "detail"}
    if unknown or required - query.keys():
        raise ValueError(
            f"{task}: unknown {sorted(unknown)}, missing {sorted(required - query.keys())}"
        )
    if any(not isinstance(v, str) or not v.strip() for v in query.values()):
        raise ValueError("empty fact selector")
    if query.get("detail", "compact") not in ("compact", "full"):
        raise ValueError("detail must be compact or full")
    if query.get("check", "setup") not in ("setup", "hold", "both"):
        raise ValueError("check must be setup, hold or both")
    if not re.fullmatch("[1-9]|10", query.get("limit", "1")):
        raise ValueError("limit must be 1 through 10")
    names = query.get("names", _DEFAULT_NAMES).split(",")
    if len(names) != len(set(names)) or set(names) - CANONICAL_METRICS.keys():
        raise ValueError("use unique canonical names: " + ",".join(CANONICAL_METRICS))
    return task


def _pick(row, keys):
    return {key: row[key] for key in keys.split() if row.get(key) is not None}


def _digest(value):
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _database(snapshot):
    return [
        ref
        for ref in snapshot.get("source_artifacts", [])
        if ref.get("category") == "raw_design_database"
    ]


class _Book:
    def __init__(self, store, query):
        self.store = store
        self.query = query
        self.missing = []
        self.proof = {}
        self.selected_points = {}

    def cite(self, snapshot, label, refs, **basis):
        declared = {
            (a.get("artifact_id"), a.get("sha256"))
            for a in snapshot.get("source_artifacts", [])
        }
        if not refs or any(
            not ref.get("artifact_id")
            or not re.fullmatch("[0-9a-f]{64}", ref.get("sha256") or "")
            or (ref.get("artifact_id"), ref.get("sha256")) not in declared
            for ref in refs
        ):
            self.missing.append(label + ".verified_source")
        self.proof[label] = {
            "snapshot": snapshot_identity(snapshot),
            "sources": [
                _pick(
                    ref,
                    "artifact_id sha256 logical_path category detail locator source_ref run_id",
                )
                for ref in refs
            ],
            **basis,
        }

    def metrics(self, snapshot, prefix=""):
        # Keep unit declarations inside the authorized snapshot.
        rows = project_run(self.store, [snapshot])["metrics"]
        result = {}
        for name in self.query.get("names", _DEFAULT_NAMES).split(","):
            label = prefix + name
            matches = [
                r
                for r in rows
                if r["name"] == name
                and all(
                    r.get(k) == self.query[k]
                    for k in ("corner", "scene")
                    if k in self.query
                )
            ]
            if len(matches) != 1:
                self.missing.append(label + (".ambiguous" if matches else ".absent"))
                continue
            row = matches[0]
            value = row["value"]
            raw = row["raw_value"]
            unit_ok = (
                row["unit"]
                in {
                    "time": TIME_TO_NS,
                    "area": {"nm^2", "um^2", "mm^2", "m^2"},
                    "count": {"count"},
                    "power": {"W"},
                }[CANONICAL_METRICS[name]["unit_family"]]
            )
            if (
                row["status"] != "available"
                or not unit_ok
                or type(raw) not in (int, float)
                or not math.isfinite(raw)
                or type(value) not in (int, float)
                or not math.isfinite(value)
                or row["context_corner"] not in (None, row["corner"])
            ):
                self.missing.append(label + ".invalid_value_or_context")
                continue
            result[name] = _pick(row, "value unit corner scene")
            self.cite(
                snapshot,
                label,
                row["evidence"],
                **_pick(
                    row,
                    "raw_key raw_value value_basis quantity_scope unit_declared corner_status evaluation_conditions authoritative_source",
                ),
            )
        return result

    def compare(self, left, right):
        a, b = self.metrics(left, "baseline."), self.metrics(right, "candidate.")
        deltas = {}
        for name in a:
            if name not in b:
                continue
            before, after = a[name], b[name]
            conditions = [
                self.proof[side + "." + name].get("evaluation_conditions")
                for side in ("baseline", "candidate")
            ]
            if (
                not isinstance(conditions[0], dict)
                or not conditions[0]
                or any(
                    side + "." + name + ".verified_source" in self.missing
                    for side in ("baseline", "candidate")
                )
                or self.proof["baseline." + name].get("authoritative_source")
                != self.proof["candidate." + name].get("authoritative_source")
                or conditions[0] != conditions[1]
                or left["stage"] != right["stage"]
                or any(
                    before.get(k) != after.get(k) for k in ("unit", "corner", "scene")
                )
            ):
                self.missing.append(name + ".comparable_conditions")
                continue
            deltas[name] = after["value"] - before["value"]
        return {
            "baseline": a,
            "candidate": b,
            "candidate_minus_baseline": deltas,
            "interpretation": "observed, no causal attribution",
        }

    def critical(self, snapshot):
        check = self.query.get("check", "setup")
        checks = ("setup", "hold") if check == "both" else (check,)
        return {kind: self.ranked(snapshot, kind) for kind in checks}

    def ranked(self, snapshot, check):
        sid = snapshot["snapshot_id"]
        filters = dict(
            _pick(self.query, "corner startpoint endpoint group"), check=check
        )
        limit = self.query.get("limit", "1")
        native = self.query["task"] in inspections.TASKS
        rows = list_timing_paths(
            self.store,
            sid,
            dict(
                filters,
                sort="slack",
                limit=limit,
                detail="full",
                tie_break="native_names" if native else "report_order",
            ),
        )
        result = {
            "domain": "stored sample only",
            "matching": rows["count"],
            "paths": [],
        }
        if not rows["count"]:
            self.missing.append(check + ".no_stored_match")
            return result
        # Even an unrankable row outside the selected page can change the winner.
        where = " AND ".join(f"json_extract(payload,'$.{k}')=?" for k in filters)
        unit = "coalesce(nullif(json_extract(payload,'$.time_unit'),''),json_extract(payload,'$.unit'),'')"
        valid = self.store.count_records(
            sid,
            "timing_paths",
            where=where
            + f" AND {unit} IN ({','.join('?' for _ in TIME_TO_NS)}) AND json_type(payload,'$.slack') IN ('real','integer')",
            params=[*filters.values(), *TIME_TO_NS],
        )
        if valid != rows["count"]:
            self.missing.append(check + ".unrankable_slack")
            return result
        paths = rows["timing_paths"]
        selected = {p["path_id"]: [] for p in paths}
        for point in self.store.filtered(
            sid,
            "timing_points",
            where="json_extract(payload,'$.path_id') IN ("
            + ",".join("?" for _ in selected)
            + ")",
            params=list(selected),
        ):
            selected[point["path_id"]].append(point)
        for path in paths:
            label = check + "." + path["path_id"]
            points = sorted(
                selected[path["path_id"]],
                key=lambda p: p["ordinal"] if type(p.get("ordinal")) is int else -1,
            )
            data = [
                point_si(p) for p in points if p.get("path_section") == "source_path"
            ]
            self.selected_points[path["path_id"]] = data
            item = _pick(
                path,
                "path_id startpoint endpoint group corner slack_ns arrival_ns required_ns",
            )
            if (
                not {"startpoint", "endpoint", "slack_ns", "arrival_ns", "required_ns"}
                <= item.keys()
            ):
                self.missing.append(label + ".path_fields")
            inc = data_path_increments(data)
            if (
                inc["status"] != "complete"
                or len(data) < 2
                or any(
                    type(p.get("ordinal")) is not int or p["ordinal"] < 0
                    for p in points
                )
                or any(not p.get("pin_name") for p in data)
                or len({p.get("ordinal") for p in points}) != len(points)
                or (
                    "point_ids" in path
                    and path["point_ids"] != [p["point_id"] for p in points]
                )
            ):
                self.missing.append(label + ".point_sequence")
            else:
                item.update(
                    _pick(inc, "point_count cell_increment_ns wire_increment_ns")
                )
                item["largest"] = _pick(
                    inc["largest_increment"],
                    "from_pin to_pin kind increment_ns tie_count",
                )
                if self.query["task"] == "profile":
                    item["reported_peaks"] = self.peaks(data, label)
            self.cite(
                snapshot,
                label,
                path.get("evidence", []),
                rank="minimum slack in ns, native startpoint then endpoint"
                if native
                else "minimum slack in ns, report order breaks ties",
                path_id=path["path_id"],
                increments=inc["classification_basis"],
                section=inc["scope"],
                sequence_sha256=_digest(
                    [
                        _pick(p, "point_id ordinal pin_name instance_name arrival")
                        for p in data
                    ]
                ),
            )
            result["paths"].append(item)
        return result

    def peaks(self, data, label):
        peaks = {}
        for field, row in point_extrema(data, "source_order").items():
            if row["status"] != "available":
                self.missing.append(label + "." + field)
                continue
            key = "max_value_ns" if field == "slew" else "max_value_ff"
            peaks[field] = {
                key: row[key],
                "pin": row["selected_point"]["pin_name"],
                "reported_points": sum(p.get(field) is not None for p in data),
                "tie_rule": "first reported source_path point",
            }
        return peaks

    def inventory(self, snapshot):
        sid, summary = snapshot["snapshot_id"], snapshot.get("run_summary", {})
        conn = self.store.connection_for(sid)
        meta = inspection_index.catalog(conn, sid)
        if meta and meta["instances"] is not None and meta["nets"] is not None:
            grouped = conn.execute(
                "SELECT is_macro,count(*) FROM main.inspection_cells_v1 WHERE snapshot_id=? GROUP BY is_macro",
                (sid,),
            )
            groups = dict(grouped.fetchall())
            counts = dict(instance_count=meta["instances"], net_count=meta["nets"])
            truncated = False
        else:
            stats = object_statistics(
                self.store,
                sid,
                {"kind": "instance", "group_by": "is_macro", "limit": "3"},
            )
            groups = {g["value"]: g["count"] for g in stats["groups"]}
            counts = {
                "instance_count": stats["object_count"],
                "net_count": self.store.count_records(
                    sid, "entities", where="json_extract(payload,'$.kind')='net'"
                ),
            }
            truncated = stats["truncated"]
        for key, val in counts.items():
            coverage = snapshot.get("coverage", {}).get(key.split("_")[0] + "s")
            if (
                type(summary.get(key)) is not int
                or summary[key] != val
                or coverage not in (None, "parsed")
            ):
                self.missing.append("inventory." + key + ".native_coverage")
        if (
            set(groups) - {0, 1}
            or truncated
            or snapshot.get("coverage", {}).get("macro_classification")
            not in (None, "parsed")
        ):
            self.missing.append("inventory.macro_classification")
        else:
            counts["macro_count"] = groups.get(1, 0)
        self.cite(
            snapshot,
            "inventory",
            _database(snapshot),
            declared=_pick(summary, "instance_count net_count"),
            basis="all stored instance and net entities, is_macro=1",
        )
        return {"indexed": counts}

    def entity(self, snapshot, task):
        name, sid = self.query["name"], snapshot["snapshot_id"]
        if task == "instance":
            if not snapshot.get("run_summary", {}).get("dbu_per_micron"):
                self.missing.append("instance.dbu_per_micron")
                return {}
            row = instance_engineering(self.store, sid, name)
            answer = _pick(
                row["instance"],
                "object_id name master bbox_um location_um orientation total_pin_count signal_pin_count distinct_connected_net_count",
            )
            if (
                "bbox_um" not in answer
                or "master" not in answer
                or None in answer["location_um"]
            ):
                self.missing.append("instance.geometry_or_master")
        else:
            row = net_engineering(
                self.store, sid, name, {"limit": self.query.get("limit", "3")}
            )
            answer = {
                **_pick(row["net"], "object_id name signal_type fanout"),
                **_pick(row, "driver_count load_count driver_pins load_pins state"),
                "examples_truncated": row["truncated"],
            }
            if row.get("availability") or "fanout" not in answer:
                self.missing.append("net.complete_connectivity")
        if (
            snapshot.get("coverage", {}).get("pins") != "parsed"
            or snapshot.get("coverage", {}).get("driver_loads") != "parsed"
        ):
            self.missing.append(task + ".pin_coverage")
        self.cite(
            snapshot,
            task,
            row.get("evidence") or _database(snapshot),
            object_id=answer["object_id"],
            basis="indexed pin relations; signal classification by connected net type",
        )
        return answer

    def pair(self, snapshot):
        if not snapshot.get("run_summary", {}).get("dbu_per_micron"):
            self.missing.append("pair.dbu_per_micron")
            return {}
        row = instance_pair(
            self.store,
            snapshot["snapshot_id"],
            self.query["name"],
            {
                "with_instance": self.query["with_instance"],
                "signal_type": "SIGNAL",
                "limit": self.query.get("limit", "3"),
            },
        )
        if row["left"]["object_id"] == row["right"]["object_id"]:
            raise ValueError("pair needs two distinct instances")
        if row["geometry"]["availability"] != "complete":
            self.missing.append("pair.bbox")
        coverage = snapshot.get("coverage", {})
        if any(
            coverage.get(k) != "parsed"
            for k in ("instances", "pins", "nets", "driver_loads")
        ):
            self.missing.append("pair.connectivity_coverage")
        shared = row["shared_nets"]
        self.cite(
            snapshot,
            "pair",
            _database(snapshot),
            basis=shared["count_basis"],
            geometry=row["geometry"]["basis"],
            coverage=coverage,
        )
        return {
            "left": row["left"],
            "right": row["right"],
            "bbox_center_manhattan_um": row["geometry"]["bbox_center_manhattan_um"],
            "indexed_shared_signal_nets": shared["count"],
            "examples": [net["native_name"] for net in shared["items"]],
            "examples_truncated": shared["truncated"],
            "limitation": row["meaning"],
        }

    def changes(self, left, right):
        rows = instance_changes(
            self.store,
            left["snapshot_id"],
            right["snapshot_id"],
            {"limit": self.query.get("limit", "3")},
        )
        for side, snap, coverage in zip(
            ("baseline", "candidate"), (left, right), rows["coverage"]
        ):
            self.cite(
                snap,
                side,
                _database(snap),
                coverage=coverage,
                basis=rows["matching_basis"],
            )
        if rows["status"] != "available" or any(
            s.get("coverage", {}).get("instances") not in (None, "parsed")
            for s in (left, right)
        ):
            self.missing.append("changes.complete_unambiguous_inventory")
        return {
            **_pick(
                rows,
                "master_changed_count added_indexed_count removed_indexed_count ambiguous_name_count missing_master_count",
            ),
            "examples": rows["changes"],
            "examples_truncated": rows["truncated"],
            "basis": "exact instance name, baseline to candidate",
        }

    def bundle(self, main, prefix):
        timing, physical = (
            self.store.snapshot(self.query[prefix + k]) for k in ("timing", "physical")
        )
        return timing, physical, self.database_identity(main, timing, physical)

    @staticmethod
    def database_identity(main, *others):
        hashes = []
        for snapshot in (main, *others):
            if any(
                not main.get(k) or main[k] != snapshot.get(k)
                for k in ("design_id", "revision_id", "run_id")
            ):
                raise ValueError("summary needs the same design, revision and run")
            refs = _database(snapshot)
            if len(refs) != 1:
                raise ValueError("summary needs one design database per snapshot")
            hashes.append(refs[0].get("sha256"))
        if len(set(hashes)) != 1 or not re.fullmatch("[0-9a-f]{64}", hashes[0] or ""):
            raise ValueError("summary needs the same design database SHA256")
        return hashes[0]

    def review(self, main):
        other = self.store.snapshot(self.query["to"])
        if main["design_id"] != other["design_id"] or main["run_id"] == other["run_id"]:
            raise ValueError("review needs two runs of the same design")
        left, physical, a = self.bundle(main, "")
        right, to_physical, b = self.bundle(other, "to_")
        metrics = self.compare(main, other)
        changes = self.changes(physical, to_physical)
        timing = {}
        for role, snapshot, digest in (("baseline", left, a), ("candidate", right, b)):
            self.proof[role]["database_sha256"] = digest
            section = _Book(self.store, self.query)
            timing[role] = section.critical(snapshot)
            self.missing.extend(role + "." + key for key in section.missing)
            for label, record in section.proof.items():
                self.proof[role + "." + label] = record
        # Endpoints are identifiers within a run. Only describe text changes
        # across independent minima, even when the two path IDs happen to match.
        switches = {}
        for kind, rows in timing["baseline"].items():
            candidates = timing["candidate"][kind]["paths"]
            if rows["paths"] and candidates:
                before, after = rows["paths"][0], candidates[0]
                switches[kind] = {
                    key + "_name_changed": before[key] != after[key]
                    for key in ("startpoint", "endpoint")
                    if key in before and key in after
                }
        return {
            "metrics": metrics,
            "changes": changes,
            "timing": timing,
            "sampled_minima": switches,
            "limitation": "independent stored minima, not matched paths or causal evidence",
        }

    def answer(self, task, main):
        if task in inspections.TASKS:
            return inspections.inspect(self, main, task)
        if task in ("compare", "changes"):
            other = self.store.snapshot(self.query["to"])
            if (
                main["design_id"] != other["design_id"]
                or main["snapshot_id"] == other["snapshot_id"]
            ):
                raise ValueError(
                    "comparison needs distinct snapshots of the same design"
                )
            return (
                self.compare(main, other)
                if task == "compare"
                else self.changes(main, other)
            )
        if task == "review":
            return self.review(main)
        if task == "summary":
            timing, physical, digest = self.bundle(main, "")
            self.proof["database_sha256"] = digest
            return {
                "metrics": self.metrics(main),
                "timing": self.critical(timing),
                "inventory": self.inventory(physical),
            }
        if task in ("instance", "net"):
            return self.entity(main, task)
        return {
            "metrics": self.metrics,
            "critical": self.critical,
            "profile": self.critical,
            "inventory": self.inventory,
            "pair": self.pair,
        }[task](main)


def facts(store, snapshot_id, query, *, native_root=None):
    task = _validate(query)
    snapshot = store.snapshot(snapshot_id)
    book = _Book(store, query)
    if task in ("grid_rank", "hotspots"):
        from .grid_facts import read

        answer = read(book, snapshot, native_root)
    else:
        answer = book.answer(task, snapshot)
    # Compare before interning. A reference is always to a full record in
    # this packet, never to a different request or a mutable global cache.
    conditions = {}
    for label, record in book.proof.items():
        if isinstance(record, dict) and "evaluation_conditions" in record:
            value = record["evaluation_conditions"]
            key = _digest(value)
            if key in conditions:
                record["same_conditions_as"] = conditions[key]
                del record["evaluation_conditions"]
            else:
                conditions[key] = label
    packet = {
        "version": 1,
        "scope": snapshot_identity(snapshot),
        "snapshot_id": snapshot_id,
        "selectors": {k: v for k, v in query.items() if k != "detail"},
        "answer": answer,
        "missing_fields": book.missing,
        "proof": book.proof,
    }
    receipt = _digest(packet)
    if query.get("detail") != "full":
        del packet["proof"]
    if book.missing:
        packet["resolution_status"] = "partial"
    return dict(
        packet,
        receipt=receipt,
        evidence=[
            {
                "sha256": receipt,
                "kind": "facts_v1",
                "replay": "same selectors with detail=full",
            }
        ],
    )
