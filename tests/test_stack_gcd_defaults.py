"""The generated GCD deployment is validation-ready without enabling Flow."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from admin.release import gcd_flow, stack
from chip_evolve.core.toolchain import layout_paths


@pytest.mark.parametrize(
    ("cpu_cores", "workers", "expected"),
    [(4, None, 2), (8, None, 4), (4, 1, 1), (4, 3, 3)],
)
def test_stack_passes_the_configured_worker_limit_to_ef(
    tmp_path, cpu_cores, workers, expected
):
    config = {
        "workspace": str(tmp_path),
        "state_root": str(tmp_path / "var/instance"),
        "kernel_port": 29710,
        "data_port": 29934,
        "cpu_cores": cpu_cores,
        "memory_gib": 12,
    }
    if workers is not None:
        config["workers"] = workers
    command = stack.commands(config)["execution"]
    assert command[command.index("--worker-concurrency") + 1] == str(expected)


@pytest.mark.parametrize("explicit_lock", [False, True], ids=["default", "explicit"])
def test_stack_passes_activity_lock_only_when_explicit(
    tmp_path, monkeypatch, explicit_lock
):
    image = tmp_path / "toolchain.sif"
    image.touch()
    toolkit_python = tmp_path / "toolkits/.venv/bin/python"
    toolkit_python.parent.mkdir(parents=True)
    toolkit_python.touch()
    config_path = tmp_path / "stack.json"
    lock = tmp_path / "locks/../shared.lock"
    argv = [
        "stack.py",
        "init",
        "--config",
        str(config_path),
        "--workspace",
        str(tmp_path),
        "--image",
        str(image),
        "--cpu-cores",
        "4",
        "--memory-gib",
        "8",
    ]
    if explicit_lock:
        argv += ["--activity-lock", str(lock)]
    monkeypatch.setattr(sys, "argv", argv)
    stack.main()
    config = stack.configuration(config_path)
    if explicit_lock:
        assert config["activity_lock"] == str(lock.resolve())
    else:
        assert "activity_lock" not in config

    configure = Mock()
    monkeypatch.setattr(stack.subprocess, "run", configure)
    monkeypatch.setattr(stack.socket, "socket", MagicMock())
    monkeypatch.setattr(stack, "profile_api", Mock())
    monkeypatch.setattr(stack, "commands", lambda _: {})
    monkeypatch.setattr(stack, "status", lambda _: {})
    assert stack.start(config)["started"]
    configure.assert_called_once()
    command = configure.call_args.args[0]
    if explicit_lock:
        assert command[command.index("--activity-lock") + 1] == str(lock.resolve())
    else:
        assert "--activity-lock" not in command


def prepared_stack(tmp_path, monkeypatch):
    state = tmp_path / "var/instance"
    state.mkdir(parents=True)
    image = tmp_path / "toolchain.sif"
    image.write_bytes(b"pinned test image")
    (tmp_path / "SOURCE_MANIFEST.json").write_text("{}\n")
    python = tmp_path / "agent/flow-agent/.venv/bin/python"
    python.parent.mkdir(parents=True)
    python.touch()
    config = {
        "workspace": str(tmp_path),
        "state_root": str(state),
        "orfs_image": str(image),
        "kernel_port": 29710,
        "data_port": 29934,
        "cpu_cores": 4,
        "memory_gib": 12,
    }
    monkeypatch.setattr(stack.shutil, "which", lambda name: "/usr/bin/apptainer")

    def profile_api(stack_config, operation, **payload):
        if operation == "preset":
            from chip_evolve.core.resources import preset

            return preset(payload["kind"])
        if operation == "layout":
            return layout_paths()
        if operation == "bind":
            # This fixture tests recipe wiring, not the separate real-image probe.
            return {"path": str(state / "runtime-profile.json"), "sha256": "f" * 64}
        raise AssertionError(operation)

    monkeypatch.setattr(stack, "profile_api", profile_api)
    monkeypatch.setattr(
        gcd_flow,
        "invoke",
        lambda root, operation, **payload: profile_api(config, operation, **payload),
    )

    def run(command, **kwargs):
        if command[-2] == "cat":
            kwargs["stdout"].write(b"Liberty input")
        else:
            assert command[-3:] == [
                "test",
                "-x",
                "/OpenROAD-flow-scripts/tools/install/yosys/bin/yosys",
            ]
        return SimpleNamespace(returncode=0)

    def output(command, **kwargs):
        if command[0] == "git":
            return "a" * 40 + "\n"
        if "sha256sum" in command:
            return "".join("b" * 64 + "  " + p + "\n" for p in command[-2:])
        return "set clk_period 1.0\ncreate_clock -period $clk_period clk\n"

    monkeypatch.setattr(stack.subprocess, "run", run)
    monkeypatch.setattr(stack.subprocess, "check_output", output)
    return config, state


@pytest.mark.parametrize("flow", [False, True])
def test_prepare_gcd_keeps_common_recipe_and_binds_only_requested_flow(
    tmp_path, monkeypatch, flow
):
    config, state = prepared_stack(tmp_path, monkeypatch)
    if not flow:
        Path(config["workspace"], "agent/flow-agent/.venv/bin/python").unlink()
    stack.prepare_gcd(config, flow=flow)
    value = json.loads((state / "local.json").read_text())
    assert value["kernel_state_root"] == str(state / "execution")
    assert value["tools"]["yosys"].endswith("/yosys/bin/yosys")
    assert value["validation"] == {
        "equivalence_memory_gib": 8,
        "equivalence_seconds": 600,
    }
    design = value["designs"]["gcd"]
    assert design["clock_period_ns"] == 0.5
    assert "ABC_CLOCK_PERIOD_IN_PS" in design["baseline_overrides"]
    assert len(design["flow_dependencies"]) == 2
    assert all(Path(row["source"]).is_file() for row in design["flow_dependencies"])
    assert ("flow" in value.get("professional", {})) is flow
    assert ("flow_tool_profile" in value) is flow
    assert (state / "flow-tool-profile.json").exists() is flow
    assert (state / "orfs-tool-profile.json").is_file()
    assert value["orfs_tool_profile"].endswith("/orfs-tool-profile.json")


def test_stack_checks_the_serving_instance_and_its_budget(tmp_path):
    config = {"state_root": str(tmp_path), "cpu_cores": 4, "memory_gib": 8}
    health = {
        "service": "kernel",
        "status": "ok",
        "state_root": str(tmp_path / "execution"),
        "capacity": {"budget_cpu_cores": 4, "budget_memory_bytes": 8 << 30},
    }
    stack.check_execution_health(config, health)
    with pytest.raises(RuntimeError, match="install the pinned EF wheel"):
        stack.check_execution_health(config, {**health, "state_root": None})
    with pytest.raises(RuntimeError, match="different execution state"):
        stack.check_execution_health(config, {**health, "state_root": str(tmp_path)})
    health["capacity"]["budget_memory_bytes"] = 4 << 30
    with pytest.raises(RuntimeError, match="reported CPU or memory budget differs"):
        stack.check_execution_health(config, health)


def test_started_stack_rejects_a_different_data_catalogue(tmp_path, monkeypatch):
    config = {
        "workspace": str(tmp_path),
        "state_root": str(tmp_path),
        "cpu_cores": 4,
        "memory_gib": 8,
    }
    (tmp_path / "processes.json").write_text("{}")
    health = {
        "execution": {
            "owned_process_alive": True,
            "health": {
                "service": "kernel",
                "status": "ok",
                "state_root": str(tmp_path / "execution"),
                "capacity": {"budget_cpu_cores": 4, "budget_memory_bytes": 8 << 30},
            },
        },
        "data": {
            "owned_process_alive": True,
            "health": {
                "app": "data_foundation",
                "status": "ok",
                "database": {
                    "path": str(tmp_path / "data/snapshots.sqlite"),
                    "read_only": False,
                },
            },
        },
    }
    monkeypatch.setattr(stack, "status", lambda _: health)
    assert stack.start(config)["already_started"]

    health["data"]["health"]["database"]["path"] = str(tmp_path / "other.sqlite")
    with pytest.raises(RuntimeError, match="different data catalogue"):
        stack.start(config)
    health["data"]["health"]["database"].update(
        path=str(tmp_path / "data/snapshots.sqlite"), read_only=True
    )
    with pytest.raises(RuntimeError, match="read-write mode"):
        stack.start(config)


def test_stop_checks_active_tasks_at_the_registered_execution_port(
    tmp_path, monkeypatch
):
    config = {"state_root": str(tmp_path), "kernel_port": 29710}
    record = {
        "execution": {
            "pid": 123,
            "command": ["python", "-m", "openroad_platform_gateway", "--port", "29711"],
        },
    }
    (tmp_path / "processes.json").write_text(json.dumps(record))
    signals = []
    monkeypatch.setattr(stack, "identity_matches", lambda _: not signals)
    monkeypatch.setattr(stack.os, "kill", lambda *args: signals.append(args))

    def health_or_runs(url, **_):
        if "29711" in url and "status=running" in url:
            return {"runs": [{"run_id": "run-in-progress"}]}
        return {"runs": []}

    monkeypatch.setattr(stack, "get", health_or_runs)
    with pytest.raises(RuntimeError, match="run-in-progress"):
        stack.stop(config)
    assert signals == []


@pytest.mark.parametrize("cpu,memory", [(2, 12), (4, 4)])
def test_prepare_refuses_capacity_smaller_than_the_qualified_proof(
    tmp_path, monkeypatch, cpu, memory
):
    config, state = prepared_stack(tmp_path, monkeypatch)
    config.update(cpu_cores=cpu, memory_gib=memory)
    with pytest.raises(ValueError, match="four CPU cores and 8 GiB"):
        stack.prepare_gcd(config)
    assert not (state / "inputs").exists()
    assert not (state / "local.json").exists()


def test_prepare_does_not_publish_config_when_image_yosys_is_missing(
    tmp_path, monkeypatch
):
    config, state = prepared_stack(tmp_path, monkeypatch)
    original = stack.subprocess.run

    def missing(command, **kwargs):
        if "test" in command:
            raise subprocess.CalledProcessError(1, command)
        return original(command, **kwargs)

    monkeypatch.setattr(stack.subprocess, "run", missing)
    with pytest.raises(subprocess.CalledProcessError):
        stack.prepare_gcd(config)
    assert not (state / "local.json").exists()
