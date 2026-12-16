"""Read native links via the same endpoint as a client."""

import pytest

from tests.test_facts import ask, service  # noqa: F401
from tests.test_inspections import design


def chip(sid="d", stage="place"):
    bundle = design(sid, stage)
    bundle["coverage"]["macro_classification"] = "parsed"
    instance, macro, net = bundle["entities"][:3]
    instance["attributes"].update(orientation="R0")
    macro["attributes"].update(orientation="MY", is_macro=1)
    net["attributes"].update(driver_ids=["z", "pad"], driver_count=2, fanout=4)

    def edge(a, rel, b):
        bundle["relations"].append(
            dict(relation_id=rel + a + b, subject_id=a, predicate=rel, object_id=b)
        )

    for k, d, name in [
        ("pad", "INPUT", "IN"),
        ("out", "OUTPUT", "OUT"),
        ("m", "INOUT", "clock_buf/B"),
        ("j", "INPUT", "clock_buf/A"),
    ]:
        pin = dict(
            object_id=k,
            kind="pin",
            name=name,
            attributes=dict(direction=d, native_pin_signal_type="SIGNAL"),
        )
        if "/" in name:
            pin["parent_id"] = "c"
        bundle["entities"].append(pin)
        edge(k, "connected_to", "n")
        edge("n", "driven_by" if k == "pad" else "loads", k)
    for p in bundle["entities"]:
        if p.get("parent_id"):
            edge(p["object_id"], "belongs_to", p["parent_id"])
    return bundle


def test_ports_multi_driver_and_distinct_owners(service):
    service.store.register(chip())
    net = ask(service, "net_links", "d", name="signal")["data"]["answer"]
    assert net == dict(
        stage="place",
        name="signal",
        load_count=4,
        drivers=["IN", "u/Z"],
        instance_count=2,
        macro_count=1,
        standard_cell_count=1,
        first_macros=["clock_buf"],
        last_macros=["clock_buf"],
        bbox_um=[0, 0, 0.0095, 0.01],
    )
    cell = ask(service, "instance_links", "d", name="u")["data"]["answer"]
    assert cell["signal_pin_count"] == 3 and cell["distinct_signal_net_count"] == 1
    assert cell["unconnected_signal_pin_count"] == 1
    assert cell["pins"] == [dict(pin="A", net="signal"), dict(pin="B", net=None)]
    assert cell["nets"] == [dict(name="signal", load_count=4, receiving_macro_count=1)]
    pair = ask(service, "shared_links", "d", name="u", with_instance="clock_buf")[
        "data"
    ]["answer"]
    assert pair["distance_um"] == 0.0045 and pair["first_shared_nets"] == ["signal"]
    assert ask(service, "macro_links", "d", name="u")["status"] == "partial"
    assert (
        ask(service, "shared_links", "d", name="u", with_instance="u")["status"]
        == "partial"
    )


def test_joins_and_comparison_have_pinned_meanings(service):
    for sid, stage in [("f", "input"), ("d", "place"), ("g", "global_route")]:
        b = chip(sid, stage)
        if sid == "d":
            b["entities"][1]["attributes"]["orientation"] = "R0"
        service.store.register(b)
    full = ask(
        service, "macro_links", "f", via="d", to="g", name="clock_buf", detail="full"
    )["data"]
    assert full["answer"]["unchanged"] is False
    assert len(full["answer"]["compared_fields"]) == 4
    assert full["proof"]["links.place"]["object_ids"] == ["c"]
    assert ask(service, "macro_links", "f", to="g", name="clock_buf")["data"]["answer"][
        "unchanged"
    ]
    assert (
        ask(service, "net_links", "g", to="d", name="signal")["data"]["answer"][
            "load_change"
        ]
        == 0
    )
    for opts in (dict(via="g"), dict(to="d")):
        with pytest.raises(ValueError):
            ask(service, "net_links", "d", name="signal", **opts)
    other = chip("off", "cts")
    other["snapshot"]["revision_id"] = "other"
    service.store.register(other)
    with pytest.raises(ValueError):
        ask(service, "net_links", "d", name="signal", to="off")


@pytest.mark.parametrize(
    "defect",
    [
        "location",
        "direction",
        "count",
        "role",
        "owner",
        "coverage",
        "macro",
        "driver",
        "member",
    ],
)
def test_missing_evidence_even_outside_first_item(service, defect):
    b = chip()
    pins = {r["object_id"]: r for r in b["entities"]}
    if defect == "location":
        b["physical_context"][1]["bbox"]["x_min"] = 100
    if defect == "direction":
        pins["j"]["attributes"]["direction"] = "OUTPUT"
    if defect == "count":
        pins["n"]["attributes"]["fanout"] = 3
    if defect == "driver":
        pins["n"]["attributes"]["driver_ids"] = ["pad", "x"]
    if defect == "role":
        b["relations"] = [r for r in b["relations"] if r["relation_id"] != "role-z"]
    if defect == "owner":
        b["relations"] = [
            r for r in b["relations"] if r["relation_id"] != "belongs_tobi"
        ]
    if defect == "member":
        pins["b"]["parent_id"] = "c"
    if defect == "coverage":
        b["coverage"]["macro_classification"] = "unknown"
    if defect == "macro":
        pins["c"]["attributes"]["is_macro"] = 1.0
    service.store.register(b)
    result = ask(service, "instance_links", "d", name="u", limit="1")
    assert (
        result["status"] == "partial"
        and result["missing"]
        and not result["data"]["answer"]
    )


def test_zero_receivers_do_not_create_a_bounding_box(service):
    b = chip()
    b["entities"].append(
        dict(
            object_id="empty",
            kind="net",
            name="idle",
            attributes=dict(
                fanout=0, driver_count=0, driver_ids=[], signal_type="SIGNAL"
            ),
        )
    )
    b["run_summary"]["net_count"] += 1
    service.store.register(b)
    a = ask(service, "net_links", "d", name="idle")["data"]["answer"]
    assert a["instance_count"] == 0 and a["bbox_um"] is None and a["drivers"] == []
