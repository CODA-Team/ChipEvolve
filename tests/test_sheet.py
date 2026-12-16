"""Bound work lists, exact recovery, and role-limited template reuse."""

import hashlib
import json
from copy import deepcopy

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, read_sheet
from eda_ai_client.sheet_cli import main

from .test_links import STAGES, response, scope

FAN = "place highest fanout"
TARGET = "place worst setup to u[2]/D"
NEAR = "At place, return the two closest cells to A[2], by Manhattan distance."
SHAPE = dict(
    type="object",
    properties=dict(
        instances=dict(
            type="array",
            items=dict(type="object", properties=dict(distance_um=dict(type="number"))),
        )
    ),
)
SEED = dict(id="neighbors", question=NEAR, answer_schema=SHAPE)


def saved(report):
    raw = json.dumps(report).encode()
    return dict(saved=raw, receipt=hashlib.sha256(raw).hexdigest())


class Client:
    def __init__(self):
        self.reads = []
        self.lookups = []
        self.rows = []
        self.fail = set()
        self.missing = []
        self.bad = False

    def resolve_scope(self, **kw):
        assert kw["run_id"] == "r" and kw["origin"] == "flow"
        self.lookups.append(kw["stage"])
        if kw["stage"] not in STAGES:
            raise EdaAiError("no stage")
        return response(kw["stage"])

    def get_run_summary(self, run_id):
        return dict(
            tool="get_run_summary",
            contract_version="0.2",
            scope=dict(run_id=run_id),
            status="available",
            missing=[],
            data=dict(
                run_id=run_id,
                run_found=True,
                design_id="chip",
                revision_id="v",
                snapshots=self.rows,
            ),
        )

    def facts(self, sid, **q):
        self.reads.append((sid, q))
        if sid in self.fail:
            raise EdaAiError("unavailable")
        original = scope(next(s for s, v in STAGES.items() if v == sid))
        proof = dict(
            base=dict(
                snapshot=original, sources=[dict(artifact_id="f", sha256="a" * 64)]
            )
        )
        if "timing" in q:
            snap = dict(original, snapshot_id=q["timing"])
            if self.bad:
                snap["run_id"] = "wrong"
            proof["analysis"] = dict(proof["base"], snapshot=snap)
        answer = (
            dict(instances=[dict(distance_um=0.5)])
            if q["task"] == "nearest"
            else dict(value=2)
        )
        if q["task"] == "pair":
            answer["examples_truncated"] = True
        data = dict(
            version=1,
            scope=original,
            snapshot_id=sid,
            selectors=q,
            missing_fields=self.missing,
            answer=answer,
            proof=proof,
        )
        key = hashlib.sha256(
            json.dumps(
                data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        return dict(
            contract_version="0.2",
            tool="engineering_facts",
            scope=original,
            missing=self.missing,
            status="partial" if self.missing else "available",
            data=dict(data, receipt=key),
            evidence=[dict(sha256=key)],
        )


def supplement(sid="extra", parent="a", **selectors):
    ctx = dict(
        requested_filters=dict(to_pin="u[2]/D", **selectors), parent_snapshot_id=parent
    )
    return dict(
        snapshot=dict(
            scope("place"), snapshot_id=sid, run_summary=dict(timing_context=ctx)
        )
    )


def test_read_once_recover_and_reproject():
    client = Client()
    client.fail.add("c")
    questions = [
        FAN,
        "global_route clocks",
        FAN,
        "finish clocks",
        "为什么功耗增加？",
        "place power of instance U",
    ]
    first = read_sheet(client, "r", questions)
    assert client.lookups == ["place", "global_route", "finish"]
    assert len(client.reads) == 2 and len(first["proofs"]) == 1
    assert first["results"]["1"] == first["results"]["3"]
    pending = first["summary"]["pending"]
    assert [r["id"] for r in pending] == ["2", "4", "5", "6"]
    assert [r["status"] for r in pending] == [
        "needs_investigation",
        "needs_scope",
        "needs_investigation",
        "needs_analysis",
    ]
    assert first["results"]["6"]["options"] == dict(name="U")
    client.fail.clear()
    second = read_sheet(client, "r", questions, **saved(first))
    assert second["summary"]["completed"] == 3
    assert second["summary"]["fact_reads"] == 1
    assert client.reads[-1][0] == "c"
    second["results"]["1"]["answer"]["value"] = 99
    again = read_sheet(
        None,
        "r",
        [FAN, "place top 2 fanout", "cts clocks"],
        offline=True,
        **saved(second),
    )
    assert again["results"]["1"]["answer"] == {"value": 2}
    assert again["results"]["2"]["status"] == "needs_evidence"
    assert again["results"]["3"]["status"] == "needs_scope"
    assert again["summary"]["fact_reads"] == 0


def test_only_complete_evidence_is_reused_online():
    c = Client()
    c.missing = ["load"]
    partial = read_sheet(c, "r", [FAN])
    assert "answer" not in partial["results"]["1"]
    assert partial["summary"]["pending"][0]["missing"] == ["load"]
    c.missing = []
    complete = read_sheet(c, "r", [FAN], **saved(partial))
    assert complete["summary"]["completed"] == 1
    assert len(c.reads) == 2
    pair = read_sheet(c, "r", ["place shared nets between foo and bar"])
    assert "answer" not in pair["results"]["1"]
    assert "truncated" in pair["results"]["1"]["reason"]


def test_directed_matches_exact_parent_and_pin_without_launching():
    c = Client()
    c.rows = [supplement("ignored", parent="wrong"), supplement("other", from_pin="a")]
    missing = read_sheet(c, "r", [TARGET])
    assert missing["results"]["1"]["status"] == "needs_analysis"
    assert c.reads == []
    offline = read_sheet(None, "r", [TARGET], offline=True, **saved(missing))
    assert offline["results"]["1"]["status"] == "needs_evidence"
    c.rows.append(supplement())
    result = read_sheet(c, "r", [TARGET, TARGET], **saved(missing))
    assert result["summary"]["completed"] == 2
    assert c.reads == [
        ("a", dict(task="directed", timing="extra", endpoint="u[2]/D", check="setup"))
    ]
    assert (
        read_sheet(None, "r", [TARGET, TARGET], offline=True, **saved(result))[
            "results"
        ]
        == result["results"]
    )
    c.rows.append(supplement("second"))
    ambiguous = read_sheet(c, "r", [TARGET], **saved(result))
    assert ambiguous["results"]["1"]["status"] == "needs_investigation"
    assert len(c.reads) == 1


@pytest.mark.parametrize("change", ["identity", "origin", "summary"])
def test_directed_does_not_trust_unverified_inventory(change):
    c = Client()
    c.rows = [supplement()]
    if change == "identity":
        c.rows[0]["snapshot"]["revision_id"] = "changed"
    if change == "origin":
        c.bad = True
    if change == "summary":
        c.rows = [{}]
    report = read_sheet(c, "r", [TARGET, FAN])
    assert report["summary"]["completed"] == 1
    assert "answer" not in report["results"]["1"]
    assert report["results"]["2"]["status"] == "available"


def test_compiled_template_uses_new_case_sensitive_name_and_checked_output():
    c = Client()
    new = NEAR.replace("A[2]", "top/Cell[0]")
    assert read_sheet(object(), "r", [new])["summary"]["completed"] == 0
    report = read_sheet(c, "r", [new], certified=[SEED])
    assert report["results"]["1"]["answer"] == {"instances": [{"distance_um": 0.5}]}
    assert c.reads[0][1]["name"] == "top/Cell[0]"
    # The same read cannot satisfy an added field by reusing the rendered row.
    alt = deepcopy(SEED)
    alt["answer_schema"]["properties"]["more"] = {"type": "number"}
    failed = read_sheet(
        None, "r", [new], certified=[alt], offline=True, **saved(report)
    )
    assert (
        failed["summary"]["completed"] == 0 and "answer" not in failed["results"]["1"]
    )
    assert (
        read_sheet(c, "r", certified=[SEED])["results"]["neighbors"]["status"]
        == "available"
    )
    assert c.reads[-1][1]["name"] == "A[2]"


@pytest.mark.parametrize(
    "text",
    [
        NEAR + " In region 1.",
        NEAR.replace("two", "three"),
        NEAR.replace("place", "cts"),
        NEAR.replace("Manhattan", "Euclidean"),
        NEAR + " Then explain.",
        NEAR + " Sort ascending.",
        NEAR.replace("A[2]", "top or U"),
        FAN,
    ],
)
def test_template_keeps_all_other_words_and_counts(text):
    assert (
        read_sheet(object(), "r", [text], certified=[SEED])["summary"]["completed"] == 0
    )


def test_ambiguous_templates_never_guess():
    second = dict(SEED, id="other", question=NEAR.replace("A[2]", "U"))
    assert (
        read_sheet(object(), "r", [NEAR], certified=[SEED, second])["summary"][
            "completed"
        ]
        == 0
    )


@pytest.mark.parametrize(
    "payload",
    [
        dict(questions=[]),
        dict(questions="hello"),
        dict(questions=[{}]),
        dict(questions=[" "]),
        dict(certified=[]),
        dict(certified=[SEED, SEED]),
        dict(certified=[dict(SEED, more=True)]),
        dict(certified=[dict(SEED, answer_schema=None)]),
        dict(offline=True, questions=[FAN]),
        dict(questions=[FAN], saved=b"{}", receipt="forged"),
        dict(questions=[FAN], receipt="orphan"),
    ],
)
def test_reject_malformed_inputs_before_reads(payload):
    with pytest.raises(ValueError):
        read_sheet(object(), "r", **payload)


def test_reject_scope_changes_and_tampered_packets(monkeypatch):
    c = Client()
    report = read_sheet(c, "r", [FAN])
    with pytest.raises(ValueError):
        read_sheet(None, "different", [FAN], offline=True, **saved(report))
    changed = deepcopy(report)
    changed["scopes"]["place"]["snapshot_id"] = "changed"
    with pytest.raises(ValueError):
        read_sheet(c, "r", [FAN], **saved(changed))
    packet = next(iter(report["proofs"].values()))
    packet["data"]["answer"]["value"] = 4
    with pytest.raises(EdaAiError):
        read_sheet(None, "r", [FAN], offline=True, **saved(report))
    original = c.resolve_scope

    def skew(**kw):
        result = original(**kw)
        if kw["stage"] == "cts":
            result["scope"]["design_id"] = "other"
        return result

    monkeypatch.setattr(c, "resolve_scope", skew)
    with pytest.raises(ValueError):
        read_sheet(c, "r", [FAN, "cts clocks"])


def test_command_file_and_offline(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(
        EdaAiClient, "resolve_scope", lambda self, **kw: response(kw["stage"])
    )
    c = Client()
    monkeypatch.setattr(
        EdaAiClient, "facts", lambda self, *args, **kw: c.facts(*args, **kw)
    )
    tasks = tmp_path / "tasks.json"
    out = tmp_path / "out.json"
    tasks.write_text(json.dumps([FAN, "why?"]))
    flags = ["--run", "r", "--questions", str(tasks), "--save", str(out)]
    assert main(flags) == 2
    summary = json.loads(capsys.readouterr().out)
    assert "results" not in summary and summary["pending"][0]["question"] == "why?"
    assert main(flags) == 1
    assert (
        main(
            [
                "--run",
                "r",
                "--reuse",
                str(out),
                "--receipt",
                summary["receipt"],
                "--offline",
                FAN,
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["results"]["1"]["status"] == "available"
    for invalid in ["null", "[]", '[{"id":"a","id":"b"}]', "[NaN]"]:
        tasks.write_text(invalid)
        assert main(["--run", "r", "--questions", str(tasks)]) == 1
        assert main(["--run", "r", "--certified", str(tasks)]) == 1
