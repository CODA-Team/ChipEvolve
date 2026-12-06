"""A transient read after committed exports must not rerun native experiments."""

from copy import deepcopy
from http.client import RemoteDisconnected
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from chip_evolve.core.config import read, write
from chip_evolve.core.jobs import digest
from chip_evolve.core.lifecycle import WorkPending
from chip_evolve.execution import delivery, physical
from chip_evolve.facts.design_facts import publish
from tests.test_design_fact_materialization import publication


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("timed out"),
        RemoteDisconnected("closed"),
        HTTPError("http://local", 503, "unavailable", {}, None),
    ],
)
def test_committed_exports_resume_without_new_ef_tasks(tmp_path, monkeypatch, error):
    _, source, frame, jobs, kernel, imported = publication(tmp_path, monkeypatch)
    before = deepcopy(frame)
    original_result = digest(source)
    responses = iter([error, {"scope": {"design_id": "gcd"}}])

    def metrics(**_):
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(
        "chip_evolve.facts.design_facts.EdaAiClient",
        lambda **_: SimpleNamespace(get_metrics=metrics),
    )
    with pytest.raises(WorkPending) as caught:
        publish(jobs, frame, result_path=source)
    pending = caught.value.receipt
    assert pending["reason"] == "published_facts_read_unavailable"
    assert pending["experiment"] == str(jobs.experiment)
    assert pending["run_id"] == frame["run_id"]
    assert set(pending["snapshot_ids"]) == {"opendb", "orfs", "opensta"}
    assert len(imported) == len(kernel.tasks) == 3
    assert digest(source) == original_result
    assert frame == before
    tasks = deepcopy(kernel.tasks)
    result = publish(jobs, frame, result_path=source)
    assert kernel.tasks == tasks
    assert result["run_id"] == frame["run_id"]
    assert result["metrics"] == frame["metrics"]
    assert (
        read(jobs.experiment / "published-facts-lifecycle.json")["status"]
        == "completed"
    )


@pytest.mark.parametrize("code", [400, 401, 403, 404, 409])
def test_permanent_http_errors_remain_hard_failures(tmp_path, monkeypatch, code):
    _, source, frame, jobs, _, _ = publication(tmp_path, monkeypatch)
    error = HTTPError("http://local", code, "permanent", {}, None)

    def metrics(**_):
        raise error

    monkeypatch.setattr(
        "chip_evolve.facts.design_facts.EdaAiClient",
        lambda **_: SimpleNamespace(get_metrics=metrics),
    )
    with pytest.raises(HTTPError) as caught:
        publish(jobs, frame, result_path=source)
    assert caught.value is error
    assert not (jobs.experiment / "published-facts-lifecycle.json").exists()


def test_wrong_design_is_not_a_transient_read(tmp_path, monkeypatch):
    _, source, frame, jobs, _, _ = publication(tmp_path, monkeypatch)
    monkeypatch.setattr(
        "chip_evolve.facts.design_facts.EdaAiClient",
        lambda **_: SimpleNamespace(
            get_metrics=lambda **_: {"scope": {"design_id": "aes"}}
        ),
    )
    with pytest.raises(ValueError, match="another design"):
        publish(jobs, frame, result_path=source)
    assert not (jobs.experiment / "published-facts-lifecycle.json").exists()


@pytest.mark.parametrize("prior_result", [None, {"run_id": "previous-complete-result"}])
def test_specialist_result_is_published_only_after_delivery_metadata(
    tmp_path, monkeypatch, prior_result
):
    config, source, frame, jobs, _, _ = publication(tmp_path, monkeypatch)
    experiment = jobs.experiment
    destination = experiment / "result.json"
    if prior_result is not None:
        write(destination, prior_result)
    delivery.checkpoint(
        experiment,
        design_id=jobs.design_id,
        odb=Path(frame["files"]["odb"]),
        producer="native",
        objective=Path(frame["objective"]),
        source=source,
        native_method={"kind": "native-search"},
    )
    monkeypatch.setattr(
        physical, "resume_layout", lambda jobs, *a, **kw: publish(jobs, frame, **kw)
    )
    outcomes = iter([False, True])

    def evidence(_deployment, folder, result, _saved):
        assert folder == experiment
        assert read(experiment / "queried-facts.json")["scope"]["design_id"] == "gcd"
        assert (read(destination) if destination.exists() else None) == prior_result
        if not next(outcomes):
            raise WorkPending({"reason": "native evidence pending"})
        result["native_candidate_evidence"] = {"status": "completed"}

    monkeypatch.setattr(delivery, "maybe_collect", evidence)
    with pytest.raises(WorkPending, match="native evidence pending"):
        delivery.finish(config, experiment)
    assert (read(destination) if destination.exists() else None) == prior_result
    result = delivery.finish(config, experiment)
    assert read(destination) == result
    assert result["native_method"] == {"kind": "native-search"}
    assert result["native_candidate_evidence"] == {"status": "completed"}
