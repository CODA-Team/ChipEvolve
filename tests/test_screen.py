"""Cohort-wide selection is permitted only on complete, comparable evidence."""

import hashlib
import json
from copy import deepcopy

import pytest

from eda_ai_client import (
    EdaAiClient,
    EdaAiError,
    compile_screen,
    screen_results,
    screen_text,
)
from eda_ai_client.facts_cli import main
from eda_ai_client.screen import _FIELDS


def frame(run, ws, power):
    numbers = [ws, 0.1, 0, 0, power, 100]
    return dict(
        design_id="gcd",
        run_id=run,
        objective_id="a" * 64,
        condition_id="b" * 64,
        snapshot_ids=dict(orfs="db-" + run),
        metrics={key: n for (key, _), n in zip(_FIELDS.values(), numbers, strict=True)},
    )


def compare(a, b, params, mutate=None):
    query = {k: v for k, v in params.items() if k != "detail"}
    answer = {}
    proof = {}
    for side, f in (("baseline", a), ("candidate", b)):
        scope = {
            "design_id": "gcd",
            "stage": "finish",
            "snapshot_id": f["snapshot_ids"]["orfs"],
            "run_id": f["run_id"],
        }
        answer[side] = {}
        for k, (field, unit) in _FIELDS.items():
            value = f["metrics"][field]
            answer[side][k] = dict(value=value, unit=unit, corner="typical")
            proof[side + "." + k] = dict(
                snapshot=scope.copy(),
                raw_key=field,
                raw_value=value,
                authoritative_source="measurement",
                sources=[dict(artifact_id="art", sha256="a" * 64)],
                evaluation_conditions=dict(
                    corner="typical",
                    condition_id=f["condition_id"],
                    objective_id=f["objective_id"],
                ),
            )
    answer["candidate_minus_baseline"] = {
        k: answer["candidate"][k]["value"] - answer["baseline"][k]["value"]
        for k in _FIELDS
    }
    scope = proof["baseline.WS"]["snapshot"]
    data = dict(
        version=1,
        scope=scope,
        snapshot_id=scope["snapshot_id"],
        selectors=query,
        proof=proof,
        answer=answer,
        missing_fields=[],
    )
    if mutate:
        mutate(data)
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return dict(
        data=dict(data, receipt=digest),
        scope=data["scope"],
        status="partial" if data["missing_fields"] else "available",
        missing=data["missing_fields"],
        tool="engineering_facts",
        contract_version="0.2",
        evidence=[{"sha256": digest}],
    )


@pytest.fixture
def cohort(monkeypatch):
    base = frame("r", 0.3, 2)
    candidates = [frame("a", 0.2, 1), frame("b", 0.4, 1), frame("c", 0.1, 3)]
    calls = []

    def get(self, url, path, params):
        calls.append(params["to"])
        b = next(x for x in candidates if x["snapshot_ids"]["orfs"] == params["to"])
        return compare(base, b, params)

    monkeypatch.setattr(EdaAiClient, "_get", get)
    return base, candidates, calls


def test_all_ties_decimal_boundary_and_reuse(cohort):
    base, rows, calls = cohort
    proofs = {}
    r = screen_results(
        EdaAiClient(),
        base,
        rows,
        minimum="POWER_TOTAL",
        where="delta_WS>=-0.1,POWER_TOTAL<base",
        on_proof=proofs.__setitem__,
    )
    assert [x["run_id"] for x in r["answer"]["ties"]] == ["a", "b"]
    assert r["answer"]["ties"][0]["delta"]["WS"] == -0.1
    assert r["matched"] == 2 and r["excluded"] == 1
    assert r["failed_checks"] == {"delta_WS>=-0.1": 1, "POWER_TOTAL<base": 1}
    assert "最低值 1 W" in screen_text(r) and "WS -0.1 ns" in screen_text(r)
    s = screen_results(EdaAiClient(), base, rows, maximum="WS", proofs=proofs)
    assert s["answer"]["value"] == 0.4
    none = screen_results(
        EdaAiClient(),
        base,
        rows,
        maximum="WS",
        eligible={"a"},
        where="WS>=base",
        proofs=proofs,
    )
    assert not none["matched"] and none["answer"] == {"ties": [], "value": None}
    assert "没有候选" in screen_text(none)
    assert calls == ["db-a", "db-b", "db-c"]
    with pytest.raises(ValueError, match="exact candidate"):
        screen_results(EdaAiClient(), base, rows[1:], minimum="AREA", proofs=proofs)
    with pytest.raises(EdaAiError):
        screen_results(
            EdaAiClient(),
            base,
            rows,
            minimum="AREA",
            proofs={**proofs, "a": proofs["c"]},
        )
    proofs["b"]["data"]["answer"]["candidate"]["WS"]["value"] = 1
    with pytest.raises(EdaAiError):
        screen_results(EdaAiClient(), base, rows, minimum="AREA", proofs=proofs)
    assert len(calls) == 3


@pytest.mark.parametrize(
    "opts",
    [
        {},
        {"minimum": "WS", "maximum": "AREA"},
        {"minimum": "WNS"},
        {"minimum": "WS", "where": "WS>NaN"},
        {"minimum": "WS", "where": "WS>=0 or AREA<=base"},
        {"minimum": "WS", "where": "delta_WS>base"},
        {"minimum": "AREA", "where": "AREA<0,AREA<0"},
        {"minimum": "AREA", "where": "AREA<0,"},
        {"minimum": "AREA", "eligible": {"missing"}},
        {"maximum": "WS", "where": "POWER_TOTAL<2mW"},
    ],
)
def test_invalid_screen_before_read(cohort, opts):
    a, b, calls = cohort
    with pytest.raises(ValueError):
        screen_results(EdaAiClient(), a, b, **opts)
    assert not calls


@pytest.mark.parametrize(
    "change",
    [
        {"run_id": "r"},
        {"run_id": "a"},
        {"condition_id": "other"},
        {"objective_id": "other"},
        {"design_id": "other"},
        {"snapshot_ids": {"orfs": "db-a"}},
        {"metrics": {}},
    ],
)
def test_validate_whole_group_first(cohort, change):
    a, rows, calls = cohort
    rows[-1].update(change)
    with pytest.raises(ValueError):
        screen_results(EdaAiClient(), a, rows, minimum="POWER_TOTAL")
    assert not calls


@pytest.mark.parametrize("failure", ["transport", "missing"])
def test_partial_never_publishes_extremum(cohort, monkeypatch, failure):
    a, rows, _ = cohort

    def get(self, url, path, params):
        if params["to"] == "db-a":
            if failure == "transport":
                raise EdaAiError("read failed")
            return compare(
                a, rows[0], params, lambda d: d["missing_fields"].append("incomplete")
            )
        return compare(a, rows[1], params)

    monkeypatch.setattr(EdaAiClient, "_get", get)
    r = screen_results(EdaAiClient(), a, rows[:2], maximum="WS")
    assert r["status"] == "partial" and r["answer"] is None and r["matched"] == 1
    assert "无法确定" in screen_text(r)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(scope=dict(d["scope"], stage="place")),
        lambda d: d["proof"]["candidate.WS"].update(raw_value=0),
        lambda d: d["proof"]["candidate.WS"]["snapshot"].update(
            snapshot_id="db-r", run_id="r"
        ),
        lambda d: d["proof"]["candidate.TNS"]["evaluation_conditions"].update(
            corner="slow"
        ),
        lambda d: d["proof"]["candidate.AREA"].update(sources=[]),
        lambda d: d["proof"]["candidate.AREA"].update(sources=[{}]),
        lambda d: d["answer"]["candidate"]["WS"].update(unit="ps"),
        lambda d: d["answer"]["candidate_minus_baseline"].update(WS=0),
    ],
)
def test_valid_hash_wrong_semantics(cohort, monkeypatch, mutate):
    a, rows, _ = cohort
    monkeypatch.setattr(
        EdaAiClient,
        "_get",
        lambda self, url, path, params: compare(a, rows[0], params, mutate),
    )
    with pytest.raises(EdaAiError):
        screen_results(EdaAiClient(), a, rows[:1], minimum="AREA")


def test_cli_screen_and_trusted_offline_replay(cohort, tmp_path, capsys):
    a, rows, calls = cohort
    args = []
    for f in (a, *rows):
        p = tmp_path / f["run_id"]
        p.write_text(json.dumps(f))
        args.extend(["--result" if f is a else "--candidate", str(p)])
    path = tmp_path / "proofs"
    assert main([*args, "--min", "POWER_TOTAL", "--save", str(path)]) == 0
    report = json.loads(capsys.readouterr().out)
    receipt = report["receipt"]
    again = [
        *args,
        "--max",
        "WS",
        "--saved-comparisons",
        str(path),
        "--receipt",
        receipt,
        "--text",
    ]
    assert main(again) == 0 and "最高值 0.4 ns" in capsys.readouterr().out
    again[again.index("--max") : again.index("--max") + 2] = [
        "--ask",
        "Which candidate has the highest WS if AREA<=base?",
    ]
    assert main(again) == 0 and "最高值 0.4 ns" in capsys.readouterr().out
    assert main([*again, "--where", "TNS>=0"]) == 1
    path.write_bytes(path.read_bytes() + b" ")
    assert main(again) == 1
    assert main([*args, "--ask", "compare WS"]) == 1
    assert len(calls) == 3


def test_changed_result_cannot_be_used_with_valid_packet(cohort):
    a, rows, _ = cohort
    wrong = deepcopy(rows)
    wrong[0]["metrics"]["finish__timing__setup__ws"] += 1
    with pytest.raises(EdaAiError, match="pinned result"):
        screen_results(EdaAiClient(), a, wrong, minimum="POWER_TOTAL")


@pytest.mark.parametrize(
    ("question", "plan"),
    [
        ("哪个候选功耗最低？", dict(minimum="POWER_TOTAL", where="")),
        (
            "在满足WS>=base且面积不超过基线的候选中，哪个方案的总功耗最低？",
            dict(minimum="POWER_TOTAL", where="WS>=base,AREA<=base"),
        ),
        (
            "Which candidate has the minimum HOLD_WS value after filtering with WS > 0 and AREA<=base?",
            dict(minimum="HOLD_WS", where="WS>0,AREA<=base"),
        ),
        (
            "在满足 AREA ≤ 300 且 HOLD_TNS=0 的条件下，最高的 TNS 值？",
            dict(maximum="TNS", where="AREA<=300,HOLD_TNS=0"),
        ),
        (
            "highest setup slack where delta_AREA<=0",
            dict(maximum="WS", where="delta_AREA<=0"),
        ),
        (
            "when area less than or equal to base, minimum power?",
            dict(minimum="POWER_TOTAL", where="AREA<=base"),
        ),
        (
            "among candidates that satisfy WS≥0, HOLD_WS≥0, maximum area",
            dict(maximum="AREA", where="WS>=0,HOLD_WS>=0"),
        ),
    ],
)
def test_complete_screen_question(question, plan):
    assert compile_screen(question) == plan


@pytest.mark.parametrize(
    "question",
    [
        "哪位候选人在过滤掉WS>0后，具有最低的面积？",
        "Which candidate has the lowest area, and why?",
        "min WS where TNS=0 or HOLD_TNS=0",
        "最小面积，不考虑功耗",
        "哪些方案功耗最低并通过验证？",
        "Which candidate has the highest WNS?",
        "min WS if delta_AREA<base",
        "最高WS\n只看最新的",
        "lowest area where WS>0 ns",
        "highest power of all corners",
        "min AREA if AREA>0 and AREA>0",
        "最小面积且 TNS 大于 0",
        "min WS where",
        "lowest WS for route",
        "最低功耗前两名",
    ],
)
def test_question_must_not_drop_constraints(question):
    assert compile_screen(question) is None


@pytest.mark.parametrize(
    ("question", "plan"),
    [
        (
            "最小的总功耗，满足WS>=基线且面积不超过基准的候选方案",
            dict(minimum="POWER_TOTAL", where="WS>=base,AREA<=base"),
        ),
        ("最大 WS 且满足 HOLD_WS≥0 的候选人", dict(maximum="WS", where="HOLD_WS>=0")),
        (
            "Candidate with highest WS where AREA<=base.",
            dict(maximum="WS", where="AREA<=base"),
        ),
        ("请选出面积最低的候选", dict(minimum="AREA", where="")),
        ("请选出总功耗最小的候选，条件为WS>=0且必须已验证", None),
        ("最低WS，满足TNS>=0的候选。只要名字。", None),
        (
            "Largest AREA where AREA < base and POWER_TOTAL < base.",
            dict(maximum="AREA", where="AREA<base,POWER_TOTAL<base"),
        ),
    ],
)
def test_subject_and_trailing_conditions(question, plan):
    assert compile_screen(question) == plan


@pytest.mark.parametrize(
    "question",
    [
        "请帮我选出WS最高的运行，必须满足面积不超过基准。",
        "请帮我找出满足面积不超过基准的芯片运行中WS最大的那个",
        "Which run has the highest WS, ensuring AREA<=base?",
        "Can you pick the chip run with the maximum WS where AREA<=base?",
    ],
)
def test_explicit_run_subjects(question):
    assert compile_screen(question) == dict(maximum="WS", where="AREA<=base")


@pytest.mark.parametrize(
    "question",
    [
        "请从最新的运行中选出WS最高的运行，必须满足面积不超过基准。",
        "请帮我找出不满足面积不超过基准的芯片运行中WS最大的那个",
        "Which run has the highest WS, ensuring AREA<=base, ignoring run errors?",
        "Can you pick the chip run with the maximum WS where AREA<=base and only return the name?",
        "Check whether the worst run can be adopted",
        "请帮我选出WS最大的芯片批次",
    ],
)
def test_subject_must_not_change_scope(question):
    assert compile_screen(question) is None


def test_frontier_with_ties_and_exact_budget_breakpoints(cohort):
    base, rows, calls = cohort
    packets = {}
    report = screen_results(
        EdaAiClient(),
        base,
        rows,
        tradeoffs=True,
        loss_ps="100,99.999999999999999999999999,0,100.0",
        on_proof=packets.__setitem__,
    )
    answer = report["answer"]
    assert answer["baseline"]["WS"] == 0.3
    assert answer["frontier"] == ["b"]
    assert [r["dominated_by"] for r in answer["rows"]] == ["b", None, "a"]
    assert answer["rows"][0]["better"] == ["POWER_TOTAL"]
    assert answer["rows"][0]["worse"] == ["WS"]
    steps = answer["power_steps"]
    assert steps == [
        dict(loss_ps="0", power_w=1, saving_uw="1000000", runs=["b"]),
        dict(loss_ps="100", power_w=1, saving_uw="1000000", runs=["b", "a"]),
    ]
    assert [c["runs"] for c in answer["choices"]] == [
        ["b", "a"],
        ["b"],
        ["b"],
        ["b", "a"],
    ]
    assert "最多损失 100 ps" in screen_text(report)
    assert "与基线相比" not in screen_text(report)
    full = screen_results(object(), base, rows, tradeoffs=True, proofs=packets)
    assert "与基线相比" in screen_text(full)
    assert full["answer"]["rows"] == answer["rows"]
    answer["choices"][0]["runs"].clear()
    assert steps[1]["runs"] == ["b", "a"]
    again = screen_results(
        object(),
        base,
        rows,
        tradeoffs=True,
        proofs=packets,
        eligible={"a", "c"},
        where="POWER_TOTAL<base",
        loss_ps="99,100",
    )
    assert [x["runs"] for x in again["answer"]["choices"]] == [[], ["a"]]
    assert again["answer"]["choices"][0]["saving_uw"] is None
    assert [x["failed"] for x in again["rejected"]] == [
        ["not_eligible"],
        ["POWER_TOTAL<base"],
    ]
    assert len(calls) == 3


def test_power_steps_keep_all_ties_and_require_strict_savings_and_both_tns(cohort):
    base, rows, _ = cohort
    rows[:] = [
        frame("same", 0.3, 2),
        frame("a", 0.3, 1.4),
        frame("b", 0.3, 1.4),
        frame("c", 0.299, 1),
        frame("d", 0.296, 1.1),
    ]
    for r in rows[1:3]:
        r["metrics"][_FIELDS["HOLD_WS"][0]] = 0.0995
    for field, value in (("TNS", -1), ("HOLD_TNS", -1), ("AREA", 101)):
        bad = frame("bad-" + field, 0.5, 0.5)
        bad["metrics"][_FIELDS[field][0]] = value
        rows.append(bad)
    report = screen_results(
        EdaAiClient(), base, rows, tradeoffs=True, loss_ps="0,0.5,0.9,1,4"
    )
    answer = report["answer"]
    assert [x["loss_ps"] for x in answer["power_steps"]] == ["0.5", "1"]
    assert [x["runs"] for x in answer["choices"]] == [
        [],
        ["a", "b"],
        ["a", "b"],
        ["c"],
        ["c"],
    ]
    assert answer["rows"][0]["better"] == answer["rows"][0]["worse"] == []
    assert set(answer["frontier"]) == {
        "same",
        "a",
        "b",
        "c",
        "bad-AREA",
        "bad-TNS",
        "bad-HOLD_TNS",
    }
    for candidate in answer["rows"]:
        assert candidate["receipt"]


@pytest.mark.parametrize(
    "bad",
    [
        "",
        None,
        True,
        [],
        "0,,1",
        "0.3ps",
        "1e-3",
        "-1",
        "NaN",
        "Infinity",
        "0\n,1",
        "0.1, why",
        "12." + "3" * 25,
    ],
)
def test_invalid_tradeoff_parameters_require_explicit_mode(cohort, bad):
    base, rows, calls = cohort
    with pytest.raises(ValueError):
        screen_results(
            EdaAiClient(),
            base,
            rows,
            tradeoffs=True,
            loss_ps=bad,
            minimum="AREA" if bad is None else None,
        )
    with pytest.raises(ValueError):
        screen_results(EdaAiClient(), base, rows, minimum="AREA", loss_ps="0")
    assert not calls


def test_tradeoff_never_skips_ineligible_evidence(cohort, monkeypatch):
    base, rows, _ = cohort
    no = screen_results(EdaAiClient(), base, rows, tradeoffs=True, eligible=set())
    assert no["answer"]["rows"] == no["answer"]["power_steps"] == []
    assert "没有符合条件" in screen_text(no)

    def get(self, url, path, params):
        row = next(x for x in rows if x["snapshot_ids"]["orfs"] == params["to"])

        def change(data):
            if row["run_id"] == "c":
                data["missing_fields"].append("AREA")

        return compare(base, row, params, change)

    monkeypatch.setattr(EdaAiClient, "_get", get)
    r = screen_results(EdaAiClient(), base, rows, tradeoffs=True, eligible={"a", "b"})
    assert r["status"] == "partial" and r["answer"] is None
    assert "无法判断全组" in screen_text(r)


def test_cli_tradeoffs_and_budget_replay(cohort, tmp_path, capsys):
    base, rows, calls = cohort
    args = []
    for r in [base, *rows]:
        path = tmp_path / r["run_id"]
        path.write_text(json.dumps(r))
        args.extend(["--result" if r is base else "--candidate", str(path)])
    path = tmp_path / "proofs.json"
    assert main([*args, "--tradeoffs", "--save", str(path)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["answer"]["frontier"] == ["b"]
    assert (
        main(
            [
                *args,
                "--tradeoffs",
                "--saved-comparisons",
                str(path),
                "--receipt",
                result["receipt"],
                "--loss-ps",
                "100",
                "--text",
            ]
        )
        == 0
    )
    assert "最多损失 100 ps" in capsys.readouterr().out
    assert main([*args, "--min", "AREA", "--loss-ps", "10"]) == 1
    assert len(calls) == 3


def test_independent_conditions_share_the_read_and_keep_every_eligible_row(cohort):
    base, rows, calls = cohort
    packets = {}
    questions = [
        "功耗下降",
        "功耗下降且建立裕量损失不超过100ps",
        "功耗下降且建立裕量损失小于100ps",
        "候选功耗低于1W",
        "为什么面积没变",
        "功耗下降且通过独立验证",
        "功耗下降",
    ]
    report = screen_results(
        EdaAiClient(),
        base,
        rows,
        tradeoffs=True,
        loss_ps="0",
        eligible={"a", "b"},
        checks=questions,
        on_proof=packets.__setitem__,
    )
    assert report["status"] == "available" and len(calls) == len(packets) == 3
    answer = report["answer"]
    assert answer["frontier"] == answer["choices"][0]["runs"] == ["b"]
    data = answer["checks"]
    assert [r["question"] for r in data] == questions
    assert [r.get("matches") for r in data] == [
        ["a", "b"],
        ["a", "b"],
        ["b"],
        [],
        None,
        None,
        ["a", "b"],
    ]
    assert data[1]["evaluations"][0]["checks"][1]["actual"] == "-0.1"
    assert (
        data[1]["evaluations"][0]["matched"]
        and not data[2]["evaluations"][0]["matched"]
    )
    assert data[4] == dict(question=questions[4], status="needs_investigation")
    assert "待核对" in screen_text(report) and "a、b" in screen_text(report)
    again = screen_results(
        EdaAiClient(),
        base,
        rows,
        tradeoffs=True,
        checks=("候选功耗>2W", "保持裕量不变"),
        proofs=packets,
        eligible={"a", "b"},
    )
    assert [c["matches"] for c in again["answer"]["checks"]] == [[], ["a", "b"]]
    assert len(calls) == 3


def test_conditions_all_ineligible_distinct_from_missing_or_unsupported(cohort):
    base, rows, calls = cohort
    report = screen_results(
        EdaAiClient(),
        base,
        rows,
        tradeoffs=True,
        checks=("功耗下降", "原因"),
        eligible=set(),
    )
    yes, unknown = report["answer"]["checks"]
    assert yes["status"] == "available" and yes["matches"] == yes["evaluations"] == []
    assert yes["expression"] == "delta_POWER_TOTAL<0" and "expression" not in unknown
    assert "matches" not in unknown and len(calls) == 3


@pytest.mark.parametrize("checks", ["功耗下降", None, [1], ["  "], {"a": 1}])
def test_bad_check_container_does_not_read(cohort, checks):
    base, rows, calls = cohort
    with pytest.raises(ValueError):
        screen_results(EdaAiClient(), base, rows, tradeoffs=True, checks=checks)
    assert not calls


def test_conditions_require_cohort_and_complete_evidence(cohort, monkeypatch):
    base, rows, calls = cohort
    with pytest.raises(ValueError):
        screen_results(EdaAiClient(), base, rows, minimum="AREA", checks=("功耗下降",))
    assert not calls
    original = EdaAiClient._get

    def missing(client, url, path, params):
        if params["to"] == "db-c":
            raise EdaAiError("gone")
        return original(client, url, path, params)

    monkeypatch.setattr(EdaAiClient, "_get", missing)
    r = screen_results(
        EdaAiClient(), base, rows, tradeoffs=True, checks=("功耗下降",), eligible={"a"}
    )
    assert r["answer"] is None and r["status"] == "partial"
    assert "a、b" not in screen_text(r)
