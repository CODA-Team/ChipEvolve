"""Local business boundaries: producer identity, inputs and retained incumbent."""

import json
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from chip_evolve.core.artifact_inputs import flatten_archive
from chip_evolve.core.clock import flow_sdc
from chip_evolve.core.config import Deployment, read, write
from chip_evolve.core.jobs import Jobs, digest
from chip_evolve.core.selection import select
from chip_evolve.workflow.flow_delivery import recover_config
from chip_evolve.workflow.goal import latest_producer


@pytest.mark.parametrize("joined", [False, True])
def test_business_cli_uses_isolated_deployment_python(tmp_path, monkeypatch, joined):
    config = tmp_path / "local.json"
    write(
        config,
        {
            "schema_version": "chip-evolve.local.v1",
            "state_root": str(tmp_path),
            "client_python": sys.executable,
        },
    )
    result = tmp_path / "result.json"
    from tests.test_business_contracts import result_file

    measured = read(result_file(tmp_path / "valid-result"))
    measured["run_id"] = "run-example"
    write(result, measured)
    (tmp_path / "sitecustomize.py").write_text(
        "import sys\nsys.modules['chip_evolve'] = None\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    script = Path(__file__).resolve().parents[1] / "chip-evolve.py"
    config_args = [f"--config={config}"] if joined else ["--config", str(config)]
    shown = subprocess.check_output(
        [sys.executable, str(script), *config_args, "show", "--result", str(result)],
        text=True,
    )
    assert json.loads(shown)["run_id"] == "run-example"


def deployment(root):
    path = root / "local.json"
    write(
        path,
        {
            "schema_version": "chip-evolve.local.v1",
            "state_root": str(root),
            "kernel_url": "http://localhost:1",
            "designs": {"gcd": {}, "aes": {}},
        },
    )
    return Deployment(path)


def test_flow_clock_binding_preserves_delays_and_matching_virtual_clocks():
    sdc = (
        "set_cmd_units -time ps\n"
        "create_clock -name core -period 310 [get_ports clk]\n"
        "create_clock -name virtual -period 310\n"
        "set_input_delay 62 -clock virtual [get_ports d]\n"
    )
    actual = flow_sdc(sdc, 0.31)
    assert actual.count("-period $clk_period") == 2
    assert "set_input_delay 62 -clock virtual [get_ports d]" in actual
    assert actual.startswith(
        "set clk_period 310.0\nset clk_port_name clk\nset_cmd_units -time ps"
    )
    with pytest.raises(ValueError, match="one declared period"):
        flow_sdc(sdc.replace("virtual -period 310", "virtual -period 400"), 0.31)


def test_nangate_flow_clock_and_io_remain_in_native_ns():
    sdc = (
        "set_cmd_units -time ns\n"
        "create_clock -name core -period 0.25 [get_ports clk]\n"
        "create_clock -name virtual -period 0.25\n"
        "set_clock_latency 0.07 [get_clocks virtual]\n"
        "set_input_delay 0.05 -clock virtual [get_ports d]\n"
    )
    actual = flow_sdc(sdc, 0.25, time_unit="ns")
    assert actual.startswith("set clk_period 0.25\nset clk_port_name clk\n")
    assert actual.count("-period $clk_period") == 2
    assert "set_input_delay 0.05" in actual
    assert "set_clock_latency 0.07" in actual
    with pytest.raises(ValueError, match="native ns serialization"):
        flow_sdc(sdc.replace("-time ns", "-time ps"), 0.25, time_unit="ns")


def test_business_help_needs_no_tool_environment():
    process = subprocess.run(
        [sys.executable, "chip-evolve.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert process.returncode == 0
    assert "diagnose" in process.stdout


@pytest.mark.parametrize(
    "arguments",
    [
        ["--capability", "goal", "--operation", "framework"],
        ["--capability", "flow", "--operation", "framework"],
        ["--capability", "goal", "--candidates", "1"],
        ["--capability", "dpl", "--code-source", "/saved/source"],
        ["--capability", "dpl", "--flow-recipe", "source"],
        [
            "--capability",
            "eco",
            "--operation",
            "replay",
            "--code-source",
            "/saved/source",
        ],
    ],
)
def test_invalid_professional_mode_fails_before_starting_an_experiment(
    tmp_path, arguments
):
    from chip_evolve.workflow.cli import main

    d = deployment(tmp_path)
    with (
        patch(
            "sys.argv",
            [
                "chip-evolve",
                "--config",
                str(d.path),
                "run",
                "--design",
                "gcd",
                "--key",
                "unused",
                *arguments,
            ],
        ),
        pytest.raises(SystemExit) as stopped,
    ):
        main()
    assert stopped.value.code == 2
    assert not (tmp_path / "experiments").exists()


def test_export_declares_actual_analysis_parent_and_design_identity(tmp_path):
    class Client:
        def submit(self, task, **kwargs):
            self.task = task
            return {"run": {"run_id": "export-producer"}}

        def run(self, run_id):
            return {"run_id": run_id, "status": "succeeded"}

        def artifacts(self, run_id):
            return []

        def resources(self, run_id):
            return {}

    client = Client()
    with (
        patch("chip_evolve.core.jobs.KernelClient", return_value=client),
        patch("chip_evolve.core.jobs.admit_task"),
    ):
        d = deployment(tmp_path)
        for design in ("gcd", "aes"):
            jobs = Jobs(d, design, tmp_path / design / "same-key")
            jobs.submit(
                "publish",
                {"adapter": "orfs"},
                [],
                parent="physical-source",
                analysis_parent="physical-source",
            )
            assert client.task["design_id"] == design
            assert client.task["labels"]["run_type"] == "analysis"
            assert client.task["labels"]["analysis_of_run_id"] == "physical-source"
            assert client.task["experiment_id"] == design + "-same-key"


def test_archive_supports_stock_and_resumed_designs_but_rejects_mixed_design(tmp_path):
    for label, names in [
        ("stock", ["flow/results/asap7/aes/base/3_4_place_resized.odb"]),
        ("resume", ["flow/results/3_4_place_resized.odb"]),
    ]:
        original = tmp_path / (label + ".zip")
        with zipfile.ZipFile(original, "w") as z:
            z.writestr(names[0], b"actual checkpoint")
        flat = tmp_path / (label + "-flat.zip")
        flatten_archive(original, flat)
        with zipfile.ZipFile(flat) as z:
            assert z.read("flow/results/3_4_place_resized.odb") == b"actual checkpoint"
    mixed = tmp_path / "mixed.zip"
    with zipfile.ZipFile(mixed, "w") as z:
        for design in ("gcd", "aes"):
            z.writestr(
                f"flow/results/asap7/{design}/base/3_4_place_resized.odb", design
            )
    with pytest.raises(ValueError, match="mixed archive"):
        flatten_archive(mixed, tmp_path / "invalid.zip")


def test_checkpoint_producer_uses_content_not_filename(tmp_path):
    checkpoint = tmp_path / "design_checkpoint.odb"
    checkpoint.write_bytes(b"selected physical state")
    operations = tmp_path / "operations"
    for key, sha in [("old", "wrong"), ("actual", digest(checkpoint))]:
        folder = operations / key
        write(
            folder / "leaf.json",
            {
                "request": {"operation": "physical"},
                "output_files": {"/original/post_route.odb": sha},
            },
        )
        write(folder / "execution.json", {"run": {"run_id": key}})
    assert latest_producer(operations, checkpoint) == "actual"
    checkpoint.write_bytes(b"unmanaged state")
    with pytest.raises(ValueError, match="no EF producer"):
        latest_producer(operations, checkpoint)


def test_checkpoint_producer_prefers_the_registered_file_with_duplicate_bytes(tmp_path):
    checkpoint = tmp_path / "baseline/post_route.odb"
    checkpoint.parent.mkdir()
    checkpoint.write_bytes(b"same physical state")
    operations = tmp_path / "operations"
    for run_id, registered in (
        ("baseline", checkpoint),
        ("student", tmp_path / "student/post_route.odb"),
    ):
        receipt = operations / run_id
        write(
            receipt / "leaf.json",
            {
                "request": {"operation": "physical"},
                "output_files": {str(registered): digest(checkpoint)},
            },
        )
        write(receipt / "execution.json", {"run": {"run_id": run_id}})
    assert latest_producer(operations, checkpoint) == "baseline"
    copied = tmp_path / "parent.odb"
    copied.write_bytes(checkpoint.read_bytes())
    with pytest.raises(ValueError, match="ambiguous EF producers"):
        latest_producer(operations, copied)
    assert latest_producer(operations, copied, origin=checkpoint) == "baseline"


def test_flow_configuration_is_recovered_after_the_next_round_replaces_it(tmp_path):
    flow = tmp_path / "flow"
    flow.mkdir()
    (flow / "config_2.mk").write_text("new round configuration")
    checkpoint = tmp_path / "state/checkpoints/iteration-1-phase-0/native-state.zip"
    checkpoint.parent.mkdir(parents=True)
    actual = b"original evaluated configuration"
    with zipfile.ZipFile(checkpoint, "w") as bundle:
        bundle.writestr("designs/asap7/gcd/config_2.mk", actual)
    import hashlib

    row = {
        "candidate_slot": 2,
        "input_hashes": {"config": hashlib.sha256(actual).hexdigest()},
    }
    target = tmp_path / "recovered.mk"
    recover_config(flow, tmp_path / "state", row, target)
    assert target.read_bytes() == actual
    row["input_hashes"]["config"] = "unrecorded"
    with pytest.raises(ValueError, match="actual native candidate"):
        recover_config(flow, tmp_path / "state", row, target)


def test_selection_retains_feasible_incumbent_and_rejects_mismatched_conditions(
    tmp_path,
):
    from tests.test_adoption_consistency import frame_at, validation_for

    d = deployment(tmp_path)
    baseline = frame_at(tmp_path, "reference")
    assert select(
        d,
        baseline,
        "Codex accepts legal reference",
        validation=validation_for(baseline, baseline),
    )["adopted"]
    candidate = frame_at(tmp_path, "worse", 1.1)
    assert not select(
        d,
        candidate,
        "Check dominated alternative",
        validation=validation_for(candidate, baseline),
    )["adopted"]
    frame = read(candidate)
    frame["condition_id"] = "other"
    write(candidate, frame)
    with pytest.raises(ValueError, match="different shared conditions"):
        select(
            d,
            candidate,
            "Different clock cannot establish a gain",
            validation=validation_for(candidate, baseline),
        )
