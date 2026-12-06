"""DPL experiments carry deployment CPU and memory limits into native commands."""

import zipfile
from types import SimpleNamespace
from typing import cast

import pytest

from chip_evolve.core.config import Deployment, write
from chip_evolve.core.contracts import BusinessInputError
from chip_evolve.workflow import dpl as professional
from tests.contract_fixtures import specialist_request


@pytest.mark.parametrize(
    ("memory_gib", "explicit_python", "physical_cpu", "source_kind"),
    [
        (None, False, None, None),
        (8, True, 4, None),
        (8, True, 4, "result"),
        (8, True, 4, "directory"),
    ],
)
def test_dpl_reservation_reaches_frozen_profile(
    tmp_path, monkeypatch, memory_gib, explicit_python, physical_cpu, source_kind
):
    from tests.contract_fixtures import unit_native_admission

    monkeypatch.setattr(professional, "admit_native_profile", unit_native_admission)
    template = tmp_path / "template.json"
    resources = {
        "build": {"cpu_cores": 8, "memory_bytes": 64 << 30, "processes": 2048},
        "variant_build": {"cpu_cores": 8, "memory_bytes": 64 << 30, "processes": 2048},
        "physical": {"memory_bytes": 24 << 30},
    }
    if physical_cpu is not None:
        resources["physical"]["cpu_cores"] = physical_cpu
    write(
        template,
        {
            "orfs_root": str(tmp_path / "original-orfs"),
            "state_root": str(tmp_path / "original-state"),
            "core_binary": str(tmp_path / "core/openroad"),
            "core_root": str(tmp_path / "core"),
            "resources": resources,
            "container_environment": {},
        },
    )
    binding = {"source": str(tmp_path / "source"), "profile_template": str(template)}
    dpl_python = tmp_path / (
        "dpl-python" if explicit_python else "source/.venv/bin/python"
    )
    dpl_python.parent.mkdir(parents=True, exist_ok=True)
    dpl_python.touch()
    if explicit_python:
        binding["python"] = str(dpl_python)
    if memory_gib is not None:
        binding["physical_memory_gib"] = memory_gib
        binding.update(physical_timeout_seconds=4300, build_timeout_seconds=6300)
    deployment = SimpleNamespace(
        design=lambda _: {"platform": "asap7", "nickname": "gcd"},
        value={
            "professional": {"dpl": binding},
            "client_python": "/client/python",
            "kernel_url": "http://kernel",
            "data_url": "http://facts",
        },
    )
    experiment = tmp_path / "experiment"
    experiment.mkdir()
    candidate_repo = tmp_path / "promoted-source"
    candidate_repo.mkdir()
    code_source = None
    revision = None
    if source_kind == "result":
        code_source = tmp_path / "result.json"
        revision = "9" * 40
        write(
            code_source,
            {
                "native_method": {
                    "kind": "native-search",
                    "choice": {
                        "accepted": True,
                        "source_repo": candidate_repo.name,
                        "source_ref": revision,
                    },
                }
            },
        )
    elif source_kind == "directory":
        code_source = candidate_repo
    frozen = []
    monkeypatch.setattr(
        professional, "freeze", lambda *args, **kwargs: frozen.append((args, kwargs))
    )
    monkeypatch.setattr(
        "chip_evolve.facts.dpl_case.prepare_case", lambda *a: "gcd_asap7"
    )
    monkeypatch.setattr(professional.shutil, "copytree", lambda *a, **kw: None)
    monkeypatch.setattr(professional.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(professional, "inventory", lambda *a: {})

    def archive(_source, target):
        with zipfile.ZipFile(target, "w") as stream:
            stream.writestr("flow/results/3_4_place_resized.odb", b"actual-stage")

    monkeypatch.setattr(professional, "flatten_archive", archive)
    profiles = []

    class BaselineReached(Exception):
        pass

    def capture(path, value):
        assert path == experiment / "profile.json"
        profiles.append(value)

    def run_baseline(command, _source, env, _folder, _seconds):
        if _folder.name == "code-build":
            assert command[command.index("--dpl-src") + 1] == str(
                experiment / "native-state/replayed-code/dpl_evolve"
            )
            return
        assert command[1].endswith("/baseline/run_baseline.sh")
        assert command[command.index("--threads") + 1] == str(physical_cpu or 8)
        assert env["DPL_EVOLVE_PYTHON"] == str(dpl_python)
        raise BaselineReached

    monkeypatch.setattr(professional, "write", capture)
    monkeypatch.setattr(professional, "invoke", run_baseline)
    frame = {
        "flow_archive": "input.zip",
        "run_id": "parent",
        "snapshot_ids": {"opendb": "objects", "orfs": "metrics"},
    }
    with pytest.raises(BaselineReached):
        professional._run_dpl_transport(
            cast(Deployment, deployment),
            specialist_request(
                "dpl",
                design="gcd-qualified",
                seconds=600,
                operation="replay" if code_source else "evolve",
                code_source=code_source,
            ),
            experiment,
            frame,
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        )
    profile = profiles[0]
    assert profile["resources"]["physical"] == {
        "cpu_cores": physical_cpu or 8,
        "memory_bytes": (memory_gib if memory_gib is not None else 24) << 30,
        "processes": 2048,
    }
    assert profile["resources"]["build"] == resources["build"]
    assert profile["resources"]["variant_build"] == resources["variant_build"]
    assert profile["data_context"]["parent_run_id"] == "parent"
    assert profile["client_python"] == "/client/python"
    assert profile["design_id"] == "gcd-qualified"
    assert profile["design"] == "gcd"
    assert profile.get("physical_timeout_seconds") == binding.get(
        "physical_timeout_seconds"
    )
    assert profile.get("build_timeout_seconds") == binding.get("build_timeout_seconds")
    if code_source is not None:
        assert frozen[1] == (
            (candidate_repo, experiment / "native-state/replayed-code/dpl_evolve"),
            {"git_metadata": True, "git_ref": revision},
        )


def test_dpl_replay_requires_an_explicit_or_configured_candidate_source(tmp_path):
    deployment = SimpleNamespace(
        design=lambda _: {},
        value={"professional": {"dpl": {}}},
    )
    with pytest.raises(
        BusinessInputError, match="--code-source or professional.dpl.candidate_source"
    ) as error:
        professional._run_dpl_transport(
            cast(Deployment, deployment),
            specialist_request("dpl", operation="replay"),
            tmp_path / "experiment",
            {},
            tmp_path / "objective.json",
            tmp_path / "context.json",
            tmp_path / "result.json",
        )
    assert error.value.path == "$.code_source"
    assert not (tmp_path / "experiment").exists()
