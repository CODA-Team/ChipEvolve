"""A native campaign shares its deadline and records explicit model choices."""

import os
from pathlib import Path
from typing import cast

import pytest
from openroad_platform_client import KernelClient

from chip_evolve.workflow import dpl, professional
from chip_evolve.core import native_process
from chip_evolve.core.config import read, write
from chip_evolve.core.jobs import Jobs
from tests.contract_fixtures import specialist_request


def test_native_phases_share_deadline_without_starting_work_after_expiry(
    tmp_path, monkeypatch
):
    current = [1000.0]
    calls = []

    class Process:
        def wait(self, timeout):
            calls.append(timeout)
            return 0

    monkeypatch.setattr(native_process.time, "time", lambda: current[0])
    monkeypatch.setattr(native_process.subprocess, "Popen", lambda *a, **kw: Process())
    env = {**os.environ, "EDA_PLATFORM_DEADLINE_EPOCH": "1100"}
    for index, now in enumerate((1000.0, 1075.0)):
        current[0] = now
        folder = tmp_path / str(index)
        folder.mkdir()
        native_process.invoke(["native"], tmp_path, env, folder, 100)
    current[0] = 1101.0
    expired = tmp_path / "expired"
    expired.mkdir()
    with pytest.raises(professional.subprocess.TimeoutExpired):
        native_process.invoke(["native"], tmp_path, env, expired, 100)
    assert calls == [100.0, 25.0]
    assert not (expired / "controller.log").exists()


def test_explicit_dpl_models_reach_original_teacher_student_cli():
    binding = {
        "model": "base-model",
        "reasoning_effort": "high",
        "teacher_model": "teacher-model",
        "teacher_reasoning_effort": "xhigh",
        "student_model": "student-model",
        "student_reasoning_effort": "medium",
        "start_kind": "diamond",
        "max_parallel": 2,
    }
    args = specialist_request("dpl", rounds=2, candidates=3)
    command = dpl.dpl_search_command(
        {**binding, "runtime_multiplier": 2.5},
        "/client/python",
        Path("/native"),
        args,
        "case",
        "run-key",
        4,
    )
    for name, value in binding.items():
        flag = "--" + name.replace("_", "-")
        assert command[command.index(flag) + 1] == str(value)
    assert command[command.index("--children") + 1] == "3"
    assert command[command.index("--iterations") + 1] == "2"
    assert command[command.index("--threads") + 1] == "4"
    assert command[command.index("--student-runtime-multiplier") + 1] == "2.5"
    assert "--reuse-baseline-preflight" in command and "--launch" in command


@pytest.mark.parametrize("candidates,parallel", [(2, 2), (4, 4), (6, 4)])
def test_unspecified_dpl_settings_keep_native_models_and_scale_parallelism(
    candidates, parallel
):
    command = dpl.dpl_search_command(
        {},
        "/client/python",
        Path("/native"),
        specialist_request("dpl", rounds=1, candidates=candidates),
        "case",
        "run-key",
        8,
    )
    assert not any("model" in word or "reasoning" in word for word in command)
    assert command[command.index("--max-parallel") + 1] == str(parallel)
    assert (
        "--start-kind" not in command and "--student-runtime-multiplier" not in command
    )


def test_timeout_cancellation_is_scoped_and_collects_before_mutating_pages(tmp_path):
    from types import SimpleNamespace

    jobs = object.__new__(Jobs)
    jobs.design_id, jobs.campaign, jobs.experiment = "jpeg", "jpeg-owned", tmp_path
    cancelled, reads = [], []

    def runs(**filters):
        assert not cancelled, "All pages must be read before cancellation"
        reads.append(filters)
        if filters["status"] != "queued":
            return []
        if filters["offset"] == 0:
            return [
                {"run_id": "own-1", "experiment_id": "jpeg-owned"},
                {"run_id": "other", "experiment_id": "jpeg-other"},
            ]
        if filters["offset"] == 2:
            return [{"run_id": "own-2", "experiment_id": "jpeg-owned"}]
        return []

    def cancel(run_id):
        cancelled.append(run_id)
        return {"status": "cancel_requested"}

    jobs.client = cast(KernelClient, SimpleNamespace(runs=runs, cancel=cancel))
    receipt = jobs.cancel_active()
    assert cancelled == ["own-1", "own-2"]
    assert all(r["design_id"] == "jpeg" for r in reads)
    assert not any(r["status"] == "succeeded" for r in reads)
    assert read(tmp_path / "native-job-cancellation.json") == receipt


@pytest.mark.parametrize("capability", ["dpl", "goal"])
def test_dispatcher_cancels_owned_jobs_and_preserves_native_timeout(
    tmp_path, monkeypatch, capability
):
    from tests.contract_fixtures import unit_admission

    unit_admission(monkeypatch, orchestration=True)
    from dataclasses import replace

    from tests.test_professional_snapshot_binding import prepare

    deployment, args, _, _ = prepare(tmp_path, monkeypatch, capability, "db")
    args = replace(args, key="owned-timeout")
    original = professional.subprocess.TimeoutExpired("native", 60)

    def timeout(*args):
        raise original

    target = (
        "chip_evolve.workflow.dpl.run_dpl"
        if capability == "dpl"
        else "chip_evolve.workflow.goal.run_goal"
    )
    monkeypatch.setattr(target, timeout)
    cancelled = []
    monkeypatch.setattr(
        Jobs, "cancel_active", lambda self: cancelled.append(self.campaign)
    )
    experiment = deployment.experiment("gcd", "owned-timeout")
    with pytest.raises(professional.subprocess.TimeoutExpired) as caught:
        professional.execute(deployment, args, experiment)
    assert caught.value is original
    assert cancelled == ["gcd-owned-timeout"]


def test_cancellation_includes_verified_native_flow_campaign_only(tmp_path):
    from types import SimpleNamespace

    jobs = object.__new__(Jobs)
    jobs.design_id, jobs.campaign, jobs.experiment = "jpeg", "jpeg-owned", tmp_path
    jobs.deployment = cast(
        professional.Deployment,
        SimpleNamespace(design=lambda _: {"platform": "asap7", "nickname": "jpeg"}),
    )
    write(
        tmp_path / "platform-state/campaign.json",
        {"design": "jpeg", "platform": "asap7", "campaign_id": "native-owned"},
    )
    candidates = [
        {
            "run_id": "outer",
            "experiment_id": "jpeg-owned",
            "project_id": "chip-evolve-local",
        },
        {"run_id": "native", "experiment_id": "native-owned", "project_id": "a2-flow"},
        {"run_id": "other", "experiment_id": "native-other", "project_id": "a2-flow"},
        {
            "run_id": "wrong-project",
            "experiment_id": "native-owned",
            "project_id": "different",
        },
    ]
    cancelled = []
    jobs.client = cast(
        KernelClient,
        SimpleNamespace(
            runs=lambda **kw: (
                candidates if kw["status"] == "queued" and kw["offset"] == 0 else []
            ),
            cancel=lambda run_id: (
                cancelled.append(run_id) or {"status": "cancel_requested"}
            ),
        ),
    )
    jobs.cancel_active()
    assert cancelled == ["outer", "native"]


def test_wrong_design_flow_journal_cannot_expand_cancel_scope(tmp_path):
    from types import SimpleNamespace

    jobs = object.__new__(Jobs)
    jobs.design_id, jobs.campaign, jobs.experiment = "jpeg", "jpeg-owned", tmp_path
    jobs.deployment = cast(
        professional.Deployment,
        SimpleNamespace(design=lambda _: {"platform": "asap7", "nickname": "jpeg"}),
    )
    write(
        tmp_path / "platform-state/campaign.json",
        {"design": "aes", "platform": "asap7", "campaign_id": "native-aes"},
    )
    with pytest.raises(RuntimeError, match="Flow campaign"):
        jobs.cancel_active()
