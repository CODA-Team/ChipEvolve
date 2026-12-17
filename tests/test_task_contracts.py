"""Exercise the same full input object at host approval, intake and delivery."""

from copy import deepcopy

import pytest

from eda_ai_client import read_sheet, task_outputs

from .test_sheet import NEAR, SHAPE, Client, saved


def task(design="chip"):
    return dict(
        design=design,
        question=NEAR,
        answer_schema=dict(
            type="object", properties=dict(answer=deepcopy(SHAPE)), required=["answer"]
        ),
        units=dict(geometry="um"),
        tolerance=dict(distance=1),
        tie_rule="by name",
        match_rules=dict(case_sensitive=True),
    )


CONFIG = dict(stages=["place"], tasks=[task("source")])
ANSWER = dict(instances=[dict(distance_um=0.5)])


def test_typed_read_and_ordered_delivery():
    c = Client()
    query = dict(task(), question=NEAR.replace("A[2]", "top/B[0]"))
    sheet = read_sheet(c, "r", query, certified=CONFIG)
    assert sheet["task_input"] == "single"
    assert c.reads[0][1]["name"] == "top/B[0]"
    assert sheet["items"][0]["template"] == "1"
    assert sheet["results"]["1"]["answer"] == ANSWER
    assert task_outputs(sheet, {"1": ANSWER}) == dict(answer=ANSWER)
    batch = read_sheet(c, "r", [query, query], certified=CONFIG)
    assert batch["task_input"] == "batch" and len(c.reads) == 2
    again = read_sheet(
        None, "r", [query, query], certified=CONFIG, offline=True, **saved(batch)
    )
    other = dict(instances=[])
    assert task_outputs(again, {"2": other, "1": ANSWER}) == [
        dict(answer=ANSWER),
        dict(answer=other),
    ]
    query["question"] = "other"
    assert again["items"] == batch["items"] and batch["items"][0]["request"] != query
    with pytest.raises(ValueError, match="incomplete"):
        task_outputs(batch, {"1": ANSWER})


@pytest.mark.parametrize(
    "bad",
    [
        {},
        dict(instances=[dict(distance_um=True)]),
        dict(instances=[{}]),
        dict(ANSWER, note="extra"),
        dict(instances=[dict(distance_um=float("nan"))]),
    ],
)
def test_bad_values_never_exported(bad):
    sheet = read_sheet(Client(), "r", task(), certified=CONFIG)
    with pytest.raises(ValueError):
        task_outputs(sheet, {"1": bad})


@pytest.mark.parametrize(
    "key,change",
    [
        ("units", dict(geometry="mm")),
        ("tolerance", dict(distance=True)),
        ("tie_rule", "by size"),
        ("match_rules", dict(case_sensitive=1)),
        ("question", NEAR + " Include macros."),
    ],
)
def test_unmatched_does_not_read_or_deliver(key, change):
    c = Client()
    req = dict(task(), **{key: change})
    sheet = read_sheet(c, "r", req, certified=CONFIG)
    assert not c.lookups and not c.reads
    assert sheet["items"][0]["unmatched"] == [key]
    assert sheet["results"]["1"]["status"] == "needs_investigation"
    with pytest.raises(ValueError, match="unapproved"):
        task_outputs(sheet, {"1": ANSWER})


def test_only_unconstrained_items_allow_a_stricter_template():
    req = task()
    array = req["answer_schema"]["properties"]["answer"]["properties"]["instances"]
    array["items"] = {}
    sheet = read_sheet(Client(), "r", [req], certified=CONFIG)
    assert sheet["items"][0]["typed_array"]
    assert task_outputs(sheet, {"1": ANSWER}) == [dict(answer=ANSWER)]
    with pytest.raises(ValueError):
        task_outputs(sheet, {"1": dict(instances=["untagged"])})
    array["items"] = dict(type="integer")
    refused = read_sheet(None, "r", req, certified=CONFIG)
    assert refused["items"][0]["unmatched"] == ["answer_schema"]


def test_a_run_must_match_one_requested_design():
    c = Client()
    with pytest.raises(ValueError, match="single design"):
        read_sheet(c, "r", [task(), task("Chip")], certified=CONFIG)
    assert not c.lookups
    with pytest.raises(ValueError, match="design differ"):
        read_sheet(c, "r", task("other"), certified=CONFIG)
    assert c.lookups == ["place"] and not c.reads


def test_ambiguous_contract_cannot_be_selected_by_caller_rules():
    config = dict(CONFIG, tasks=[task(), dict(task(), units={})])
    sheet = read_sheet(None, "r", task(), certified=config)
    assert sheet["items"][0]["unmatched"] == ["question"]


@pytest.mark.parametrize(
    "data,certified",
    [
        (task(), None),
        ([task()], None),
        (task(), dict(stages=["place"], reports=[])),
        (task(), dict(CONFIG, reports=[])),
        (task(), dict(CONFIG, tasks=[])),
        (None, CONFIG),
        ([], CONFIG),
        ([NEAR], CONFIG),
        (dict(task(), tasks=[task()]), CONFIG),
        (dict(task(), answer_schema={}), CONFIG),
        (dict(task(), tolerance=dict(distance=float("inf"))), CONFIG),
        (
            dict(task(), answer_schema=dict(task()["answer_schema"], required=[])),
            CONFIG,
        ),
        ({k: v for k, v in task().items() if k != "units"}, CONFIG),
        (task(), dict(CONFIG, tasks=[dict(task(), design="")])),
    ],
)
def test_no_implicit_approval_or_partial_input(data, certified):
    with pytest.raises(ValueError):
        read_sheet(None, "r", data, certified=certified)


def test_pack_equivalent_examples_without_choosing_between_conflicting_rules():
    from eda_ai_client import compile_checklist

    first = task("source")
    second = dict(task(), question=NEAR.replace("A[2]", "top/B[1]"))
    compiled = compile_checklist([first, second], stages=["place"])
    assert compiled["tasks"] == [first]
    first["units"].clear()
    assert compiled["tasks"] == CONFIG["tasks"]
    sheet = read_sheet(Client(), "r", second, certified=compiled)
    assert sheet["summary"]["completed"] == 1
    with pytest.raises(ValueError, match="conflicting"):
        compile_checklist([first, second], stages=["place"])


@pytest.mark.parametrize(
    "bad", [[], [None], [dict(task(), question="why?")], [dict(task(), units=None)]]
)
def test_no_unknowns_in_reviewed_examples(bad):
    from eda_ai_client import compile_checklist

    with pytest.raises(ValueError):
        compile_checklist(bad, stages=["place"])


def test_empty_items_in_a_link_contract_keep_the_verified_name_type():
    from eda_ai_client import compile_checklist

    example = task()
    example["question"] = (
        "For A and B, report first three shared signal net names sorted."
    )
    example["answer_schema"]["properties"]["answer"] = dict(
        type="object",
        properties=dict(first_three_shared_nets=dict(type="array", items={})),
    )
    cfg = compile_checklist([example], stages=["place"], current="place")
    c = Client()
    c.fail.add("a")
    sheet = read_sheet(c, "r", example, certified=cfg)
    assert sheet["items"][0]["typed_array"]
    assert sheet["items"][0]["request"] == example
    names = dict(first_three_shared_nets=["X", "Y"])
    assert task_outputs(sheet, {"1": names}) == dict(answer=names)
    with pytest.raises(ValueError):
        task_outputs(sheet, {"1": dict(first_three_shared_nets=[True])})


def test_text_questions_inherit_only_after_unique_matching():
    from eda_ai_client import compile_checklist

    source = task("source")
    config = compile_checklist([source], stages=["place"], text_design="chip")
    query = NEAR.replace("A[2]", "top/B[0]")
    c = Client()
    batch = read_sheet(c, "r", [query, query], certified=config)
    assert batch["task_input"] == "batch"
    assert len(c.reads) == 1 and c.reads[0][1]["name"] == "top/B[0]"
    assert all(
        item["inherited_rules"] and item["request"] == dict(task(), question=query)
        for item in batch["items"]
    )
    replay = read_sheet(
        None, "r", [query, query], certified=config, offline=True, **saved(batch)
    )
    assert replay["items"] == batch["items"] and replay["results"] == batch["results"]
    assert task_outputs(replay, {"1": ANSWER, "2": ANSWER}) == [dict(answer=ANSWER)] * 2
    config["tasks"][0]["units"].clear()
    assert batch["items"][0]["request"]["units"] == {"geometry": "um"}


def test_no_inferred_approval_for_incomplete_or_different_requests():
    config = dict(CONFIG, text_design="chip")
    c = Client()
    for value in (
        [NEAR, task()],
        [dict(design="chip", question=NEAR)],
        [" "],
        [task("other")],
    ):
        with pytest.raises(ValueError):
            read_sheet(c, "r", value, certified=config)
    for value, approved in (
        ([NEAR + " Also explain why."], config),
        ([NEAR], dict(config, tasks=[task(), dict(task(), units={})])),
        ([dict(task(), units={})], config),
    ):
        x = read_sheet(c, "r", value, certified=approved)
        assert x["results"]["1"]["status"] == "needs_investigation"
        assert "inherited_rules" not in x["items"][0]
        with pytest.raises(ValueError):
            task_outputs(x, {"1": ANSWER})
    assert not c.lookups and not c.reads


def test_text_question_requires_matching_registered_design_even_if_first_is_unknown():
    c = Client()
    with pytest.raises(ValueError, match="design differ"):
        read_sheet(c, "r", ["other", NEAR], certified=dict(CONFIG, text_design="wrong"))
    assert c.lookups == ["place"] and not c.reads
    config = dict(CONFIG, text_design="chip")
    sheet = read_sheet(c, "r", ["other", NEAR], certified=config)
    assert sheet["summary"]["completed"] == 1
    assert sheet["items"][0]["request"] == dict(design="chip", question="other")
    assert sheet["items"][1]["request"] == task()
    with pytest.raises(ValueError):
        task_outputs(sheet, {"1": ANSWER, "2": ANSWER})


@pytest.mark.parametrize("invalid", [False, "", " ", 42, {}])
def test_invalid_text_design(invalid):
    from eda_ai_client import compile_checklist

    with pytest.raises(ValueError):
        compile_checklist([task()], stages=["place"], text_design=invalid)
    with pytest.raises(ValueError):
        read_sheet(Client(), "r", [NEAR], certified=dict(CONFIG, text_design=invalid))
