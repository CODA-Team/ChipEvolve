"""Build an isolated, physical-only test DB from a trusted native inventory.

This is a test projection of archived OpenDB outputs, never a publication or
a replacement for the original snapshot. Run with the installed service wheel.
"""

import argparse
import csv
import hashlib
import io
import json
from contextlib import closing
from pathlib import Path

from openroad_app_data_foundation.repository import DataStore


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(directory, expected):
    raw = (directory / "receipt.json").read_bytes()
    if digest(raw) != expected:
        raise ValueError("unexpected inventory receipt")
    receipt = json.loads(raw)
    if receipt["passed"] is not True or receipt["execution"]["exit_code"] != 0:
        raise ValueError("failed inventory")

    def read(name):
        (entry,) = (r for r in receipt["outputs"] if r["file"] == name)
        data = (directory / name).read_bytes()
        if entry["bytes"] != len(data) or entry["sha256"] != digest(data):
            raise ValueError("changed inventory output: " + name)
        return data.decode()

    snapshot = json.loads(read("snapshot.json"))
    summary = snapshot["run_summary"]
    (odb,) = (r for r in receipt["sources"] if r["category"] == "raw_design_database")
    sources = snapshot["source_artifacts"]
    if receipt["snapshot_id"] != snapshot["snapshot_id"] or not any(
        all(item[k] == odb[k] for k in ("sha256", "artifact_id", "category", "run_id"))
        for item in sources
    ):
        raise ValueError("inventory and snapshot have different sources")
    design = read("inventory.design.tsv").strip().split("\t")
    if (
        design[0] != snapshot["design_id"]
        or int(design[1]) != summary["dbu_per_micron"]
        or int(design[2]) != summary["instance_count"]
    ):
        raise ValueError("design summary differs")
    entities, locations = [], []
    for row in csv.reader(
        io.StringIO(read("inventory.instances.tsv")),
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    ):
        if len(row) != 12 or row[3] not in ("0", "1"):
            raise ValueError("invalid native instance")
        key = "inst:" + str(int(row[1]))
        entities.append(
            dict(
                object_id=key,
                kind="instance",
                name=row[0],
                attributes=dict(master=row[2], is_macro=bool(int(row[3]))),
            )
        )
        locations.append(
            dict(
                object_id=key,
                bbox=dict(
                    zip(
                        ("x_min", "y_min", "x_max", "y_max"),
                        map(int, row[7:11]),
                    )
                ),
            )
        )
    if len(entities) != summary["instance_count"]:
        raise ValueError("incomplete population")
    scope = {
        k: snapshot[k]
        for k in (
            "design_id",
            "run_id",
            "revision_id",
            "stage",
            "created_at",
            "snapshot_id",
        )
    }
    scope["snapshot_id"] += "-grid-fixture"
    scope["source_artifacts"] = [
        s
        for s in sources
        if s["category"] in ("raw_design_database", "raw_flow_metadata")
    ]
    projection = {
        k: summary[k] for k in ("die_bbox", "instance_count", "dbu_per_micron")
    }
    projection.update(
        timing_context=dict(producer=summary["timing_context"]["producer"]),
        fixture_receipt=expected,
        original_snapshot_id=snapshot["snapshot_id"],
    )
    return dict(
        snapshot=scope,
        run_summary=projection,
        entities=entities,
        physical_context=locations,
        coverage=dict(
            instances="parsed", location="parsed", macro_classification="parsed"
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--receipt", required=True)
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args()
    pack = load(args.inventory, args.receipt)
    with args.db.open("xb"):
        pass
    with closing(DataStore(args.db)) as store:
        result = store.register(pack)
        print(result["snapshot"]["snapshot_id"], result["record_counts"])
