"""An online path lookup can be handed off without ever making a read execute."""

import hashlib
import json
from copy import deepcopy

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, read_sheet
from eda_ai_client.path_view import field_schema
from eda_ai_client.sheet_trace import analyze_sheet_path
from eda_ai_client.trace import main

from .test_scoped_sheet import CN, EN, A, B, Trace
from .test_sheet import saved
from .test_stored_path import ORDER, PINS, make, seal

FRESH = "重算" + CN
REPORT = (
    f"Run a fresh native max-path query for {A} -> {B} at global_route. "
    "Report startpoint/endpoint, slack, arrival, required and ordered complete data-path pin sequence."
)
SCHEMA = field_schema(
    "startpoint,endpoint,slack_ns,arrival_ns,required_ns,data_pin_names", 1
)
CERT = dict(
    stages=ORDER,
    current="global_route",
    path_check="setup",
    reports=[dict(id="fresh", question=REPORT, answer_schema=SCHEMA)],
)


class Client(Trace):
    data_url = "http://example.invalid"

    def __init__(self, *, gap=False):
        super().__init__(gap=gap)
        self.posted = []
        self.done = False
        self.lose = False

    def _post(self, path, body):
        assert body["from_pin"] == A and body["to_pin"] == B
        sid = path.split("/")[2]
        self.posted.append((sid, body))
        if self.lose:
            self.lose = False
            raise OSError("lost")
        task = sid + "-query-" + body["request_id"]
        return dict(
            parent_snapshot_id=sid,
            snapshot_id=task,
            run=dict(
                run_id="job-" + sid, project_id="eda-ai-timing-query", task_id=task
            ),
        )

    def resume_endpoint(self, ticket, *, wait_seconds, import_result):
        assert (
            import_result
            and ticket["run"]["run_id"] == "job-" + ticket["parent_snapshot_id"]
        )
        return dict(status="succeeded" if self.done else "queued")

    def facts(self, sid, **q):
        if not {"timing", "to_timing"} & q.keys():
            return super().facts(sid, **q)
        packet, _ = make()
        data = packet["data"]
        data["selectors"] = q
        for index, key in enumerate(("timing", "to_timing")):
            if key not in q:
                continue
            stage = ORDER[index]
            data["answer"]["stages"][index]["source"] = "directed"
            proof = data["proof"]
            timing = deepcopy(proof[stage + ".original"])
            timing["snapshot"]["snapshot_id"] = q[key]
            for label in ("analysis", "mapping", "setup.path:12"):
                proof[stage + "." + label] = timing
        seal(packet)
        return packet


def test_fresh_never_delivers_stored_values_or_uses_an_implicit_max():
    c = Client()
    sheet = read_sheet(c, "run", [FRESH, CN, "recompute " + EN])
    assert len(c.calls) == 1 and not c.posted
    assert sheet["summary"]["completed"] == 1
    for key in ("1", "3"):
        row = sheet["results"][key]
        assert row["operation"] == "fresh-path" and row["analysis_stages"] == ORDER
        assert "answer" not in row
    assert sheet["results"]["2"]["status"] == "available"
    offline = read_sheet(
        None, "run", [FRESH, CN, "recompute " + EN], offline=True, **saved(sheet)
    )
    assert offline["results"] == sheet["results"] and "path_origin" not in offline
    for text in [
        FRESH + "，解释原因",
        "不要" + FRESH,
        FRESH + " at ff",
        FRESH.replace("建立", "max"),
        REPORT,
    ]:
        assert (
            read_sheet(object(), "run", [text])["results"]["1"]["status"]
            == "needs_investigation"
        )


def test_certified_fresh_report_binds_only_named_slots():
    from eda_ai_client.sheet import _compile

    def plan(text, **config):
        return _compile([text], dict(CERT, **config))[1][0]

    assert plan(REPORT) == dict(
        PINS, snapshot="global_route", task="fresh_path", sections="pins"
    )
    assert plan(REPORT.replace(A, "IN"))["startpoint"] == "IN"
    assert plan(REPORT, path_check="hold") is None
    assert plan(REPORT, current="place") is None
    assert (
        plan(
            REPORT,
            reports=[
                dict(CERT["reports"][0], answer_schema=field_schema("slack_ns", 1))
            ],
        )
        is None
    )
    assert (
        plan(REPORT, reports=CERT["reports"] + [dict(CERT["reports"][0], id="dup")])
        is None
    )
    for bad in [
        REPORT + " Explain why.",
        REPORT.replace(A, "x or y"),
        REPORT.replace("max", "min"),
        REPORT.replace("global_route", "place"),
        REPORT.replace("ordered", "reverse"),
    ]:
        assert plan(bad) is None


@pytest.mark.parametrize(
    "change",
    [
        "sha",
        "stage",
        "service",
        "session",
        "operation",
        "missing",
        "other",
        "offline",
        "original",
        "fields",
        "scope",
        "wait",
        "journal",
        "wrong_type",
    ],
)
def test_mismatched_handoff_never_posts(tmp_path, change):
    c = Client(gap=True)
    sheet = read_sheet(c, "run", [EN])
    job = tmp_path / "job"
    args = dict(item="1", mode="missing", journal=job)
    if change == "stage":
        sheet["results"]["1"]["analysis_stages"] = ORDER
    if change == "service":
        c.data_url += "2"
    if change == "session":
        sheet["path_origin"]["requested_at"] = "never"
    if change == "operation":
        args["mode"] = "fresh"
    if change == "missing":
        sheet["summary"]["pending"][0]["missing"] = ["place.unique_complete_path"]
    if change == "other":
        args["item"] = "2"
    if change == "offline":
        sheet = read_sheet(None, "run", [EN], offline=True, **saved(sheet))
    if change == "original":
        c.gap = False
    if change == "fields":
        sheet["items"][0]["answer_schema"] = field_schema("net_count", 2)
    if change == "scope":
        sheet["scopes"]["place"]["revision_id"] = "other"
    if change == "wait":
        args["wait_seconds"] = True
    if change == "journal":
        args["resume_only"] = True
    if change == "wrong_type":
        args.update(resume_only=True, journal="file")
    source = saved(sheet)
    if change == "sha":
        source["receipt"] = "a" * 64
    with pytest.raises((ValueError, EdaAiError)):
        analyze_sheet_path(c, **source, **args)
    assert not c.posted and not job.exists()


@pytest.mark.parametrize("fresh", [True, False])
def test_dedup_lost_reply_poll_and_verified_projections(tmp_path, fresh):
    c = Client(gap=not fresh)
    sheet = read_sheet(c, "run", [FRESH if fresh else CN, "同一路径，数据路径引脚"])
    assert len(c.calls) == 1 and not c.posted
    job = tmp_path / "job"

    def act(item="1", file=job, **kw):
        return analyze_sheet_path(
            c,
            **saved(sheet),
            mode="fresh" if fresh else "missing",
            item=item,
            journal=file,
            **kw,
        )

    c.lose = True
    with pytest.raises(OSError):
        act()
    with pytest.raises(ValueError):
        act(resume_only=True)
    assert len(c.posted) == 1
    row = act()
    assert row["status"] == "pending" and "answer" not in row
    assert c.posted[0] == c.posted[1]
    assert [s for s, _ in c.posted[1:]] == (["p", "g"] if fresh else ["p"])
    c.done = True
    assert act(resume_only=True)["answer"]["stages"][0]["net_count"] == 1
    b = act("2", resume_only=True)
    assert b["answer"]["stages"][1]["data_pin_names"] == [A, "int", B]
    assert act("2", tmp_path / "other") == b
    n = 2 if fresh else 1
    assert c.posted[1 : n + 1] == c.posted[n + 1 :]
    raw = json.loads(job.read_bytes())
    raw["jobs"]["place"]["request_id"] = "b" * 32
    job.write_text(json.dumps(raw))
    with pytest.raises(ValueError):
        act()
    assert len(c.posted) == 1 + 2 * n


@pytest.mark.parametrize("delta", [True, False])
def test_cli_needs_explicit_mode_and_can_deliver_without_listing_pins(
    tmp_path, capsys, monkeypatch, delta
):
    c = Client(gap=True)
    for method in ("_post", "facts", "resolve_scope", "resume_endpoint"):
        monkeypatch.setattr(
            EdaAiClient,
            method,
            lambda self, *a, _key=method, **kw: getattr(c, _key)(*a, **kw),
        )
    q = EN.replace("data pins", "data pins and last minus first slack") if delta else EN
    original = saved(read_sheet(c, "run", [q]))
    sheet = tmp_path / "sheet"
    sheet.write_bytes(original["saved"])
    job = tmp_path / "job"
    output = tmp_path / "delivery"
    opts = [
        "--url",
        c.data_url,
        "--sheet",
        str(sheet),
        "--receipt",
        original["receipt"],
        "--item",
        "1",
    ]
    for args in (
        [],
        ["--resume", str(job)],
        ["--fresh", str(job)],
        ["--complete-missing", str(job), "--check", "hold"],
        ["--complete-missing", str(job), "--deliver", str(job)],
        ["--complete-missing", str(job), "--deliver", str(tmp_path / "absent" / "f")],
    ):
        assert main([*opts, *args]) == 1
        assert capsys.readouterr().err and not c.posted
    assert main([*opts, "--complete-missing", str(job), "--deliver", str(output)]) == 2
    assert (
        json.loads(capsys.readouterr().out)["status"] == "pending"
        and not output.exists()
    )
    c.done = True
    assert main([*opts, "--resume", str(job), "--deliver", str(output)]) == 0
    result = json.loads(capsys.readouterr().out)
    if delta:
        assert result["slack_change_ns"] == 0.125
    else:
        assert "slack_change_ns" not in result
    assert result["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert "answer" not in result and json.loads(output.read_bytes())["answer"][
        "stages"
    ][0]["data_pin_names"] == [A, "int", B]
    assert main([*opts, "--resume", str(job), "--deliver", str(output)]) == 1
    assert len(c.posted) == 1
    journal = json.loads(job.read_bytes())
    journal["request"]["mode"] = {}
    job.write_text(json.dumps(journal))
    assert main([*opts, "--resume", str(job)]) == 1
    assert len(c.posted) == 1


def test_host_fresh_policy_never_releases_an_available_sample():
    from .test_scoped_sheet import APPROVED, NEW

    client = Client()
    fresh = dict(APPROVED, exact_paths="fresh")
    row = read_sheet(client, "run", [NEW], certified=fresh)
    assert row["results"]["1"]["operation"] == "fresh-path"
    assert row["summary"]["pending"][0]["analysis_stages"] == ORDER
    assert "answer" not in row["results"]["1"] and not client.posted
    offline = read_sheet(
        None, "run", [NEW], certified=fresh, offline=True, **saved(row)
    )
    assert offline["results"] == row["results"] and "path_origin" not in offline
    assert (
        read_sheet(client, "run", [NEW], certified=APPROVED)["summary"]["completed"]
        == 1
    )
    for opts in [dict(exact_paths=True), dict(path_check=None), dict(vary_regions=1)]:
        with pytest.raises(ValueError):
            read_sheet(client, "run", [NEW], certified=dict(fresh, **opts))


def test_batch_checks_last_selection_before_submitting_or_writing(tmp_path):
    from eda_ai_client.sheet_trace import analyze_sheet_paths

    c = Client(gap=True)
    sheet = read_sheet(c, "run", [FRESH, CN, "recompute " + EN, EN])
    source = saved(sheet)
    folder = tmp_path / "jobs"

    def act(items, **kw):
        return analyze_sheet_paths(c, **source, directory=folder, items=items, **kw)

    items = {"1": "fresh", "2": "missing", "3": "fresh", "4": "missing"}
    for bad in [
        {},
        dict(items, **{"4": "fresh"}),
        dict(items, other="missing"),
        {"1": True},
    ]:
        with pytest.raises(ValueError):
            act(bad)
    with pytest.raises(ValueError):
        act(items, resume_only=True)
    assert not folder.exists() and not c.posted
    c.lose = True
    with pytest.raises(OSError):
        act(items)
    with pytest.raises(ValueError):
        act(items, resume_only=True)
    assert len(c.posted) == 1
    first = act(items, wait_seconds=0)
    assert first["jobs"] == 3 and len(list(folder.iterdir())) == 2
    assert all(
        row["status"] == "pending" and "answer" not in row
        for row in first["results"].values()
    )
    assert len(c.posted) == 4 and c.posted[0] == c.posted[1]
    c.done = True
    result = act(items, resume_only=True)
    assert act(items) == result
    assert len(c.posted) == 4 and result["jobs"] == 3
    for i, j in [("1", "3"), ("2", "4")]:
        left, right = result["results"][i], result["results"][j]
        assert left["receipt"] == right["receipt"] and left["runs"] == right["runs"]
        assert left["answer"]["stages"][0]["net_count"] == 1
        assert right["answer"]["stages"][0]["data_pin_names"] == [A, "int", B]
    # A damaged second journal must stop the batch before even the first POST.
    for file in folder.iterdir():
        record = json.loads(file.read_bytes())
        if record["request"]["mode"] == "fresh":
            file.unlink()
        else:
            record["jobs"]["place"]["request_id"] = "b" * 32
            file.write_text(json.dumps(record))
    with pytest.raises(ValueError):
        act(items)
    assert len(c.posted) == 4 and len(list(folder.iterdir())) == 1


def test_region_slots_require_explicit_approval_and_keep_the_rule_literal():
    from eda_ai_client.sheet import _compile

    text = "In region [0, 1, 5, 9] um around M[1], count overlapping macros and standard cells at global_route. Require positive bbox intersection area; include partly overlapping instances."
    shape = dict(
        type="object",
        properties={
            k: dict(type="integer") for k in ("macro_count", "standard_cell_count")
        },
    )
    config = dict(
        stages=ORDER, reports=[dict(id="region", question=text, answer_schema=shape)]
    )
    new = text.replace("[0, 1, 5, 9]", "[-3, 1, 2.5, 3]").replace("M[1]", "top/N[2]")

    def plan(question, **opts):
        return _compile([question], dict(config, **opts))[1][0]

    assert not plan(new)
    assert plan(new, vary_regions=True) == dict(
        task="region_counts", snapshot="global_route", bbox_um="[-3, 1, 2.5, 3]"
    )
    for bad in [
        new + " Explain why.",
        new.replace("um", "nm"),
        new.replace("global_route", "place"),
        new.replace("-3, 1", "3, 1"),
        new.replace("positive", "nonnegative"),
        new.replace("top/N[2]", "M or N"),
    ]:
        assert not plan(bad, vary_regions=True)


def test_batch_reuses_stage_acknowledgments_and_rejects_conflicts(tmp_path):
    from eda_ai_client import StageSession
    from eda_ai_client.sheet_trace import _request
    from eda_ai_client.trace import _prepare_path

    c = Client()
    sheet = read_sheet(c, "run", [FRESH])

    run, labels, _, schema, path, binding = _request(
        c, sheet, saved(sheet)["receipt"], "1", "fresh"
    )
    session = StageSession.from_run(c, run, labels)
    shared = {}

    def prepare(file):
        return _prepare_path(
            c,
            session.stages,
            **path,
            journal=file,
            mode="fresh",
            schema=schema,
            wait_seconds=0,
            resume_only=False,
            _binding=deepcopy(binding),
            shared=shared,
        )

    a, _ = prepare(tmp_path / "a")
    b, _ = prepare(tmp_path / "b")
    assert not c.posted
    a()
    b()
    assert len(c.posted) == 2
    raw = json.loads((tmp_path / "b").read_bytes())
    raw["jobs"]["place"]["run_id"] = "other"
    (tmp_path / "b").write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="inconsistent runs"):
        prepare(tmp_path / "b")
    assert len(c.posted) == 2
