"""Capacity evidence and submission/recovery are independent from EF queuing."""

from types import SimpleNamespace

import pytest

from chip_evolve.core import jobs, resources
from chip_evolve.core.config import write
from chip_evolve.core.contracts import BusinessInputError
from tests.test_runtime_profile import bound_profile


class Kernel:
    def __init__(self, *, cpu=8, memory=64 << 30, state_root="/unit/execution"):
        self.rows = []
        self.state_root = state_root
        self.capacity = {
            "budget_cpu_cores": cpu,
            "budget_memory_bytes": memory,
        }
        self.workers = []
        self.submits = 0

    def health(self):
        return {
            "service": "kernel",
            "status": "ok",
            "state_root": self.state_root,
            "workers": self.workers,
            "capacity": self.capacity,
        }

    def runs(self, **kwargs):
        return self.rows if kwargs.get("offset", 0) == 0 else []

    def submit(self, *args, **kwargs):
        self.submits += 1
        pytest.fail("This test must not submit an EF task")


@pytest.mark.parametrize("busy", [False, True])
def test_capacity_comes_from_health_for_empty_and_busy_instances(monkeypatch, busy):
    kernel = Kernel()
    if busy:
        kernel.workers = [{"worker_id": "unit", "state": "running"}]
    monkeypatch.setattr(kernel, "runs", lambda **kwargs: pytest.fail("no run scan"))
    deployment = SimpleNamespace(value={"kernel_url": "http://127.0.0.1:18700"})
    capacity = resources.read_capacity(deployment, kernel)
    resources.require_capacity(resources.resolve_budget("code-build"), capacity)
    assert capacity.source == "kernel_health"
    assert kernel.submits == 0


def test_gateway_without_capacity_requests_the_pinned_gateway():
    kernel = Kernel()
    kernel.capacity = None
    deployment = SimpleNamespace(value={"kernel_url": "http://127.0.0.1:18700"})
    with pytest.raises(BusinessInputError, match="install the pinned EF gateway"):
        resources.read_capacity(deployment, kernel)
    assert kernel.submits == 0


def job_fixture(bound_profile, monkeypatch, tmp_path):
    deployment, _, _ = bound_profile
    deployment.state = tmp_path
    deployment.value.update(kernel_url="http://unit", client_python="/unit/python")
    kernel = Kernel(cpu=4, memory=8 << 30)
    monkeypatch.setattr(jobs, "KernelClient", lambda *a, **kw: kernel)
    return jobs.Jobs(deployment, "gcd", tmp_path / "experiments/gcd/unit"), kernel


@pytest.mark.parametrize("cpu,memory", [(8, 4), (4, 16)])
def test_jobs_refuse_over_capacity_before_ef_submit(
    bound_profile, monkeypatch, tmp_path, cpu, memory
):
    owner, kernel = job_fixture(bound_profile, monkeypatch, tmp_path)
    with pytest.raises(BusinessInputError, match="capacity_exceeded"):
        owner.submit("unit", {"adapter": "command"}, [], cpu=cpu, memory_gib=memory)
    assert kernel.submits == 0
    assert not (owner.experiment / "jobs/unit/submission.json").exists()


@pytest.mark.parametrize("unknown_response", [False, True])
def test_existing_run_recovery_skips_new_admission_and_never_resubmits(
    bound_profile, monkeypatch, tmp_path, unknown_response
):
    owner, kernel = job_fixture(bound_profile, monkeypatch, tmp_path)
    with pytest.raises(BusinessInputError, match="capacity_exceeded"):
        owner.submit("unit", {"adapter": "command"}, [], cpu=8, memory_gib=24)
    folder = owner.experiment / "jobs/unit"
    row = {
        "run_id": "run-original",
        "task_id": owner.campaign + "-unit",
        "experiment_id": owner.campaign,
        "status": "succeeded",
    }
    if unknown_response:
        write(folder / "lifecycle.json", {"status": "pending"})
        kernel.rows = [row]
    else:
        write(folder / "submission.json", {"run": row})
    monkeypatch.setattr(
        jobs,
        "admit_task",
        lambda *a: pytest.fail("existing run must not be readmitted"),
    )
    expected = {"run": row, "artifacts": []}
    monkeypatch.setattr(jobs, "wait_run", lambda *a: expected)
    actual = owner.submit("unit", {"adapter": "command"}, [], cpu=8, memory_gib=24)
    assert actual == expected
    assert actual["run"]["run_id"] == "run-original"
    assert kernel.submits == 0


def test_dpl_effective_threads_are_admitted_before_frontend():
    profile = {
        "resources": {
            name: {"cpu_cores": 8, "memory_bytes": 64 << 30, "processes": 2048}
            for name in ["build", "variant_build", "physical"]
        }
    }
    budgets = resources.native_budgets("dpl", profile, 300, threads=12)
    assert all(b.limits.cpu_cores == 12 for b in budgets)
    capacity = resources.CapacitySnapshot(
        "http://unit", 8, 128 << 30, "kernel_health", "unit"
    )
    with pytest.raises(BusinessInputError, match="capacity_exceeded"):
        for budget in budgets:
            resources.require_capacity(budget, capacity)


def test_goal_explicit_variant_budget_and_flow_stage_overrides_checked(tmp_path):
    profile = {
        "resources": {
            name: {"cpu_cores": 8, "memory_bytes": 64 << 30, "processes": 2048}
            for name in ["build", "variant_build", "physical", "analysis"]
        }
    }
    profile["resources"]["variant_build"]["memory_bytes"] = 24 << 30
    goal_budgets = resources.native_budgets("goal", profile, 300)
    variant = next(b for b in goal_budgets if b.kind == "code-variant")
    assert variant.limits.memory_bytes == 24 << 30
    resources.require_capacity(
        variant,
        resources.CapacitySnapshot("http://unit", 8, 24 << 30, "kernel_health", "unit"),
    )
    with pytest.raises(BusinessInputError, match="capacity_exceeded"):
        resources.require_capacity(
            variant,
            resources.CapacitySnapshot(
                "http://unit", 8, 16 << 30, "kernel_health", "unit"
            ),
        )
    flow = {
        "threads": 4,
        "stage_timeout_seconds": 180,
        "resources": {"memory_bytes": 4 << 30, "processes": 2048},
        "stage_resources": {"route": {"memory_bytes": 16 << 30}},
    }
    budgets = resources.native_budgets("flow", flow, 300)
    assert len(budgets) == 2
    capacity = resources.CapacitySnapshot(
        "http://unit", 4, 8 << 30, "kernel_health", "unit"
    )
    resources.require_capacity(budgets[0], capacity)
    with pytest.raises(BusinessInputError, match="capacity_exceeded"):
        resources.require_capacity(budgets[1], capacity)

    from tests.contract_fixtures import specialist_request
    from tests.test_local_business import deployment

    gcd_deployment = deployment(tmp_path)
    gcd_deployment.value["designs"]["gcd"] = {
        "orfs_execution": {"cpu_cores": 4, "memory_gib": 4},
        "fact_execution": {"memory_gib": 4, "timeout_seconds": 300},
    }
    gcd_deployment.value["professional"] = {
        "flow": {"execution": {"threads": 4, "memory_gib": 4, "stage_timeout_seconds": 600}}
    }
    for budget in resources.specialist_budgets(
        gcd_deployment, specialist_request("flow")
    ):
        resources.require_capacity(budget, capacity)


@pytest.mark.parametrize(
    ("capability", "operation", "code_source", "kinds", "fits"),
    [
        ("dpl", "framework", False, ["code-physical"], True),
        ("dpl", "replay", False, ["code-physical"], True),
        ("dpl", "replay", True, ["code-physical", "code-build", "code-variant"], False),
        (
            "goal",
            "replay",
            False,
            ["code-physical", "code-analysis", "code-build", "code-variant"],
            False,
        ),
    ],
)
def test_native_operation_budget_matches_the_controller_build_path(
    capability, operation, code_source, kinds, fits
):
    profile = {
        "resources": {
            "build": {"cpu_cores": 8, "memory_bytes": 64 << 30, "processes": 2048},
            "analysis": {"cpu_cores": 1, "memory_bytes": 4 << 30, "processes": 2048},
            "physical": {"cpu_cores": 4, "memory_bytes": 8 << 30, "processes": 2048},
        }
    }
    capacity = resources.CapacitySnapshot(
        "http://unit", 4, 8 << 30, "kernel_health", "unit"
    )
    budgets = resources.native_budgets(
        capability, profile, 300, operation=operation, code_source=code_source
    )
    assert [budget.kind for budget in budgets] == kinds

    if fits:
        for budget in budgets:
            resources.require_capacity(budget, capacity)
    else:
        with pytest.raises(BusinessInputError, match="capacity_exceeded"):
            for budget in budgets:
                resources.require_capacity(budget, capacity)


def test_explicit_budget_conflict_does_not_submit(bound_profile, monkeypatch, tmp_path):
    owner, kernel = job_fixture(bound_profile, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="conflicts"):
        owner.submit(
            "unit",
            {"adapter": "command"},
            [],
            budget=resources.resolve_budget("orfs"),
            cpu=2,
        )
    assert kernel.submits == 0


@pytest.mark.parametrize("old_config", [False, True])
def test_configured_instance_uses_live_state_identity_across_worker_restart(
    tmp_path, old_config
):
    state_root = str(tmp_path / "execution")
    location = (
        {"capacity_receipt": str(tmp_path / "missing-receipt.json")}
        if old_config
        else {"kernel_state_root": state_root}
    )
    deployment = SimpleNamespace(
        state=tmp_path,
        value={"kernel_url": "http://127.0.0.1:18700", **location},
    )
    kernel = Kernel(state_root=state_root)
    before = resources.read_capacity(deployment, kernel)
    kernel.workers = [{"worker_id": "restarted", "state": "idle"}]
    assert resources.read_capacity(deployment, kernel) == before
    kernel.state_root = str(tmp_path / "other")
    with pytest.raises(BusinessInputError, match="another execution state"):
        resources.read_capacity(deployment, kernel)
    assert kernel.submits == 0
