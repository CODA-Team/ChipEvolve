"""Native grid ranking and exact integer join to the registered placement."""

import hashlib
import os

import pytest
from tests.test_facts import ask, service  # noqa: F401
from tests.test_stage_facts import bundle

PATH = "reports/tech/chip/r/global_route.congestion.tsv"
GRID = """M10\t0\t0\t0\t0\t1.5\t3.5\t2
M10\t1\t0\t10\t0\t0\t2\t2
M2\t0\t0\t0\t0\t1.5\t3.5\t2
M2\t1\t0\t10\t0\t3\t5\t2
"""


def prepare(service, tmp_path, text=GRID):
    service.native_root = tmp_path
    path = tmp_path / PATH
    path.parent.mkdir(parents=True)
    path.write_text(text)
    row = bundle(stage="global_route")
    sources = row["snapshot"]["source_artifacts"]
    sources.append(
        dict(
            sources[0],
            artifact_id="flow",
            logical_path="inputs/native_manifest.json",
            category="raw_flow_metadata",
        )
    )
    row["run_summary"].update(
        die_bbox=dict(x_min=0, y_min=0, x_max=20, y_max=21),
        timing_context=dict(
            producer=dict(
                design="chip",
                native_run_id="run",
                artifacts={
                    PATH: dict(
                        size_bytes=path.stat().st_size,
                        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    )
                },
            )
        ),
    )
    return row


def read(service, task="hotspots", layers="M10,M2", limit="4"):
    return ask(service, task, "d", detail="full", layers=layers, limit=limit)


def test_counts_order_and_geometric_overlap(service, tmp_path):
    service.store.register(prepare(service, tmp_path))
    response = read(service)
    assert response["status"] == "available", response["missing"]
    data = response["data"]
    rows = data["answer"]["cells"]
    assert [r["source_line"] for r in rows] == [3, 1, 4, 2]
    assert rows[0]["overlap"] == dict(
        macro_count=1, macro_names=["u"], standard_cell_count=1
    )
    assert rows[2]["overlap"] == dict(
        macro_count=0, macro_names=[], standard_cell_count=1
    )
    assert rows[-1]["bbox_dbu"] == [10, 0, 20, 21]
    assert rows[-1]["utilization"] == 0
    assert data["proof"]["grid"]["counts"] == {"M10": 2, "M2": 2}
    assert data["proof"]["region.2"]["declared"] == 2
    assert data["answer"]["total_overflow"] == 8
    small = read(service, "grid_rank", limit="1")["data"]["answer"]
    assert len(small["cells"]) == 1 and "overlap" not in small["cells"][0]
    assert small["cell_count"] == small["overflow_cell_count"] == 4
    assert small["total_overflow"] == 8
    assert read(service, layers="M2")["data"]["answer"]["cell_count"] == 2


def test_zero_overflow_still_ranked_by_utilization(service, tmp_path):
    text = "M5\t0\t0\t0\t0\t4\t1\t0\nM5\t1\t0\t10\t0\t2\t2\t0\n"
    service.store.register(prepare(service, tmp_path, text))
    a = read(service, layers="M5")["data"]["answer"]
    assert a["cells"][0]["x_index"] == 1
    assert a["overflow_cell_count"] == a["total_overflow"] == 0


@pytest.mark.parametrize(
    "gap",
    [
        "coverage",
        "missing_instance",
        "unknown_class",
        "odb",
        "manifest",
        "absent",
        "other_run",
        "other_variant",
        "misnamed",
        "escape",
        "ambiguous",
        "undeclared",
        "supplement",
    ],
)
def test_missing_inputs_do_not_issue_a_ranking(service, tmp_path, gap):
    row = prepare(service, tmp_path)
    context = row["run_summary"]["timing_context"]
    if gap == "coverage":
        del row["coverage"]["location"]
    if gap == "missing_instance":
        row["run_summary"]["instance_count"] = 3
    if gap == "unknown_class":
        row["entities"][1]["attributes"]["is_macro"] = None
    if gap == "odb":
        row["snapshot"]["source_artifacts"].pop(0)
    if gap == "manifest":
        row["snapshot"]["source_artifacts"].pop()
    if gap == "absent":
        (tmp_path / PATH).unlink()
    if gap == "misnamed":
        row["snapshot"]["source_artifacts"][-1]["logical_path"] = (
            "inputs/other_native_manifest.json"
        )
    if gap == "escape":
        entries = context["producer"]["artifacts"]
        entries[PATH.replace("tech", "..")] = entries.pop(PATH)
    if gap == "other_variant":
        context["producer"]["variant"] = "other"
    if gap == "other_run":
        context["producer"]["native_run_id"] = "other"
    if gap == "ambiguous":
        context["producer"]["artifacts"][PATH.replace("tech", "other")] = {}
    if gap == "undeclared":
        context["producer"]["artifacts"] = {}
    if gap == "supplement":
        context["parent_snapshot_id"] = "s"
    service.store.register(row)
    result = read(service)
    assert (
        result["status"] == "partial"
        and result["missing"]
        and not result["data"]["answer"]
    )
    if gap in {"coverage", "missing_instance", "unknown_class", "odb"}:
        assert read(service, "grid_rank")["status"] == "available"


@pytest.mark.parametrize(
    "bad",
    [
        GRID + GRID.splitlines(True)[-1],
        GRID[:-1].rsplit("\n", 1)[0] + "\n",
        GRID.replace("3.5", "NaN"),
        GRID.replace("3.5\t2", "1.50000000001\t0"),
        GRID.replace("3.5", "2.5"),
        GRID.replace("3.5", "inf"),
        GRID.replace("10\t0\t3", "12\t0\t3"),
        GRID.replace("\t1\t0\t10", "\t3\t0\t10"),
        GRID.replace("\t10\t0\t3", "\t22\t0\t3"),
        GRID + "short\n",
        "",
    ],
)
def test_bad_grid_is_rejected_before_publishing_even_a_prefix(service, tmp_path, bad):
    service.store.register(prepare(service, tmp_path, bad))
    with pytest.raises(ValueError):
        read(service, limit="1")


def test_cache_cannot_hide_a_replacement_even_at_identical_size_and_mtime(
    service, tmp_path
):
    service.store.register(prepare(service, tmp_path))
    assert read(service)["status"] == "available"
    path = tmp_path / PATH
    before = path.stat()
    other = tmp_path / "new"
    other.write_text(GRID.replace("1.5\t3.5", "2.5\t4.5"))
    os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
    other.replace(path)
    with pytest.raises(ValueError, match="digest"):
        read(service)


def test_layer_coverage_and_no_free_file_selector(service, tmp_path):
    service.store.register(prepare(service, tmp_path))
    assert read(service, layers="M2,M3")["status"] == "partial"
    for layers in ("M2,M2", "M2,", ",", "/tmp"):
        with pytest.raises(ValueError):
            read(service, layers=layers)
    with pytest.raises(ValueError):
        ask(service, "hotspots", "d", layers="M2", file=PATH)
