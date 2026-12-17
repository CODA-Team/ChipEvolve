"""Scope, exact names and no-I/O guarantees for stored path and link questions."""

import json
from copy import deepcopy

import pytest

from eda_ai_client import EdaAiError, StageSession, read_sheet
from eda_ai_client.path_view import field_schema
from eda_ai_client.sheet_cli import main

from .test_sheet import Client, saved
from .test_stored_path import ORDER, PINS, STAGES, make, seal

A, B = PINS["startpoint"], PINS["endpoint"]
CN = f"从布局到全局布线，建立路径 {A} → {B}，给出各阶段的实例数和网数"
EN = f'place to global_route setup path from "{A}" to "{B}", data pins per stage'
DELTA = f"place -> global_route setup path {A} -> {B}, last minus first slack"
TEMPLATE = 'For setup path "X/Q" -> "Y/D", report data pins per stage.'
NEW = TEMPLATE.replace("X/Q", A).replace("Y/D", B)
APPROVED = dict(
    stages=ORDER,
    current=ORDER[-1],
    path_check="setup",
    reports=[
        dict(
            id="pins",
            question=TEMPLATE,
            answer_schema=field_schema("data_pin_names", 2),
        )
    ],
)


class Trace:
    def __init__(self, *, gap=False, fail=False):
        self.calls = []
        self.gap = gap
        self.fail = fail

    def resolve_scope(self, **kw):
        stage = kw["stage"]
        if self.fail and stage == "place":
            raise EdaAiError("missing")
        scope = make()[0]["data"]["proof"][stage + ".original"]["snapshot"]
        return dict(
            contract_version="0.2",
            tool="resolve_scope",
            scope=scope,
            data=dict(snapshot=scope, candidates=[scope]),
            status="available",
            missing=[],
        )

    def facts(self, sid, **q):
        self.calls.append(q)
        assert sid == "p" and q == dict(
            task="path_trace", **PINS, to="g", sections=q["sections"]
        )
        packet, _ = make(gap=self.gap)
        packet["data"]["selectors"] = q
        seal(packet)
        return packet


def test_no_template_needed_and_saved_wider_read_is_reprojected():
    client = Trace()
    sheet = read_sheet(client, "run", [CN, EN, DELTA, CN])
    assert sheet["summary"] == dict(
        status="available", completed=4, total=4, pending=[], fact_reads=1
    )
    assert client.calls[0]["sections"] == "footprint,pins"
    assert sheet["results"]["1"]["answer"]["stages"][0] == dict(
        stage="place", instance_count=1, net_count=1
    )
    assert sheet["results"]["2"]["answer"]["stages"][0]["data_pin_names"] == [
        A,
        "int",
        B,
    ]
    assert sheet["results"]["3"]["answer"] == dict(slack_change_ns=0.125)
    sheet["results"]["2"]["answer"] = {}
    again = read_sheet(
        None, "run", [NEW], certified=APPROVED, offline=True, **saved(sheet)
    )
    assert again["results"]["1"]["answer"]["stages"][1]["data_pin_names"] == [
        A,
        "int",
        B,
    ]
    assert again["summary"]["fact_reads"] == 0
    assert again["proofs"] == sheet["proofs"]
    for changed in [
        EN.replace("setup", "hold"),
        EN.replace(A, A.upper()),
        EN.replace("data pins", "peak slew"),
        EN.replace("place to global_route", "global_route to place"),
    ]:
        missing = read_sheet(None, "run", [changed], offline=True, **saved(sheet))
        assert (
            missing["results"]["1"]["status"] == "needs_evidence"
            and not missing["proofs"]
        )


def test_same_plain_path_question_works_in_interactive_and_batch_sessions():
    c = Trace()
    session = StageSession.for_question(c, "run", CN)
    assert session.stages == STAGES
    first = session.ask(CN)
    assert first["answer"]["stages"][1] == dict(
        stage=ORDER[-1], instance_count=2, net_count=1
    )
    got = session.ask_many([CN, DELTA])
    assert got["results"][CN] == first
    assert got["results"][DELTA]["answer"] == dict(slack_change_ns=0.125)
    assert got == session.ask_many([CN, DELTA], saved=got["proofs"])
    assert len(c.calls) == 3


def test_saved_partial_online_retries_and_offline_preserves_gap():
    c = Trace(gap=True)
    prior = read_sheet(c, "run", [NEW], certified=APPROVED)
    assert prior["summary"]["pending"][0]["missing"] == ["place.no_stored_match"]
    assert "answer" not in prior["results"]["1"]
    assert (
        read_sheet(None, "run", [EN], offline=True, **saved(prior))["results"]
        == prior["results"]
    )
    c.gap = False
    assert read_sheet(c, "run", [EN], **saved(prior))["summary"]["completed"] == 1
    assert len(c.calls) == 2
    missing = read_sheet(Trace(fail=True), "run", [CN])
    assert missing["results"]["1"] == dict(status="needs_scope", stages=["place"])


def test_conflicting_or_tampered_saved_observations_are_not_used():
    a = read_sheet(Trace(), "run", [CN])
    b = read_sheet(Trace(), "run", [EN])
    a["proofs"].update(b["proofs"])
    assert (
        read_sheet(None, "run", [DELTA], offline=True, **saved(a))["summary"][
            "completed"
        ]
        == 1
    )
    packet = a["proofs"].pop(next(iter(b["proofs"])))
    values = packet["data"]["answer"]
    values["stages"][1]["slack_ns"] += 1
    values["slack_change_ns"] += 1
    a["proofs"][seal(packet)] = packet
    with pytest.raises(ValueError, match="conflicting"):
        read_sheet(None, "run", [DELTA], offline=True, **saved(a))
    values["stages"].reverse()
    with pytest.raises(EdaAiError):
        read_sheet(None, "run", [EN], offline=True, **saved(a))


def test_extra_requirements_ambiguity_and_wrong_stage_never_read():
    invalid = [
        CN + "，解释原因",
        CN + "，换用 ff 角",
        DELTA + " in ps",
        EN.replace("setup ", ""),
        EN.replace("setup", "max"),
        EN.replace("global_route", "place"),
        EN.replace("data pins", "rerun and report data pins"),
        CN.replace("各阶段", "三个阶段"),
    ]
    result = read_sheet(object(), "run", invalid)
    assert [r["question"] for r in result["summary"]["pending"]] == invalid
    for config in [
        APPROVED["reports"],
        dict(APPROVED, path_check="hold"),
        dict(APPROVED, current="place"),
        dict(
            APPROVED,
            reports=APPROVED["reports"] + [dict(APPROVED["reports"][0], id="also")],
        ),
    ]:
        assert (
            read_sheet(object(), "run", [NEW], certified=config)["summary"]["completed"]
            == 0
        )
    changed = [
        NEW + " Recompute.",
        NEW.replace(A, A + " or X"),
        NEW.replace(A, r"bad\k"),
        NEW.replace('"', ""),
        NEW.replace("setup", "hold"),
        NEW.replace("data pins", "slack"),
        NEW + "\n",
        NEW.replace("per stage", "at place"),
    ]
    assert (
        read_sheet(object(), "run", changed, certified=APPROVED)["summary"]["completed"]
        == 0
    )


@pytest.mark.parametrize(
    "bad",
    [
        dict(stages=[]),
        dict(stages=["place", "place"]),
        dict(stages=["x="]),
        dict(current="unknown"),
        dict(path_check="max"),
        dict(extra=True),
        dict(reports=[]),
        dict(reports=None),
    ],
)
def test_invalid_host_context_before_io(bad):
    with pytest.raises(ValueError):
        read_sheet(object(), "run", certified=dict(APPROVED, **bad))


@pytest.mark.parametrize("quoted", [True, False])
@pytest.mark.parametrize(
    ("question", "field", "task"),
    [
        ('For macro "Mem", report orientation.', "orientation", "macro_links"),
        (
            'For instance "Mem", report signal pin count.',
            "signal_pin_count",
            "instance_links",
        ),
        ('For net "Mem", report load count.', "load_count", "net_links"),
        (
            'For "Mem" and "B", report shared signal net count.',
            "shared_net_count",
            "shared_links",
        ),
    ],
)
def test_connection_transfer_rebinds_each_name_only_in_scoped_form(
    question, field, task, quoted
):
    other = r"ctrl\\ALU/C\[2\]\$ff"
    request = question.replace("Mem", r"top/mem\[1\]").replace('"B"', f'"{other}"')
    if not quoted:
        question = question.replace('"', "")
        request = request.replace('"', "")
    item = dict(
        id="link",
        question=question,
        answer_schema=dict(
            type="object",
            properties={
                field: dict(type="string" if field == "orientation" else "integer")
            },
        ),
    )
    config = dict(stages=["place"], current="place", reports=[item])

    class Links(Client):
        def facts(self, sid, **q):
            p = super().facts(sid, **q)
            data = p["data"]
            data["proof"] = {"links.place": data["proof"]["base"]}
            data["answer"] = dict(
                stage="place", **q, **{field: "R0" if field == "orientation" else 2}
            )
            seal(p)
            return p

    c = Links()
    report = read_sheet(
        c, "r", [request, request + " Exclude top ports."], certified=config
    )
    assert report["summary"]["completed"] == 1
    sid, query = c.reads[0]
    assert sid == "a" and query["task"] == task and query["name"] == r"top/mem\[1\]"
    if task == "shared_links":
        assert query["with_instance"] == other
    assert (
        read_sheet(object(), "r", [request], certified=[item])["summary"]["completed"]
        == 0
    )


def test_offline_cli_projects_a_new_approved_question(tmp_path, capsys):
    report = read_sheet(Trace(), "run", [EN, CN])
    record = saved(report)
    path = tmp_path / "record"
    path.write_bytes(record["saved"])
    config = tmp_path / "approved"
    config.write_text(json.dumps(deepcopy(APPROVED)))
    assert (
        main(
            [
                "--run",
                "run",
                "--reuse",
                str(path),
                "--receipt",
                record["receipt"],
                "--offline",
                "--certified",
                str(config),
                NEW,
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["results"]["1"] == report["results"]["1"]


def test_ordered_cell_comparison_never_infers_order_from_default_stages():
    template = (
        'Compare macro "M" in all three states: bbox, orientation, SIGNAL pin count and distinct SIGNAL net count. '
        "State whether all four facts stayed unchanged."
    )
    q = template.replace('"M"', '"core/sram[2]"')
    config = dict(
        stages=["place", "cts", "global_route"],
        current="global_route",
        reports=[
            dict(
                id="stable",
                question=template,
                answer_schema=dict(
                    type="object",
                    properties=dict(
                        unchanged=dict(type="boolean"),
                        stages=dict(
                            type="array",
                            items=dict(
                                type="object",
                                properties=dict(
                                    stage=dict(type="string"),
                                    orientation=dict(type="string"),
                                    signal_pin_count=dict(type="integer"),
                                    signal_net_count=dict(type="integer"),
                                    bbox_um=dict(
                                        type="array", items=dict(type="number")
                                    ),
                                ),
                            ),
                        ),
                    ),
                ),
            )
        ],
    )

    class Cells(Client):
        def facts(self, sid, **query):
            from .test_links import scope

            assert sid == "a" and query == dict(
                task="macro_links", name="core/sram[2]", via="b", to="c"
            )
            p = super().facts(sid, **query)
            d = p["data"]
            d["proof"] = {
                "links." + s: dict(snapshot=scope(s)) for s in config["stages"]
            }
            d["answer"] = dict(
                stages=[
                    dict(
                        stage=s,
                        name=query["name"],
                        bbox_um=[0, 0, 8, 4],
                        orientation="R0",
                        signal_pin_count=7,
                        distinct_signal_net_count=5,
                    )
                    for s in config["stages"]
                ],
                unchanged=True,
            )
            seal(p)
            return p

    r = read_sheet(Cells(), "r", [q], certified=config)
    answer = r["results"]["1"]["answer"]
    assert (
        answer["unchanged"]
        and [row["stage"] for row in answer["stages"]] == config["stages"]
    )
    assert answer["stages"][1]["signal_net_count"] == 5
    for invalid in (
        config["reports"],
        dict(config, current="place"),
        dict(config, stages=ORDER),
    ):
        assert (
            read_sheet(object(), "r", [q], certified=invalid)["summary"]["completed"]
            == 0
        )
    for extra in (" Also check placement quality.", " Recompute."):
        assert (
            read_sheet(object(), "r", [q + extra], certified=config)["summary"][
                "completed"
            ]
            == 0
        )


def test_same_path_shorthand_needs_one_unambiguous_anchor():
    follow = ["同一路径，数据路径引脚", "Same path, last minus first slack"]
    one = read_sheet(Trace(), "run", [CN, *follow])
    assert one["summary"]["completed"] == 3 and one["summary"]["fact_reads"] == 1
    assert len(one["proofs"]) == 1
    offline = read_sheet(
        None,
        "run",
        [*follow, "同一路径，最大电容", "同一路径，解释原因"],
        offline=True,
        **saved(one),
    )
    assert offline["results"]["1"] == one["results"]["2"]
    assert offline["results"]["2"] == one["results"]["3"]
    assert offline["results"]["3"]["status"] == "needs_evidence"
    assert offline["results"]["4"]["status"] == "needs_investigation"
    for text in (follow, ["invalid", *follow]):
        assert read_sheet(object(), "run", text)["summary"]["completed"] == 0
    ambiguous = read_sheet(Trace(), "run", [CN, EN, *follow])
    assert ambiguous["summary"]["completed"] == 2
    assert (
        read_sheet(None, "run", follow, offline=True, **saved(ambiguous))["summary"][
            "completed"
        ]
        == 0
    )
    multiple = read_sheet(Trace(), "run", [CN])
    multiple["proofs"].update(read_sheet(Trace(), "run", [EN])["proofs"])
    assert (
        read_sheet(None, "run", follow, offline=True, **saved(multiple))["summary"][
            "completed"
        ]
        == 0
    )
    blocked = read_sheet(
        None, "run", follow, certified=APPROVED, offline=True, **saved(one)
    )
    assert blocked["summary"]["completed"] == 0


@pytest.mark.parametrize(
    "name",
    [
        r"top/A\q",
        "top/A\\",
        r"top/A\\\q",
        r"top/A\,",
        r"top/A\ B",
        r'"top/A\[2\]"',
        r"top/A\[2\] and Z",
        r"top/A\[2\]; submit",
        r"top/A\[2\] at place",
        r"top/A\[2\] except Z",
    ],
)
def test_native_link_names_never_absorb_qualifiers_or_change_quotes(name):
    question = "For A and B, report shared signal net count."
    report = dict(
        id="pair",
        question=question,
        answer_schema=dict(
            type="object", properties=dict(shared_net_count=dict(type="integer"))
        ),
    )
    config = dict(stages=["place"], current="place", reports=[report])
    tasks = [question.replace(key, name) for key in ("A", "B")]
    result = read_sheet(object(), "r", tasks, certified=config)
    assert not result["scopes"] and result["summary"]["completed"] == 0


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("confirmed,reads", [(3, 1), (None, 2), (2, 2), (3.0, 2)])
def test_share_only_attested_default_link_limits(reverse, confirmed, reads):
    class Links(Client):
        def facts(self, sid, **query):
            packet = super().facts(sid, **query)
            data = packet["data"]
            proof = data["proof"]["base"]
            if confirmed is not None:
                proof["limit"] = confirmed
            data["proof"] = {"links.place": proof}
            data["answer"] = dict(
                stage="place",
                name=query["name"],
                load_count=7,
                first_macros=["A", "B", "C"][: int(query.get("limit", 3))],
                last_macros=[],
            )
            seal(packet)
            return packet

    reports = [
        dict(
            id="count",
            question="For net N, report load count.",
            answer_schema=dict(
                type="object", properties=dict(load_count=dict(type="integer"))
            ),
        ),
        dict(
            id="names",
            question="For net N, report first three receiving macro names and load count.",
            answer_schema=dict(
                type="object",
                properties=dict(
                    load_count=dict(type="integer"),
                    first_macros=dict(type="array", items=dict(type="string")),
                ),
            ),
        ),
    ]
    config = dict(stages=["place"], current="place", reports=reports)
    c = Links()
    queries = [r["question"] for r in reports]
    if reverse:
        queries.reverse()
    sheet = read_sheet(c, "r", queries, certified=config)
    assert sheet["summary"]["completed"] == 2
    assert len(c.reads) == len(sheet["proofs"]) == reads
    assert sheet["results"]["1" if reverse else "2"]["answer"]["first_macros"] == [
        "A",
        "B",
        "C",
    ]
    replay = read_sheet(
        None, "r", queries[::-1], certified=config, offline=True, **saved(sheet)
    )
    assert replay["summary"]["completed"] == 2 and replay["summary"]["fact_reads"] == 0
    assert replay["results"]["2"] == sheet["results"]["1"]
    assert replay["results"]["1"] == sheet["results"]["2"]
    # A different requested count or another net still needs its own evidence.
    more = deepcopy(reports[1])
    more.update(id="two", question=more["question"].replace("three", "two"))
    other = [more["question"], reports[0]["question"].replace(" N,", " n,")]
    result = read_sheet(
        c, "r", other, certified=dict(config, reports=[*reports, more]), **saved(sheet)
    )
    assert result["summary"]["fact_reads"] == 2
    assert c.reads[-2][1]["limit"] == "2" and c.reads[-1][1]["name"] == "n"
