"""The release preparation CLIs bind the selected deployment design."""

import gzip
import sys
from pathlib import Path

import pytest

from admin.release import prepare_dpl, prepare_goal
from chip_evolve.core.config import read, write


@pytest.fixture
def stack(tmp_path, monkeypatch):
    workspace, state = tmp_path / "workspace", tmp_path / "state"
    gcd_lib, aes_lib, aes_extra = (
        tmp_path / name for name in ("gcd.lib", "aes.lib", "aes.lib.gz")
    )
    gcd_lib.write_text("  cell (GCD_BUF) {\n")
    aes_lib.write_text("  cell (AES_BUF) {\n")
    with gzip.open(aes_extra, "wt") as stream:
        stream.write("  cell (AES_INV) {\n")
    write(
        state / "local.json",
        {
            "kernel_url": "http://kernel",
            "client_python": "/client/python",
            "runtime": {"image": "orfs.sif", "executable": "apptainer"},
            "toolchain": {},
            "flow_tool_profile": "existing-flow-profile.json",
            "designs": {
                "gcd": {"platform": "nangate45", "libraries": [{"path": str(gcd_lib)}]},
                "aes": {
                    "platform": "asap7",
                    "dpl_case": "registered-asap7-template",
                    "signal_layers": "M2-M6",
                    "libraries": [{"path": str(path)} for path in (aes_lib, aes_extra)],
                },
            },
        },
    )
    for script, agent, metadata, pins in (
        (
            prepare_dpl,
            "dplevolve",
            "metadata",
            {
                "workspace_model": {
                    "orfs_base_commit": "orfs",
                    "openroad_base_commit": "openroad",
                }
            },
        ),
        (
            prepare_goal,
            "goalevolve",
            "toolchain",
            {"orfs_commit": "orfs", "openroad_commit": "openroad"},
        ),
    ):
        module = workspace / "agent" / agent
        python = module / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        write(
            module / metadata / "common_toolchain.json",
            {**pins, "opensta_commit": "opensta"},
        )
        monkeypatch.setattr(
            script,
            "configuration",
            lambda path: {"workspace": workspace, "state_root": state},
        )
        monkeypatch.setattr(script, "openroad_build_args", lambda *a, **kw: [])
    write(workspace / "agent/goalevolve/experiments/ae3_base.json", {})
    return state


@pytest.mark.parametrize("script", [prepare_dpl, prepare_goal])
@pytest.mark.parametrize("requested", [None, "gcd", "aes", "unknown"])
def test_release_preparation_selects_only_the_requested_design(
    stack, monkeypatch, capsys, script, requested
):
    argv = [script.__name__, "--config", "fixture.json"]
    if requested is not None:
        argv += ["--design", requested]
    monkeypatch.setattr(sys, "argv", argv)
    original = read(stack / "local.json")["designs"]
    if requested == "unknown":
        monkeypatch.setattr(
            script,
            "invoke",
            lambda *a, **kw: pytest.fail("Unknown design reached build setup"),
        )
        with pytest.raises(SystemExit) as error:
            script.main()
        assert error.value.code == 2
        assert "Unknown deployment design 'unknown'" in capsys.readouterr().err
        assert read(stack / "local.json")["designs"] == original
        return

    def invoke(_root, operation, **kwargs):
        return {
            "layout": {
                "python": "python",
                "yosys": "yosys",
                "platforms_root": "/flow/platforms",
            },
            "admit-build": {"memory_bytes": 8 << 30, "cpu_cores": 4},
            "preset": {"processes": 32, "cpu_cores": 4, "memory_gib": 8},
        }[operation]

    monkeypatch.setattr(script, "invoke", invoke)
    selected = requested or "gcd"
    platform = original[selected]["platform"]
    if script is prepare_dpl:
        monkeypatch.setattr(script, "get", lambda url: None)
        monkeypatch.setattr(
            script,
            "checkout",
            lambda path, *a, **kw: (path / "flow").mkdir(parents=True),
        )
        monkeypatch.setattr(script, "git_head", lambda path: path.name.lower())

        def build(command, **kwargs):
            if "--threads" in command:
                core = command[command.index("--core-root") + 1]
                write(core / "install/OpenROAD/bin/platform-build.json", {})

        monkeypatch.setattr(script.subprocess, "run", build)
        script.main()
        profile = read(stack / "dpl-preparation/profile.json")
        assert profile["design"] == selected
    else:
        monkeypatch.setattr(
            script, "prepare_source", lambda module, seed, data: seed.mkdir()
        )
        platform_root = f"/flow/platforms/{platform}"
        lefs = ("lef/library.tech.lef", "lef/library.macro.lef")

        def list_lefs(command, *, text):
            assert f"{platform_root}/lef" in command
            return "\n".join(lefs)

        copied = set()

        def copy(command, *, stdout, check):
            assert command[-2] == "cat"
            copied.add(Path(command[-1]).relative_to(platform_root).as_posix())
            stdout.write(b"pdk asset")

        monkeypatch.setattr(script.subprocess, "check_output", list_lefs)
        monkeypatch.setattr(script.subprocess, "run", copy)
        script.main()
        pdk = Path(read(stack / "local.json")["professional"]["goal"]["pdk_template"])
        assert pdk == stack / "goal-preparation" / platform
        assert {"setRC.tcl", "rcx_patterns.rules"} <= copied
        if selected == "gcd":
            assert {
                "lef/NangateOpenCellLibrary.tech.lef",
                "lef/NangateOpenCellLibrary.macro.mod.lef",
            } <= copied
            assert (pdk / "equivalent_cells.csv").read_text() == "GCD_BUF\n"
        else:
            assert set(lefs) <= copied
            assert (pdk / "equivalent_cells.csv").read_text() == "AES_BUF\nAES_INV\n"

    updated = read(stack / "local.json")["designs"]
    if selected == "gcd":
        assert updated["aes"] == original["aes"]
        assert updated["gcd"]["signal_layers"] == "metal2-metal10"
        assert updated["gcd"]["clock_layers"] == "metal4-metal10"
        if script is prepare_dpl:
            assert updated["gcd"]["dpl_case"] == "gcd_nangate45"
    else:
        assert updated == original
