"""Prepared and unprepared stores must produce the same answers and evidence."""

import json
import sqlite3
import sys
from contextlib import closing

import pytest
from openroad_app_data_foundation import inspection_index, prepare_inspections
from openroad_app_data_foundation.repository import DataStore
from openroad_app_data_foundation.server import Handler

from tests.test_facts import ask, service  # noqa: F401
from tests.test_inspections import design


def sample(sid="d", stage="place"):
    data = design(sid, stage)
    data["coverage"]["macro_classification"] = "parsed"
    data["entities"][1]["attributes"]["is_macro"] = 1
    return data


def test_index_matches_unprepared_store_including_ties_and_reversed_order(service):
    for sid in ("d", "e"):
        service.store.register(sample(sid, sid))
    c = service.store.connection

    def replies():
        return [
            ask(service, task, "d", detail="full", **args)
            for task, args in [
                ("fanout", {"limit": "10"}),
                ("nearest", {"name": "u"}),
                ("largest", {"limit": "1"}),
                ("turnover", {"to": "e"}),
                ("region_counts", {"bbox_um": "[0,0,1,1]"}),
                ("fanout_review", {}),
                ("inventory_history", {"to": "e"}),
            ]
        ]

    expected = replies()
    assert all(x["status"] == "available" for x in expected)
    assert expected[2]["data"]["answer"]["instances"][0]["name"] == "u"
    assert expected[5]["data"]["answer"]["name"] == "signal"
    assert expected[5]["data"]["proof"]["receivers"]["object_id"] == "n"
    assert expected[-1]["data"]["answer"]["stages"][0]["standard_cell_count"] == 1
    assert inspection_index.catalog(c, "d")["instances"] == 2
    with c:
        c.execute("UPDATE inspection_cells_v1 SET x1=5 WHERE snapshot_id='d'")
    assert not inspection_index.catalog(c, "d")
    assert inspection_index.catalog(c, "e")
    assert expected == replies()
    c.executescript("DROP TABLE inspection_catalog_v1; DROP TABLE inspection_cells_v1;")
    assert expected == replies()


def test_ambiguous_incomplete_and_stale_populations(service):
    for name in ["duplicate", "missing", "boolean", "count", "fanout"]:
        row = sample(name, name)
        if name == "duplicate":
            row["entities"][1]["name"] = "u"
        elif name == "missing":
            row["physical_context"].pop()
        elif name == "boolean":
            row["physical_context"][1]["bbox"]["y_max"] = True
        elif name == "count":
            row["run_summary"]["instance_count"] = 1
        else:
            row["entities"][2]["attributes"]["fanout"] = False
        service.store.register(row)
        m = inspection_index.catalog(service.store.connection, name)
        assert m["nets" if name == "fanout" else "instances"] is None
        task = "fanout_review" if name == "fanout" else "largest"
        if name != "duplicate":
            assert ask(service, task, name)["status"] == "partial"
    assert ask(service, "turnover", "duplicate", to="fanout")["status"] == "partial"
    with service.store.connection as c:
        c.execute(
            "DELETE FROM records WHERE snapshot_id='fanout' AND record_type='physical_context'"
        )
    assert not inspection_index.catalog(c, "fanout")
    assert ask(service, "largest", "fanout")["status"] == "partial"


def test_transaction_rolls_back_all_rows_if_preparation_fails(service, monkeypatch):
    prepare = inspection_index.prepare

    def fail(conn, snapshot):
        prepare(conn, snapshot)
        raise RuntimeError("injected after preparing")

    monkeypatch.setattr(inspection_index, "prepare", fail)
    with pytest.raises(RuntimeError):
        service.store.register(sample())
    for table in (
        "snapshots",
        "records",
        "inspection_catalog_v1",
        "inspection_cells_v1",
    ):
        assert not service.store.connection.execute(
            f"SELECT 1 FROM {table} WHERE snapshot_id='d'"
        ).fetchone()


def test_cli_checks_all_ids_and_database_before_writing(tmp_path, monkeypatch, capsys):
    db = tmp_path / "store.sqlite"

    def prepare(*ids):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "prepare",
                "--db",
                str(db),
                *(x for sid in ids for x in ("--snapshot", sid)),
            ],
        )
        prepare_inspections.main()

    with closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE unrelated (k INTEGER)")
    before = db.read_bytes()
    with pytest.raises(SystemExit):
        prepare("d")
    assert db.read_bytes() == before
    with closing(DataStore(db)) as store:
        store.register(sample())
        with store.connection as c:
            c.execute("DELETE FROM inspection_catalog_v1")
    with pytest.raises(SystemExit):
        prepare("d", "missing")
    with closing(DataStore(db, read_only=True)) as reader:
        assert not inspection_index.catalog(reader.connection, "d")
    for existing in (False, True):
        prepare("d", "d")
        row = json.loads(capsys.readouterr().out)
        assert row["existing"] is existing
        assert row["indexed"]["instances"] == 2


def test_join_across_readonly_archive_and_primary(tmp_path):
    old = tmp_path / "old.sqlite"
    with closing(DataStore(old)) as db:
        db.register(sample())
    with closing(DataStore(tmp_path / "new.sqlite", archives=[old])) as db:
        db.register(sample("new", "finish"))
        handler = Handler.__new__(Handler)
        handler.store = db
        assert (
            ask(handler, "turnover", "d", to="new")["data"]["answer"]["common_count"]
            == 2
        )
        assert ask(handler, "largest", "d")["status"] == "available"


def test_region_uses_positive_area_and_exact_dbu_edges(service):
    service.store.register(sample())

    def count(bbox):
        return ask(service, "region_counts", "d", bbox_um=bbox)["data"]["answer"]

    assert count("[0,0,0.0045,1]") == dict(standard_cell_count=1, macro_count=0)
    assert count("[0,0,0.004500000001,1]") == dict(standard_cell_count=1, macro_count=1)
    assert count("[0.005,0,1,1]") == dict(standard_cell_count=0, macro_count=1)
    assert count("[-1,-1,0,0]") == dict(standard_cell_count=0, macro_count=0)
    for v in ("[1,2,0,1]", "[0,0,1,0]", "[0,0,NaN,1]", "[true,0,1,2]", "[0,0,1,Inf]"):
        with pytest.raises(ValueError):
            count(v)
    for case in ("holes", "bad_class"):
        row = sample(case)
        if case == "holes":
            row["physical_context"].pop()
        else:
            row["entities"][1]["attributes"]["is_macro"] = "1"
        service.store.register(row)
        assert (
            ask(service, "region_counts", case, bbox_um="[-1,-1,0,0]")["status"]
            == "partial"
        )


def test_stage_review_reports_missing_sections_and_rejects_wrong_run(service):
    service.store.register(sample())
    service.store.register(sample("next", "finish"))
    result = ask(service, "stage_review", "d", to="next", detail="full")
    assert result["status"] == "partial"
    proof = result["data"]["proof"]
    assert "fanout.receivers" in proof
    assert result["data"]["answer"]["highest_signal_fanout"]["name"] == "signal"
    assert "hold" not in result["data"]["answer"]
    assert any(key.startswith("hold.") for key in result["data"]["missing_fields"])
    foreign = sample("other", "finish")
    foreign["snapshot"]["run_id"] = "other-run"
    service.store.register(foreign)
    with pytest.raises(ValueError):
        ask(service, "stage_review", "d", to="other")


def test_review_conditions_use_measured_units_and_require_complete_evidence(service):
    service.store.register(sample())
    row = sample("target", "finish")
    refs = row["snapshot"]["source_artifacts"]
    refs.append(
        dict(
            refs[0],
            category="raw_dbnetwork_map",
            artifact_id="map",
            logical_path="map.json",
        )
    )
    for point in row["timing_points"][1:]:
        point["mapping_status"] = "mapped"
    row["timing_paths"].append(
        dict(row["timing_paths"][0], path_id="h", check="hold", slack=-0.125)
    )
    row["timing_points"] += [
        dict(p, point_id="h" + p["point_id"], path_id="h") for p in row["timing_points"]
    ]
    service.store.register(row)

    def review(criteria, to="target", sid="d"):
        return ask(
            service, "stage_review", sid, to=to, criteria=criteria, detail="full"
        )

    result = review("hold_slack_ns>=-0.125,max_fanout=1,added_count<2")
    assert result["status"] == "available", result["missing"]
    assert result["data"]["answer"]["all_match"]
    assert [c["observed"] for c in result["data"]["answer"]["checks"]] == [-0.125, 1, 0]
    failed = review("hold_slack_ns>-0.125")
    assert failed["status"] == "available" and not failed["data"]["answer"]["all_match"]
    assert failed["data"]["receipt"] != result["data"]["receipt"]
    missing = review("hold_slack_ns>-0.125", to="d", sid="target")
    assert missing["status"] == "partial" and not missing["data"]["answer"]
    for term in (
        "max_fanout<1.5",
        "hold_slack_ns=NaN",
        "bad<1",
        "added_count<-1",
        "max_fanout<1,max_fanout<1",
        "max_fanout<1 or 1",
    ):
        with pytest.raises(ValueError):
            review(term)
