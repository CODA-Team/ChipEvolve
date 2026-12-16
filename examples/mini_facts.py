"""Generate a small synthetic, attributable metrics example in an empty directory.

Usage: python mini_facts.py <new-output-directory>
A local service can open the resulting snapshots.sqlite with --read-only.
"""

import hashlib
import json
import sys
from pathlib import Path

from openroad_app_data_foundation.envelope import envelope
from openroad_app_data_foundation.facts import facts
from openroad_app_data_foundation.repository import DataStore


def make(root):
    root.mkdir(parents=True)
    metrics = {
        "run__flow__platform__time_units": "1ns",
        "run__flow__platform__distance_units": "1um",
        "finish__timing__setup__ws": 0.042,
        "finish__timing__setup__tns": 0,
        "finish__design__instance__area": 128.5,
    }
    raw = json.dumps({"synthetic": True, "metrics": metrics}, indent=2).encode() + b"\n"
    (root / "example-metrics.json").write_bytes(raw)
    ref = {
        "artifact_id": "example-report",
        "category": "raw_flow_metadata",
        "stage": "finish",
        "logical_path": "example-metrics.json",
        "run_id": "tutorial",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw),
    }
    snapshot = {
        "snapshot_id": "tutorial-finish",
        "run_id": "tutorial",
        "design_id": "synthetic",
        "revision_id": "example",
        "stage": "finish",
        "created_at": "2026-12-16T00:00:00Z",
        "source_artifacts": [ref],
    }
    bundle = {
        "snapshot": snapshot,
        "observations": [
            {
                "kind": "metric",
                "observation_id": "metric:" + key,
                "value": value,
                "context": {
                    "authoritative_source": "synthetic tutorial",
                    "corner": "typical",
                },
                "evidence": [
                    {
                        "artifact_id": "example-report",
                        "detail": {"field": "metrics." + key},
                    }
                ],
            }
            for key, value in metrics.items()
        ],
    }
    store = DataStore(root / "snapshots.sqlite")
    try:
        store.register(bundle)
        query = {"task": "metrics", "names": "WS,WNS,TNS,AREA", "detail": "full"}
        result = envelope(
            "/snapshots/tutorial-finish/facts",
            query,
            facts(store, "tutorial-finish", query),
        )
        if result["status"] != "available":
            raise ValueError(result["missing"])
        (root / "example-proof.json").write_text(json.dumps(result, indent=2) + "\n")
        print(result["data"]["receipt"])
    finally:
        store.close()


if __name__ == "__main__":
    make(Path(sys.argv[1]))
