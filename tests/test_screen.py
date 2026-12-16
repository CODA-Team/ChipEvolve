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
        scope=scope,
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
