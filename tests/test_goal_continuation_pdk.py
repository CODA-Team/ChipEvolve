"""Goal continuation must hand its frozen technology to final qualification."""

from types import SimpleNamespace

import pytest

from chip_evolve.core.config import read, write
from chip_evolve.core.jobs import digest
from chip_evolve.core.result_io import load_physical_result
from chip_evolve.execution import delivery
from chip_evolve.workflow import continuation
from tests.test_business_contracts import context_file, result_file


@pytest.mark.parametrize("platform", ["asap7", "nangate45"])
@pytest.mark.parametrize("explicit_pdk", [False, True])
@pytest.mark.parametrize("repository_graph", [None, "on"])
def test_continuation_delivers_the_original_technology(
    tmp_path, monkeypatch, platform, explicit_pdk, repository_graph
):
    previous = tmp_path / "previous"
    original_parent = {
        "source_hash": "selected",
        "source_commit": "measured-source",
        "evaluation_mode": "power_only",
        "metrics": {"dynamic_power_pw": 5, "leakage_power_pw": 5, "tns_abs_ns": 0.4},
    }
    original_checkpoint = previous / "campaign/parents/selected/design_checkpoint.odb"
    original_checkpoint.parent.mkdir(parents=True)
    original_checkpoint.write_bytes(b"qualified source layout")
    write(previous / "campaign/parent.json", original_parent)
    result = result_file(tmp_path, "previous")
    frame = read(result)
    frame.update(
        snapshot_ids={"opendb": "snapshot-db", "orfs": "snapshot-metrics"},
        qualification={"input_odb_sha256": digest(original_checkpoint)},
    )
    write(result, frame)
    context = context_file(tmp_path, load_physical_result(result))
    pdk = previous / "inputs" / platform
    if explicit_pdk:
        pdk = previous / "inputs/frozen-technology"
    pdk.mkdir(parents=True)
    (pdk / "setRC.tcl").write_text("frozen " + platform + " RC\n")
    write(
        previous / "profile.json",
        {
            "source_seed": str(tmp_path / "seed"),
            "data_context": {
                "data_url": "http://stale",
                "snapshot_id": "stale-db",
                "metrics_snapshot_id": "stale-metrics",
                "parent_run_id": "stale-run",
            },
            **({"pdk_root": str(pdk)} if explicit_pdk else {}),
        },
    )
    write(previous / "campaign/plugins.json", {"repository_graph_enabled": False})
    write(
        previous / "evolve-config.json",
        {
            "target_metrics": {
                "dynamic_power_pw": 10,
                "leakage_power_pw": 10,
                "tns_abs_ns": 0,
            },
            "students": ["original-student"],
        },
    )
    (previous / "controller/third_party/official_checker").mkdir(parents=True)
    experiment = tmp_path / "continued"
    experiment.mkdir()
    deployment = SimpleNamespace(
        experiment=lambda *_args: experiment,
        design=lambda _design: {"platform": platform},
        value={
            "professional": {
                "goal": {"source": str(tmp_path / "module"), "repository_graph": "on"}
            },
            "data_url": "http://facts",
            "kernel_url": "http://localhost:1",
            "client_python": "/client/python",
            "goal_python": "/goal/python",
        },
    )
    monkeypatch.setattr(
        continuation, "freeze", lambda _source, target, **_kwargs: target.mkdir()
    )
    monkeypatch.setattr(continuation, "inventory", lambda _path: {})
    monkeypatch.setattr(continuation, "environment", lambda *_args: {})

    def native_round(command, *_args):
        assert command[command.index("--repository-graph") + 1] == (
            repository_graph or "off"
        )
        assert read(experiment / "profile.json")["data_context"] == {
            "data_url": "http://facts",
            "snapshot_id": "snapshot-db",
            "metrics_snapshot_id": "snapshot-metrics",
            "parent_run_id": frame["run_id"],
        }
        assert read(experiment / "evolve-config.json")["target_metrics"] == {
            "dynamic_power_pw": 10,
            "leakage_power_pw": 10,
            "tns_abs_ns": 0,
        }
        write(experiment / "campaign/parent.json", original_parent)
        selected = experiment / "campaign/parents/selected/design_checkpoint.odb"
        selected.parent.mkdir(parents=True)
        selected.write_bytes(original_checkpoint.read_bytes())

    monkeypatch.setattr(continuation, "invoke", native_round)
    monkeypatch.setattr(continuation, "checkpoint_producer", lambda *_args: "producer")
    monkeypatch.setattr(continuation, "checkpoint_method", lambda *_args: {})
    captured = {}
    monkeypatch.setattr(
        delivery, "checkpoint", lambda _experiment, **fields: captured.update(fields)
    )
    monkeypatch.setattr(delivery, "finish", lambda *_args: {"run_id": "delivered"})
    result = continuation.run(
        deployment,
        previous,
        context,
        "continued",
        60,
        repository_graph=repository_graph,
    )
    assert result == {"run_id": "delivered"}
    assert captured["pdk"] == pdk
    assert (captured["pdk"] / "setRC.tcl").read_text() == "frozen " + platform + " RC\n"
    assert captured["producer"] == "producer"
    assert read(experiment / "request.json")["repository_graph"] == (
        repository_graph or "off"
    )


def test_continuation_rejects_context_from_another_snapshot_of_the_same_run(tmp_path):
    from chip_evolve.core.contracts import BusinessInputError
    from tests.test_local_business import deployment

    result = result_file(tmp_path, "previous")
    frame = read(result)
    frame["snapshot_ids"] = {"opendb": "post-timing"}
    write(result, frame)
    context = context_file(tmp_path, load_physical_result(result))
    with pytest.raises(BusinessInputError, match="snapshot is not a source fact view"):
        continuation.run(deployment(tmp_path), result.parent, context, "next", 60)
    assert not (tmp_path / "experiments").exists()
