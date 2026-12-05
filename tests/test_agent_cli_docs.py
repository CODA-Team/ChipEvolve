"""The dispatch guide covers the public command and specialist interfaces."""

import re
import sys
from pathlib import Path

import pytest

from chip_evolve.workflow import cli


def test_dispatch_guide_covers_cli_commands_options_and_capabilities(
    monkeypatch, capsys
):
    guide = (Path(__file__).resolve().parents[1] / "agent/README.md").read_text()
    commands_section, dispatch_section = guide.split("## Specialist dispatch", 1)
    command_rows = dict(
        re.findall(r"^\| `([\w-]+)` \| ([^|]+) \|", commands_section, re.M)
    )

    def help_text(*args):
        monkeypatch.setattr(sys, "argv", ["chip-evolve", *args, "--help"])
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == 0
        return capsys.readouterr().out

    root_help = help_text()
    subcommands = re.search(r"\{([^}]+)\}", root_help)[1].split(",")
    assert set(subcommands) == command_rows.keys()
    assert "--config" in root_help and "--config CONFIG" in commands_section
    for command in subcommands:
        actual_help = help_text(command)
        flags = set(re.findall(r"--[a-z][a-z-]*", actual_help)) - {"--help"}
        assert flags == set(re.findall(r"--[a-z][a-z-]*", command_rows[command])), (
            command
        )

    cli_capabilities = set(
        re.search(r"--capability\s+\{([^}]+)\}", help_text("run"))[1].split(",")
    )
    documented_capabilities = set(
        re.findall(r"^\| `([\w-]+)` \|", dispatch_section, re.M)
    )
    assert cli_capabilities == documented_capabilities
