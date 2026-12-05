import shutil
import subprocess
from pathlib import Path

import pytest

FLOW = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("override", "constraint", "port", "period"),
    [
        ("existing", True, "override_clk", 480),
        ("missing", True, "platform_clk", 510),
        (None, True, "platform_clk", 510),
        (None, False, "clk", 680),
    ],
)
def test_jpeg_template_drives_candidate_period_and_cp0_port(
    tmp_path, monkeypatch, override, constraint, port, period
):
    for name in (
        "run_sequential.sh",
        "eval_tns.sh",
        "initial_constraints.py",
        "drp_config.json",
    ):
        shutil.copyfile(FLOW / name, tmp_path / name)
    design = tmp_path / "designs/asap7/jpeg"
    design.mkdir(parents=True)
    (design / "config.mk").touch()
    (design / "jpeg_encoder15_7nm.sdc").write_text(
        "set clk_period 680\nset clk_port_name clk\n"
    )
    if constraint:
        (design / "constraint.sdc").write_text(
            "set clk_period 510\nset clk_port_name platform_clk\n"
        )
    monkeypatch.delenv("DRP_SOURCE_PARAMETERS", raising=False)
    monkeypatch.delenv("DRP_SDC_TEMPLATE", raising=False)
    if override is not None:
        template = tmp_path / "explicit template.sdc"
        if override == "existing":
            template.write_text("set clk_period 480\nset clk_port_name override_clk\n")
        monkeypatch.setenv("DRP_SDC_TEMPLATE", str(template))

    subprocess.run(
        ["bash", tmp_path / "run_sequential.sh", "asap7", "jpeg", "1", "1"],
        check=True,
        capture_output=True,
        text=True,
    )
    candidate_sdc = (design / "jpeg_encoder15_7nm_1.sdc").read_text()
    assert candidate_sdc.splitlines() == [
        f"set clk_period {period}",
        f"set clk_port_name {port}",
    ]

    (design / "cp0.txt").write_text("450\n")
    (tmp_path / "logs").mkdir()
    checkpoint = tmp_path / "results/asap7/jpeg/run_1/3_place.odb"
    checkpoint.parent.mkdir(parents=True)
    checkpoint.touch()
    openroad = tmp_path / "openroad"
    openroad.write_text(
        '#!/bin/bash\nprintf "Found clock port %s\\ntns -1.0\\n" "$CLK_PORT"\n'
    )
    openroad.chmod(0o755)
    monkeypatch.setenv("OPENROAD_EXE", str(openroad))
    monkeypatch.setenv("DRP_EXECUTION_BACKEND", "native")
    result = subprocess.run(
        ["bash", tmp_path / "eval_tns.sh", "asap7", "jpeg", "1", "1", "place"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert f"Found clock port {port}" in result.stdout
    assert "CP_0 TNS obtained for 1/1" in result.stdout
