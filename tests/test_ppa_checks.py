"""Final PPA predicates through the existing result SDK, with real receipts."""

import json
from copy import deepcopy
from decimal import Decimal

import pytest

from eda_ai_client import EdaAiClient, EdaAiError, FactSession
from eda_ai_client.facts_cli import main

from .test_screen import compare, frame


def install(monkeypatch, paired=True, mutate=None):
    left = frame("ref", 0.040, 0.002232)
    right = frame("new", 0.039, 0.002227)
    calls = []

    def get(self, url, path, params):
        calls.append(params)

        def edit(data):
            names = params["names"].split(",")
            a = data["answer"]
            a["interpretation"] = "observed, no causal attribution"
            for k in ("baseline", "candidate", "candidate_minus_baseline"):
                a[k] = {n: a[k][n] for n in names}
            if not paired:
                data["answer"] = a["baseline"]
                data["proof"] = {n: data["proof"]["baseline." + n] for n in names}
            if mutate:
                mutate(data)

        return compare(left, right, params, edit)

    monkeypatch.setattr(EdaAiClient, "_get", get)
    return FactSession.from_results(
        EdaAiClient(), left, right if paired else None
    ), calls


@pytest.mark.parametrize(
    "question, expected",
    [
        ("WS > 40 ps", False),
        ("建立裕量≥40皮秒", True),
        ("保持裕量大于建立裕量吗？", True),
        ("Is total power below 2.232 mW?", False),
        ("功耗不超过2232微瓦", True),
        ("Is hold WS greater than setup WS?", True),
        ("Do setup and hold both have positive signed slack?", True),
        ("Does reported power exceed 2232 microwatts?", False),
        (
            "Is the area at least 101 square microns AND the setup slack below 1 ns?",
            False,
        ),
        ("面积至少101平方微米或者总功耗低于2.3毫瓦", True),
        ("WS>=0 且 HOLD_WS>0 且 TNS=0 且 HOLD_TNS=0", True),
        ("功耗 < 2232.000000000000000000000001 μW", True),
        ("总功耗=0.002232 W", True),
    ],
)
def test_single(monkeypatch, question, expected):
    s, calls = install(monkeypatch, False)
    entry = s.ask(question)
    assert len(calls) == 1 and calls[0]["task"] == "metrics"
    assert entry["answer"]["matched"] is expected
    assert entry["answer"]["snapshot_ids"] == ["db-ref"]
    assert "receipt" not in entry and entry["status"] == "available"
    receipt = entry["source_receipt"]
    raw = s.proof(receipt)
    assert s.ask_many([question], saved={receipt: raw})["results"][question] == entry
    assert len(calls) == 1 and s.replay(raw, receipt=receipt)["task"] == "metrics"


@pytest.mark.parametrize(
    "question, expected",
    [
        ("功耗至少降了 5 微瓦，而且 setup 裕量损失不超过 2 皮秒吗？", True),
        ("功耗下降超过5微瓦", False),
        ("总功耗下降至少 5 µW 且保持裕量不变", True),
        ("Did total power decrease by more than 5 microwatts?", False),
        ("Did the candidate reduce area and also improve signed setup slack?", False),
        ("Was the setup margin reduced by more than 0.001 ns?", False),
        ("Did either the area or the power increase?", False),
        ("Is total power unchanged?", False),
        ("建立裕量损失不超过1ps", True),
        ("建立裕量损失低于1ps", False),
        ("保持裕量不变差且总功耗下降", True),
        ("candidate power < 2.230 mW and delta_WS >= -1 ps", True),
        ("候选的功耗低于2.23mW且候选的面积不超过100平方微米", True),
        ("功耗和面积是否都下降了？", False),
        ("面积<基线或者总功耗 < 基线", True),
        ("delta_POWER_TOTAL < -5uW", False),
        ("delta_POWER_TOTAL <= -5uW", True),
        ("delta_WS < -0.999999999999999999999999 ps", True),
    ],
)
def test_comparison(monkeypatch, question, expected):
    s, calls = install(monkeypatch)
    result = s.ask(question)
    assert result["task"] == "ppa_check" and result["answer"]["matched"] is expected
    assert result["answer"]["snapshot_ids"] == ["db-ref", "db-new"]
    assert len(calls) == 1 and calls[0]["to"] == "db-new"


def test_merge_read_derive_independently_recheck_saved_receipt(monkeypatch):
    s, calls = install(monkeypatch)
    first = "功耗下降至少 5 µW"
    second = "功耗下降超过 5 µW"
    queries = [first, second, "delta_WS>=-1ps", "compare WS", "为什么降功耗", first]
    batch = s.ask_many(queries)
    assert len(calls) == len(batch["proofs"]) == 1
    answers = batch["results"]
    assert (
        answers[first]["answer"]["matched"] and not answers[second]["answer"]["matched"]
    )
    assert answers["为什么降功耗"]["status"] == "needs_investigation"
    assert answers["compare WS"]["task"] == "compare"
    (detail,) = answers[first]["answer"]["checks"]
    assert Decimal(detail["actual"]) == Decimal("-0.000005")
    answers[first]["answer"]["measurements"]["candidate"]["POWER_TOTAL"]["value"] = 1
    again = s.ask_many([first, "面积下降"], saved=batch["proofs"])
    assert again["results"][first]["answer"]["matched"]
    assert "answer" not in again["results"]["面积下降"]
    changed = deepcopy(batch["proofs"])
    next(iter(changed.values()))["data"]["answer"]["baseline"]["WS"]["value"] = 0
    with pytest.raises(EdaAiError):
        s.ask_many([first], saved=changed)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "question",
    [
        "功耗<0.5",
        "功耗 < 5 MW",
        "总功耗 < 1 ns",
        "WS > 0 μW",
        "WS > 1 ms",
        "总功耗下降超过0微瓦",
        "建立裕量损失不超过-1ps",
        "功耗变化量>基线",
        "delta_WS>0 or HOLD_WS<0 and WS>0",
        "WS>=0 or",
        "WS≥0 且功耗很低",
        "功耗<3mW 且采用它",
        "面积下降且独立验证通过",
        "总功耗下降至少5微瓦，为什么",
        "功耗下降至少5微瓦且在所有角通过",
        "候选的功耗下降 5%",
        "reduce area",
        "increase power by at least 1 mW",
        "功耗下降\n换工艺",
        "总功耗增加是布局造成的吗？",
        "Is layout area below 700 square microns?",
        "芯片面积<700平方微米",
        "最差路径的裕量>0",
        "WNS > 0",
        "setup 过了吗？",
        "功耗高于WS",
        "hold WS > 0 and hold WS > 0",
        "功耗 < NaN W",
        "功耗 = inf W",
        "delta_WS > 0 ps and delta_AREA > 0 um^2 or delta_TNS < 0 ns",
        "power < 0.01 W but only with a propagated clock",
        "candidate WS >= 0 at tt",
        "WS<1ns " + "or WS<1ns " * 80,
    ],
)
@pytest.mark.parametrize("paired", [False, True])
def test_no_io_when_incomplete_or_unbound(monkeypatch, question, paired):
    s, calls = install(monkeypatch, paired)
    assert s.ask(question)["status"] == "needs_investigation"
    assert (
        s.ask_many([question])["results"][question]["status"] == "needs_investigation"
    )
    assert not calls


def test_pair_no_invented_subject_or_role(monkeypatch):
    s, calls = install(monkeypatch)
    assert s.ask("WS>=0")["status"] == "needs_investigation"
    assert (
        FactSession(EdaAiClient(), {"metrics": "s", "candidate.metrics": "s"}).ask(
            "功耗下降"
        )["status"]
        == "needs_investigation"
    )
    assert not calls


@pytest.mark.parametrize(
    "defect",
    [
        "unit",
        "corner",
        "raw",
        "opposite",
        "delta",
        "scope",
        "condition",
        "no_sources",
        "malformed",
        "snapshot",
    ],
)
def test_invalid_packet_even_with_matching_digest(monkeypatch, defect):
    def edit(d):
        proof = d["proof"]["candidate.POWER_TOTAL"]
        value = d["answer"]["candidate"]["POWER_TOTAL"]
        if defect == "unit":
            value["unit"] = "mW"
        if defect == "corner":
            value["corner"] = "ss"
        if defect == "raw":
            proof["raw_value"] = 10
        if defect == "opposite":
            proof["snapshot"] = d["scope"]
        if defect == "delta":
            d["answer"]["candidate_minus_baseline"]["POWER_TOTAL"] = 0
        if defect == "scope":
            proof["snapshot"]["run_id"] = "wrong"
        if defect == "condition":
            proof["evaluation_conditions"]["condition_id"] = "other"
        if defect == "no_sources":
            proof["sources"] = []
        if defect == "malformed":
            value["value"] = True
        if defect == "snapshot":
            proof["snapshot"]["stage"] = "place"

    s, _ = install(monkeypatch, mutate=edit)
    with pytest.raises(EdaAiError):
        s.ask("功耗下降")


def test_partial_has_no_verdict(monkeypatch):
    def edit(d):
        d["missing_fields"] = ["candidate.POWER_TOTAL"]

    s, _ = install(monkeypatch, mutate=edit)
    q = "功耗下降"
    for row in (s.ask(q), s.ask_many([q])["results"][q]):
        assert row["status"] == "partial" and "answer" not in row


def test_cli_saves_original_measurement_packet(monkeypatch, tmp_path, capsys):
    install(monkeypatch, False)
    path = tmp_path / "read.json"
    assert (
        main(["--bind", "metrics=db-ref", "--ask", "WS>=40ps", "--save", str(path)])
        == 0
    )
    row = json.loads(capsys.readouterr().out)
    saved = json.loads(path.read_text())
    assert row["source_receipt"] == saved["data"]["receipt"]
    assert (
        row["answer"]["matched"] is True
        and saved["data"]["selectors"]["task"] == "metrics"
    )


@pytest.mark.parametrize(
    "q,expected",
    [
        ("功耗比基线低吗", True),
        ("面积比基线更小吗", False),
        ("建立裕量比基线多吗", False),
        ("Is power lower than the baseline?", True),
        ("Is hold WS higher than baseline?", False),
    ],
)
def test_relative_words(monkeypatch, q, expected):
    session, _ = install(monkeypatch)
    assert session.ask(q)["answer"]["matched"] is expected


@pytest.mark.parametrize(
    "q",
    [
        "面积比基线更小才采用",
        "建立裕量比基线多 5%",
        "建立裕量损失小于 0 ps",
        "功耗比基线低且面积<700um^2",
    ],
)
def test_incomplete_relative_never_reads(monkeypatch, q):
    session, calls = install(monkeypatch)
    assert session.ask(q)["status"] == "needs_investigation"
    assert not calls


def test_mismatched_declared_unit(monkeypatch):
    def edit(d):
        for entry in d["proof"].values():
            entry["evaluation_conditions"]["units"] = {"power": "mW"}

    session, _ = install(monkeypatch, mutate=edit)
    with pytest.raises(EdaAiError):
        session.ask("功耗下降")


def test_no_change_of_binding_after_construction(monkeypatch):
    install(monkeypatch, False)
    original = frame("ref", 0.04, 0.002232)
    s = FactSession.from_results(EdaAiClient(), original)
    original["metrics"]["finish__power__total"] = 0.5
    assert s.ask("power < 3 mW")["answer"]["matched"]
    for bad in (
        original,
        dict(original, metrics=None),
        dict(original, condition_id="wrong"),
    ):
        with pytest.raises(EdaAiError):
            FactSession.from_results(EdaAiClient(), bad).ask("power < 3 mW")


@pytest.mark.parametrize(
    "question, expected",
    [
        ("候选方案的总功耗小于2.3mW且保持裕量至少101 ps", False),
        ("候选面积小于101平方微米且建立裕量小于40ps", True),
        ("Is the candidate WS below 40 ps and power < 2.23 mW?", True),
        ("候选建立裕量小于0或功耗>2.23mW", False),
    ],
)
def test_explicit_common_candidate(monkeypatch, question, expected):
    s, _ = install(monkeypatch)
    assert s.ask(question)["answer"]["matched"] is expected


@pytest.mark.parametrize(
    "question",
    [
        "面积下降且建立裕量至少39 ps",
        "WS > 0 and candidate power > 1 mW",
        "候选面积<101平方微米且基线保持裕量>0",
        "候选面积<101平方微米且在其他角功耗更低",
        "候选功耗<3 mW且采用",
    ],
)
def test_do_not_infer_roles_or_drop_qualifiers(monkeypatch, question):
    s, calls = install(monkeypatch)
    assert s.ask(question)["status"] == "needs_investigation"
    assert not calls


def test_pin_explicit_conditions_independently_of_ids(monkeypatch):
    install(monkeypatch, False)
    f = frame("ref", 0.04, 0.002232)
    f["conditions"] = dict(
        corner="typical", condition_id=f["condition_id"], objective_id=f["objective_id"]
    )
    session = FactSession.from_results(EdaAiClient(), f)
    f["conditions"]["corner"] = "another"
    assert session.ask("WS>=0")["answer"]["matched"]
    with pytest.raises(EdaAiError):
        FactSession.from_results(EdaAiClient(), f).ask("WS>=0")


@pytest.mark.parametrize(
    "question, expected",
    [
        (
            "Is the candidate run's total power higher than the baseline run's total power?",
            False,
        ),
        ("Is the candidate's setup slack no greater than baseline setup slack?", True),
        ("候选运行的功耗比基线方案低", True),
        ("候选方案的功耗是否小于基准的总功耗？", True),
        ("候选保持松弛量是否高于候选建立松弛值", True),
        ("候选方案的建立时间裕量大于候选方案的保持裕量", False),
        ("候选功耗要小于2.23毫瓦且单元实例面积不能大于基线方案", True),
        (
            "Both total power and cell area for the candidate run are lower than the baseline run.",
            False,
        ),
        (
            "Is either total power or area of the candidate lower than the baseline?",
            True,
        ),
        ("候选单元面积或功耗是否低于基准运行？", True),
        ("候选运行的总功耗和单元面积都比基线运行低。", False),
        ("候选运行的保持松弛量不恶化", True),
        ("The candidate's setup slack no worse than baseline", False),
        ("候选方案相比基线方案至少节省5微瓦的总功耗。", True),
        (
            "Does the candidate run save more than 5 microwatts of power compared to baseline?",
            False,
        ),
        (
            "Did the candidate achieve a cell area reduction of at least 1 square micron compared with the baseline?",
            False,
        ),
        ("候选减基线的建立裕量大于-2皮秒", True),
        ("candidate minus baseline total power < -5uW", False),
    ],
)
def test_measurement_roles(monkeypatch, question, expected):
    s, _ = install(monkeypatch)
    row = s.ask(question)
    assert row["answer"]["matched"] is expected


@pytest.mark.parametrize(
    "question",
    [
        "候选运行单元面积比基准功耗小",
        "候选保持裕量低于基准运行的建立裕量",
        "Is the candidate setup slack lower than the baseline hold slack?",
        "Is the candidate run's power less than 2.25 mW compared to the baseline?",
        "Is the candidate power lower than the baseline run in the latest runs?",
        "Is the candidate hold slack greater than setup slack for every run?",
        "Does the candidate run save at least 5 microwatts of power compared to the baseline and pass at ff?",
        "Did candidate save at least 1 ps of setup slack compared to the baseline?",
        "Did candidate save at least 5 MW of power compared to the baseline?",
        "候选减去基线的功耗低于基准运行",
        "基线减去候选的功耗小于1微瓦",
        "候选减去基线的功耗小于1微瓦且建立裕量大于0",
        "candidate minus baseline power < 0 and WS > 0",
        "候选方案的总功耗要下降",
        "候选候选功耗<1mW",
        "Is both area or power lower than baseline?",
        "Either area and power are lower than baseline",
        "候选运行的面积或功耗都比基线低",
        "候选运行的面积和功耗比基线低且直接采用",
        "候选运行的总功耗和单元面积都比基线运行低且通过独立验证",
        "候选运行的总功耗和单元面积都比基线运行低，除了时序",
        "候选方案的建立时间高于基准",
        "候选的最差路径的hold slack大于基准",
        "Is die area or cell area lower than baseline?",
        "candidate WS > 0 and hold slack no worse than last run",
    ],
)
def test_role_and_qualifier_conflicts(monkeypatch, question):
    session, calls = install(monkeypatch)
    assert session.ask(question)["status"] == "needs_investigation"
    assert not calls


@pytest.mark.parametrize(
    "question, reference",
    [
        ("降功耗至少 5 微瓦了吗？", "delta_POWER_TOTAL<=-5uW"),
        ("降低功耗超过 5 微瓦？", "delta_POWER_TOTAL<-5uW"),
        ("候选方案相对于基准方案至少节省了6微瓦的总功率", "delta_POWER_TOTAL<=-6uW"),
        ("候选的总功耗至少比基线低4微瓦", "delta_POWER_TOTAL<=-4uW"),
        ("候选建立裕量比基准方案高超过1ps", "delta_WS>1ps"),
        ("候选设计减去基准方案的总功率是否大于15微瓦？", "delta_POWER_TOTAL>15uW"),
        (
            "Is the candidate's power more than baseline by over 4 microwatts?",
            "delta_POWER_TOTAL>4uW",
        ),
        (
            "Is the candidate's area smaller than baseline by at least 1 square micron?",
            "delta_AREA<=-1um^2",
        ),
        (
            "Is the total power reduction from baseline at least 5 µW?",
            "delta_POWER_TOTAL<=-5uW",
        ),
        (
            "Is the candidate hold slack at least 1 ps better than the baseline?",
            "delta_HOLD_WS>=1ps",
        ),
        (
            "Is the candidate power more than 5 uW better than baseline?",
            "delta_POWER_TOTAL<-5uW",
        ),
        (
            "Does the candidate save at least 5 microwatts of total power relative to baseline?",
            "delta_POWER_TOTAL<=-5uW",
        ),
        (
            "Is the setup slack loss relative to baseline less than or equal to 1 ps and the hold slack no worse?",
            "delta_WS>=-1ps and delta_HOLD_WS>=0",
        ),
        (
            "Is the candidate run meeting setup slack loss relative to baseline of 0.5 ps or less and hold slack no worse than baseline?",
            "delta_WS>=-0.5ps and delta_HOLD_WS>=0",
        ),
        (
            "候选运行的建立松弛损失相对于基线不超过1皮秒，且保持松弛不恶化",
            "delta_WS>=-1ps and delta_HOLD_WS>=0",
        ),
        ("候选保持松弛大于候选设置松弛", "candidate HOLD_WS>WS"),
        ("两项时序裕量都没变差吗？", "delta_WS>=0 and delta_HOLD_WS>=0"),
        (
            "建立时间和保持时间松弛值是否都不比基线运行更差？",
            "delta_WS>=0 and delta_HOLD_WS>=0",
        ),
        (
            "Is setup and hold slack each no worse than baseline?",
            "delta_WS>=0 and delta_HOLD_WS>=0",
        ),
        (
            "Is the total power and cell area both lower than the baseline?",
            "delta_POWER_TOTAL<0 and delta_AREA<0",
        ),
        (
            "Does the candidate hold slack of at least 101 ps?",
            "candidate HOLD_WS>=101ps",
        ),
        (
            "Does the candidate's total power meet the threshold of less than 2.25 mW when comparing the two runs under the same scope and conditions?",
            "candidate POWER_TOTAL<2.25mW",
        ),
    ],
)
def test_paired_terms_retain_boundaries_and_exact_deltas(
    monkeypatch, question, reference
):
    s, calls = install(monkeypatch)
    batch = s.ask_many([question, reference])
    first = batch["results"][question]
    assert first["task"] == "ppa_check" and first["status"] == "available"
    assert first["answer"] == batch["results"][reference]["answer"]
    assert s.ask_many([question], saved=batch["proofs"])["results"][question] == first
    assert len(calls) == 1


@pytest.mark.parametrize(
    "question",
    [
        "降功耗至少5微瓦",
        "降功耗至少 5 微瓦后采用",
        "两项时序裕量都没变差而且所有角达标吗",
        "保持时间和建立时间都不比基线差",
        "候选方案相对于基准方案至少节省了5微瓦的总功率且在ff角通过",
        "候选方案减去基准方案的总功率是否大于15毫秒",
        "基线相对于候选至少节省5微瓦的功耗",
        "候选的功耗比基线多至少-1微瓦",
        "候选功耗比基准低超过0微瓦",
        "候选建立松弛损失相对于基线保持松弛不超过1ps",
        "候选设置的松弛量比基线高且修复了所有路径",
        "候选方案单元面积<400 UM^2",
        "Candidate power better than baseline by 7 percent",
        "Is the candidate hold slack at least 1 ps better than the baseline in the latest run?",
        "Does the candidate save more than 1 MW of power relative to baseline?",
        "Is the candidate power 5 uW better than the baseline?",
        "Is the setup slack loss relative to baseline at least 1 ps?",
        "Is the setup slack loss relative to baseline of 1 ps or less and hold slack better than last time?",
        "Is the setup and hold slack each no worse than baseline at all corners?",
        "Is either setup and hold slack no worse than baseline?",
        "Is setup or hold slack both no worse than baseline?",
        "Is total power and area both lower than the baseline if timing passes?",
        "Is the candidate power below 2.2mW under the same operating conditions and measurement scope and should we adopt it?",
        "Is the candidate's power below 2.2mW for both runs under the same operating conditions and measurement scope?",
    ],
)
def test_paired_limits_do_not_drop_other_intent(monkeypatch, question):
    s, calls = install(monkeypatch)
    assert s.ask(question)["status"] == "needs_investigation"
    assert not calls


@pytest.mark.parametrize(
    "text, ref",
    [
        ("候选方案的总功耗至少比基线降低了5微瓦吗", "delta_POWER_TOTAL<=-5uW"),
        ("候选的建立裕量相对于基线的损失是否不超过1皮秒", "delta_WS>=-1ps"),
        ("候选方案的保持裕量是否比基准提升了超过0.1皮秒", "delta_HOLD_WS>0.1ps"),
        (
            "候选功耗是否比基线低，或者建立裕量是否比基线高",
            "delta_POWER_TOTAL<0 or delta_WS>0",
        ),
        (
            "候选方案的建立和保持裕量是否都大于39皮秒",
            "candidate WS>39ps and candidate HOLD_WS>39ps",
        ),
        (
            "候选方案的建立和保持裕量是否都大于38皮秒",
            "candidate WS>38ps and candidate HOLD_WS>38ps",
        ),
        ("候选方案的保持裕量是否至少为100皮秒", "candidate HOLD_WS>=100ps"),
        ("候选减基准的总功耗差值是否小于负5微瓦", "delta_POWER_TOTAL<-5uW"),
        (
            "Does the candidate solution's setup margin loss relative to baseline not exceed 1 picosecond?",
            "delta_WS>=-1ps",
        ),
        (
            "Does the candidate solution's setup margin improve by more than 1 ps compared to baseline?",
            "delta_WS>1ps",
        ),
        (
            "Does the candidate solution's setup and hold margins not decrease compared to the baseline?",
            "delta_WS>=0 and delta_HOLD_WS>=0",
        ),
        (
            "Is the candidate's power less than 3 mW and its area smaller than 100 square micrometers?",
            "candidate POWER_TOTAL<3mW and candidate AREA<100um^2",
        ),
        (
            "Does the candidate solution have a setup margin of at least 39 ps?",
            "candidate WS>=39ps",
        ),
        (
            "Does the candidate solution have both power and area no greater than the baseline?",
            "delta_POWER_TOTAL<=0 and delta_AREA<=0",
        ),
    ],
)
def test_role_reordering_keeps_reference(monkeypatch, text, ref):
    session, _ = install(monkeypatch)
    assert session.ask(text)["answer"] == session.ask(ref)["answer"]


@pytest.mark.parametrize(
    "text",
    [
        "候选方案的建立和保持裕量是否都大于1微瓦",
        "候选的建立和保持裕量是否都大于1皮秒，或者在ff角达标",
        "候选功耗和保持裕量是否都大于0",
        "候选方案的建立和保持裕量是否都大于0，结果可以采用吗",
        "候选的建立裕量相对基线保持裕量的损失不超过1ps",
        "建立裕量和保持裕量是否都大于0皮秒",
        "候选减基线的功耗差值小于负-5微瓦",
        "候选方案的功耗相对基线提升了至少5微瓦",
        "候选方案的功耗比基线提升了超过5微瓦",
        "Is the candidate power less than 3 mW compared with the baseline?",
        "Does the candidate solution's setup slack not decrease by at least 1 ps?",
        "Does the candidate have both area or power no greater than the baseline?",
        "Does the candidate solution's hold margin improve by more than 1 ps compared to the previous iteration?",
        "Does the candidate solution's setup margin loss relative to the baseline not exceed 1 ps in all modes?",
        "Is power lower than the baseline and its area smaller than 100 square microns?",
    ],
)
def test_reordering_does_not_relax_scope(monkeypatch, text):
    session, calls = install(monkeypatch)
    assert session.ask(text)["status"] == "needs_investigation"
    assert not calls


@pytest.mark.parametrize(
    "paired,q,expression",
    [
        (
            True,
            "功耗下降至少5微瓦且建立裕量损失不超过2ps",
            "delta_POWER_TOTAL<=-5uW and delta_WS>=-2ps",
        ),
        (
            True,
            "候选保持裕量大于建立裕量或总功耗不变",
            "candidate HOLD_WS>WS or delta_POWER_TOTAL=0",
        ),
        (True, "候选单元面积小于100平方微米", "candidate AREA<100um^2"),
        (
            True,
            "候选总功耗大于12345678901234567890W",
            "candidate POWER_TOTAL>12345678901234567890W",
        ),
        (False, "总功耗不超过2.233毫瓦", "POWER_TOTAL<=2233uW"),
        (
            False,
            "建立裕量>0.000000000000000000000001ps",
            "WS>0.000000000000000000000001ps",
        ),
    ],
)
def test_reuse_exact_expression_offline(monkeypatch, paired, q, expression):
    s, calls = install(monkeypatch, paired)
    first = s.ask_many([q])
    row = first["results"][q]
    assert row["answer"]["expression"] == expression
    repeat = s.ask_many([expression], saved=first["proofs"])
    assert row == repeat["results"][expression]
    assert len(calls) == 1


def test_no_expression_when_expanded_roles_would_be_too_long(monkeypatch):
    s, _ = install(monkeypatch)
    q = "候选" + "且".join(
        "功耗下降至少" + str(i) * 20 + "." + str(i) * 24 + "微瓦" for i in range(1, 9)
    )
    answer = s.ask(q)["answer"]
    assert len(answer["checks"]) == 8 and answer["expression"] is None
