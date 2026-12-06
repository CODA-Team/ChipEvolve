import json
from unittest.mock import Mock

import pytest

from eda_toolkits.openroad.flow import run_flow


def test_stock_orfs_consumes_staged_config_constraints_and_actual_libraries(
    tmp_path, monkeypatch
):
    image = tmp_path / "image.sif"
    image.write_bytes(b"test")
    for name in ("design.mk", "common.sdc", "same_name_FF.lib"):
        (tmp_path / name).write_text("test input")
    admission = Mock()
    monkeypatch.setattr("eda_toolkits.openroad.flow.require_eda_memory", admission)
    monkeypatch.setattr(
        "eda_toolkits.openroad.flow.shutil.which", lambda _: "/apptainer"
    )
    captured = []

    def execute(command, workspace, *, memory_gib):
        assert memory_gib == 4
        captured.extend(command)
        (workspace / "flow/results").mkdir(parents=True)
        (workspace / "flow/results/6_final.odb").write_bytes(b"test output")
        return 0

    monkeypatch.setattr("eda_toolkits.openroad.flow.run_logged", execute)
    result = tmp_path / "result.json"
    assert (
        run_flow(
            result,
            "now",
            tmp_path,
            {
                "orfs_image": str(image),
                "design_config": "designs/asap7/second/config.mk",
                "revision_id": "experiment",
                "threads": 128,
                "memory_gib": 4,
                "config_path": "design.mk",
                "sdc_path": "common.sdc",
                "liberty_paths": ["same_name_FF.lib"],
            },
        )
        == 0
    )
    assert "DESIGN_CONFIG=/work/design.mk" in captured
    assert "SDC_FILE=/work/common.sdc" in captured
    assert "LIB_FILES=/work/same_name_FF.lib" in captured
    assert "NUM_CORES=128" in captured
    admission.assert_called_once_with(memory_gib=4)
    assert json.loads(result.read_text())["status"] == "succeeded"


def test_orfs_rejects_thread_counts_above_128(tmp_path, monkeypatch):
    image = tmp_path / 'image.sif'
    image.touch()
    monkeypatch.setattr('eda_toolkits.openroad.flow.require_eda_memory', Mock())
    monkeypatch.setattr('eda_toolkits.openroad.flow.shutil.which', lambda _: '/apptainer')
    with pytest.raises(ValueError, match='threads must be 1..128'):
        run_flow(tmp_path / 'result.json', 'now', tmp_path,
                 {'orfs_image': image, 'threads': 129})
