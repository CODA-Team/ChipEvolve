"""ECO uses the explicitly bound PDK without changing its native algorithm."""

from tests.contract_fixtures import specialist_request

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from chip_evolve.core.config import Deployment
from chip_evolve.workflow.eco import _run_eco_transport as run_eco


class CopyBoundaryReached(Exception):
    pass


def deployment_for(tmp_path, **binding):
    path = tmp_path / "deployment.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": "chip-evolve.local.v1",
                "state_root": str(tmp_path / "state"),
                "professional": {
                    "eco": {"source": str(tmp_path / "upstream"), **binding}
                },
                "designs": {"any-design": {}},
            }
        )
    )
    return Deployment(path)


def first_pdk_copy(tmp_path, **binding):
    deployment = deployment_for(tmp_path, **binding)
    with (
        patch("chip_evolve.workflow.eco.freeze"),
        patch(
            "chip_evolve.workflow.eco.shutil.copytree", side_effect=CopyBoundaryReached
        ) as copy,
        pytest.raises(CopyBoundaryReached),
    ):
        run_eco(
            deployment,
            specialist_request("eco", design="any-design"),
            tmp_path / "experiment",
            {},
            tmp_path / "objective.json",
            tmp_path / "context.json",
        )
    return copy.call_args


def test_explicit_eco_pdk_uses_common_frozen_template(tmp_path):
    pdk = tmp_path / "qualified-common-pdk"
    call = first_pdk_copy(tmp_path, pdk_template=str(pdk))
    assert call.args == (pdk, tmp_path / "experiment/source/asap7")


def test_unconfigured_eco_keeps_original_project_pdk(tmp_path):
    call = first_pdk_copy(tmp_path)
    assert call.args[0] == tmp_path / "upstream/asap7"


def test_missing_explicit_pdk_does_not_fall_back_to_upstream(tmp_path):
    upstream = tmp_path / "upstream"
    (upstream / "asap7").mkdir(parents=True)
    deployment = deployment_for(tmp_path, pdk_template=str(tmp_path / "missing-pdk"))
    with (
        patch(
            "chip_evolve.workflow.eco.freeze",
            side_effect=lambda _origin, target, **_kwargs: Path(target).mkdir(
                parents=True
            ),
        ),
        pytest.raises(FileNotFoundError, match="missing-pdk"),
    ):
        run_eco(
            deployment,
            specialist_request("eco", design="any-design"),
            tmp_path / "experiment",
            {},
            tmp_path / "objective.json",
            tmp_path / "context.json",
        )


@pytest.mark.parametrize("memory_gib", [None, 16])
@pytest.mark.parametrize("drt_every_iter", [None, False, True])
@pytest.mark.parametrize("corner", [None, "FF", "typical"])
def test_flat_common_pdk_prepares_native_layout_and_preserves_bound_rc(
    tmp_path, memory_gib, drt_every_iter, corner
):
    pdk = tmp_path / "common-pdk"
    (pdk / "lib").mkdir(parents=True)
    (pdk / "setRC.tcl").write_text("set_layer_rc -layer M2 -resistance 0.0462311\n")
    library = tmp_path / "selected-FF.lib"
    library.write_text("library (unit) {}\n")
    deployment = deployment_for(tmp_path, pdk_template=str(pdk))
    deployment.value.update(
        runtime={
            "executable": "unused-runtime",
            "image": "unused-image",
            "bind_roots": [],
        },
        tools={"openroad": "unused-openroad"},
        kernel_url="http://127.0.0.1:1",
        data_url="http://127.0.0.1:1",
        toolchain={"test_identity": "unit"},
    )
    deployment.value["professional"]["eco"]["python"] = "unused-python"
    if memory_gib is not None:
        deployment.value["professional"]["eco"]["session_memory_gib"] = memory_gib
    if drt_every_iter is not None:
        deployment.value["professional"]["eco"]["drt_every_iter"] = drt_every_iter
        deployment.value["professional"]["eco"]["path_group"] = "reg2out"
    deployment.value["designs"]["any-design"] = {
        "libraries": [{"path": str(library)}],
        "top": "unit",
    }
    if corner is not None:
        deployment.value["designs"]["any-design"]["corner"] = corner
    if memory_gib is not None:
        deployment.value["designs"]["any-design"]["orfs_execution"] = {"cpu_cores": 4}
    threads = 8 if memory_gib is None else 4
    frame = {
        "run_id": "unit-parent",
        "snapshot_ids": {"opendb": "unit-objects", "orfs": "unit-metrics"},
        "exports": {
            "opendb": {
                "execution": {
                    "artifacts": [
                        {"store_key": "unit." + ext, "artifact_id": "unit-" + ext}
                        for ext in ("odb", "sdc", "spef")
                    ]
                }
            }
        },
    }
    experiment = tmp_path / "experiment"
    jobs = MagicMock()
    jobs.command.side_effect = CopyBoundaryReached
    with (
        patch(
            "chip_evolve.workflow.eco.freeze",
            side_effect=lambda _origin, target, **_kwargs: target.mkdir(parents=True),
        ),
        patch("chip_evolve.workflow.eco.environment", return_value={}),
        patch("chip_evolve.workflow.eco.require_codex", return_value="/test/codex"),
        patch("chip_evolve.workflow.eco.Jobs", return_value=jobs),
        pytest.raises(CopyBoundaryReached),
    ):
        run_eco(
            deployment,
            specialist_request("eco", design="any-design", rounds=8, seconds=7200),
            experiment,
            frame,
            tmp_path / "objective.json",
            tmp_path / "context.json",
        )
    assert (experiment / "source/asap7/setRC.tcl").read_bytes() == (
        pdk / "setRC.tcl"
    ).read_bytes()
    assert (
        experiment / "source/asap7/lib/NLDM" / library.name
    ).read_bytes() == library.read_bytes()
    profile = json.loads((experiment / "profile.json").read_text())
    assert profile["parent_run_id"] == "unit-parent"
    assert profile["memory_gib"] == (24 if memory_gib is None else memory_gib)
    assert profile["cpu_cores"] == threads
    assert profile["environment"]["OMP_NUM_THREADS"] == str(threads)
    assert profile["environment"]["TIMINGECO_CODEX_BIN"] == "/test/codex"
    assert profile["environment"]["TIMINGECO_PATH_GROUP"] == (
        "all" if drt_every_iter is None else "reg2out"
    )
    assert profile["environment"]["DRT_EVERY_ITER"] == (
        "0" if drt_every_iter is False else "1"
    )
    assert profile["input_artifacts"]["odb"] == "unit-odb"
    assert profile["environment"]["TIMINGECO_LIB_FILES"].splitlines() == [
        str(experiment / "source/asap7/lib/NLDM" / library.name)
    ]
    reference_environment = jobs.command.call_args.kwargs["environment"]
    assert (
        reference_environment["TIMINGECO_LIB_FILES"]
        == (profile["environment"]["TIMINGECO_LIB_FILES"])
    )
    assert reference_environment["TIMINGECO_LIB_CORNER"] == (corner or "FF")
    assert profile["environment"]["TIMINGECO_LIB_CORNER"] == (corner or "FF")
    # Exercise the generated launcher: --cleanenv must not drop tool threads.
    import os
    import runpy
    import sys

    calls = []
    with (
        patch.dict(
            os.environ,
            TIMINGECO_LIB_FILES="/frozen/cells.lib\n/frozen/sram.lib",
            TMPDIR="/host/scratch",
        ),
        patch.object(sys, "argv", ["openroad", "-exit", "measure.tcl"]),
        patch.object(os, "execvp", side_effect=lambda exe, argv: calls.append(argv)),
    ):
        runpy.run_path(str(experiment / "openroad"))
    assert calls[0][-5:] == [
        "unused-openroad",
        "-threads",
        str(threads),
        "-exit",
        "measure.tcl",
    ]
    assert "TIMINGECO_LIB_FILES=/frozen/cells.lib\n/frozen/sram.lib" in calls[0]
    assert (experiment / "openroad-tmp").is_dir()
    assert f"TMPDIR={experiment / 'openroad-tmp'}" in calls[0]
    assert "TMPDIR=/host/scratch" not in calls[0]
