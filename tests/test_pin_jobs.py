"""A stored macro shape is never substituted for a failed block position."""

import hashlib
from contextlib import nullcontext

import pytest

from openroad_app_data_foundation.envelope import envelope
from openroad_app_data_foundation.facts import parse_parameters
from openroad_app_data_foundation.pin_jobs import pin_result, submit_pin
from openroad_app_data_foundation.repository import DataStore
from openroad_app_data_foundation.server import Handler
from tests.test_eda_engineering import query_pair
from tests.test_power_jobs import Kernel


@pytest.fixture
def store(tmp_path):
    parent, _ = query_pair()
    parent["run_summary"]["timing_context"] = dict(executor="openroad")
    parent["entities"][0].update(object_id="inst:23")
    parent["entities"][0]["attributes"].update(
        native_id="23", is_macro=1, orientation="MY"
    )
    pin = next(x for x in parent["entities"] if x["object_id"] == "pin-a")
    pin.update(object_id="iterm:12", parent_id="inst:23")
    pin["attributes"]["native_id"] = "12"
    for rel in parent["relations"]:
        for key in ("subject_id", "object_id"):
            if rel[key] == "pin-a":
                rel[key] = "iterm:12"
    db = DataStore(tmp_path / "test.sqlite")
    db.register(parent)
    yield db
    db.close()


ARGS = dict(name="u/A", object_id="iterm:12", request_id="key")
PATH = "/snapshots/s/analyses/pin-engineering"


def test_recovered_coordinates(store):
    k = Kernel()
    h = Handler.__new__(Handler)
    h.store, h.execution_client = store, k
    ticket = h._execute_analysis("s", "pin-engineering", ARGS)["ticket"]
    assert submit_pin(store, k, "s", ARGS)["ticket"] == ticket
    assert len(k.jobs) == 1
    ticket.pop("snapshot_id")
    with pytest.raises(ValueError, match="canonical"):
        h._get(PATH.replace("/analyses/", "/analyses//"), ticket)
    with pytest.raises(ValueError, match="outside read batches"):
        h._get(PATH, ticket, store)
    with pytest.raises(ValueError):
        parse_parameters(PATH, "name=u&name=u")
    for state in ("running", "lost", "cancelled", "failed", "timed_out"):
        k.run_row["status"] = state
        packet = envelope(PATH, ticket, h._get(PATH, ticket))
        assert packet["status"] == "partial" and packet["missing"] == ["position_um"]
    k.run_row["status"] = "succeeded"
    for success in (0, 1):
        k.report = (
            f"EDA_PIN_POSITION {success} -20 0\nEDA_PIN_BBOX -30 -5 40 10\n".encode()
        )
        k.source.update(
            size_bytes=len(k.report), sha256=hashlib.sha256(k.report).hexdigest()
        )
        packet = envelope(PATH, ticket, h._get(PATH, ticket))
        assert packet["evidence"] == [k.source]
        assert packet["data"]["position_success"] is bool(success)
        if success:
            assert packet["status"] == "available"
            assert packet["data"]["position_um"] == [-0.01, 0]
            assert packet["data"]["pin"]["orientation"] == "MY"
        else:
            assert packet["status"] == "partial"
            assert "position_um" not in packet["data"]
    for change in (
        dict(request_sha256="0" * 64),
        dict(run_id="other"),
        dict(request_id="new"),
    ):
        with pytest.raises(ValueError):
            pin_result(nullcontext(store), k, "s", dict(ticket, **change))
    k.report *= 2
    with pytest.raises(ValueError, match="registered evidence"):
        h._get(PATH, ticket)
    k.source.update(
        size_bytes=len(k.report), sha256=hashlib.sha256(k.report).hexdigest()
    )
    with pytest.raises(ValueError, match="one native pin position"):
        h._get(PATH, ticket)


@pytest.mark.parametrize(
    "bad",
    [
        dict(script="command"),
        dict(request_id=""),
        dict(object_id="bterm:12"),
        dict(object_id="iterm:１２"),
        dict(name="u/B"),
        dict(name=123),
    ],
)
def test_reject_before_submit(store, bad):
    k = Kernel()
    with pytest.raises(ValueError):
        submit_pin(store, k, "s", dict(ARGS, **bad))
    assert not k.jobs
