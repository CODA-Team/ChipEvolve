"""A measurement reads only dependencies of the requested facts."""

import pytest
from tests.test_facts import ask, service  # noqa: F401
from tests.test_inspection_index import sample


def get(service, terms, **opts):
    return ask(service, "measure", "left", measures=terms, detail="full", **opts)


def test_missing_unrelated_domains_and_timing_are_independent(service):
    left = sample("left")
    left["coverage"] = {"timing": "parsed"}
    service.store.register(left)
    report = get(service, "setup_slack_ns,setup_wire_increment_ns")
    assert report["status"] == "available"
    assert report["data"]["answer"]["values"] == dict(
        setup_slack_ns=0.2, setup_wire_increment_ns=0
    )
    assert set(report["data"]["proof"]) == {"setup.setup.p"}
    assert get(service, "setup_slack_ns<0")["data"]["answer"]["all_match"] is False
    for terms in (
        "setup_slack_ns<0,hold_slack_ns<1",
        "setup_slack_ns<0,instance_count=2",
        "net_count",
    ):
        reply = get(service, terms)
        assert reply["status"] == "partial"
        assert not reply["data"]["answer"]


def test_whole_transition_updates_only_used_sources(service):
    service.store.register(sample("left"))
    right = sample("right", "finish")
    right["entities"][1]["attributes"]["master"] = "new"
    right["timing_paths"][0]["slack"] = -0.03
    service.store.register(right)
    conditions = "master_changed_count=1,setup_slack_ns>=-0.03,max_fanout=1"
    output = get(service, conditions, to="right")
    assert output["status"] == "available"
    assert output["data"]["answer"]["all_match"]
    assert [r["observed"] for r in output["data"]["answer"]["checks"]] == [1, -0.03, 1]
    assert set(output["data"]["proof"]) == {
        "changes.from",
        "changes.to",
        "setup.setup.p",
        "signal.ranking",
    }
    assert get(
        service,
        "net_count,instance_count,macro_count,standard_cell_count,max_fanout,receiving_instance_count",
    )["data"]["answer"]["values"] == dict(
        net_count=1,
        instance_count=2,
        macro_count=1,
        standard_cell_count=1,
        max_fanout=1,
        receiving_instance_count=1,
    )
    assert get(service, "added_count,removed_count,common_count", to="right")["data"][
        "answer"
    ]["values"] == dict(added_count=0, removed_count=0, common_count=2)
    assert (
        get(service, conditions.replace(">=", ">"), to="right")["data"]["answer"][
            "all_match"
        ]
        is False
    )
    with pytest.raises(ValueError):
        get(service, conditions, to="left")
    foreign = sample("other", "finish")
    foreign["snapshot"]["revision_id"] = "changed"
    service.store.register(foreign)
    with pytest.raises(ValueError):
        get(service, conditions, to="other")


def test_bad_classification_does_not_contaminate_net_counts(service):
    left = sample("left")
    del left["entities"][1]["attributes"]["is_macro"]
    left["physical_context"].pop()
    service.store.register(left)
    assert get(service, "net_count")["status"] == "available"
    assert get(service, "macro_count")["status"] == "partial"
    for expr in (
        "added_count",
        "max_fanout<1.1",
        "net_count<NaN",
        "net_count,net_count",
        "setup_slack_ns=INF",
        "hold_slack_ns,instance_count>0",
        "bad=1",
        "macro_count<1 or net_count>0",
    ):
        with pytest.raises(ValueError):
            get(service, expr)
    with pytest.raises(ValueError):
        get(service, "setup_slack_ns<0", to="other")
