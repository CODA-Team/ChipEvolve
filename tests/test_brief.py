"""Binding and selection regressions, including negative and reordered requests."""

import hashlib
import json

import pytest

from eda_ai_client import EdaAiClient, StageSession, compile_inspection
from eda_ai_client.facts import selectors
from eda_ai_client.facts_cli import main
from eda_ai_client.measurements import measurement_domains, origin_domains
from eda_ai_client.reports import compile_report

STAGES = {"place": "a", "cts": "b", "global_route": "c"}


def parse(text):
    return compile_inspection(text, STAGES, current="cts", baseline="place")


@pytest.mark.parametrize(
    "text,name,terms,end",
    [
        ("布局 时所有时钟周期都小于 3.25 ns 吗？", "a", "max_period_ns<3.25", None),
        ("Are all clock periods at least 2 ns at cts?", "b", "min_period_ns>=2", None),
        ("所有时钟周期等于1纳秒吗？", "b", "min_period_ns=1,max_period_ns=1", None),
        (
            "Does cts have both virtual and non-virtual clocks?",
            "b",
            "physical_clock_count>0,virtual_clock_count>0",
            None,
        ),
        (
            "Does place have non-negative slack in the min paths?",
            "a",
            "min_slack_ns>=0",
            None,
        ),
        (
            "Is worst max slack below -0.12 ns at place?",
            "a",
            "max_slack_ns<-0.12",
            None,
        ),
        (
            "cts 宏包围盒总面积是否超过核心区面积的8.5%？",
            "b",
            "macro_area_percent>8.5",
            None,
        ),
        (
            "Is cts worst min slack strictly worse than at global_route?",
            "c",
            "delta_min_slack_ns<0",
            "b",
        ),
        (
            "从布局到全局布线，宏数与实例数是否均没有减少？",
            "a",
            "delta_macro_count>=0,delta_instance_count>=0",
            "c",
        ),
    ],
)
def test_stage_limits(text, name, terms, end):
    q = dict(task="measure", snapshot=name, measures=terms)
    if end:
        q["to"] = end
    assert parse(text) == q


@pytest.mark.parametrize(
    "text",
    [
        "Is cts worst min slack strictly worse than at cts?",
        "Is cts worst min slack better than at place? Explain why",
        "Is unknown worst max slack no worse than at cts?",
        "布局 cts 是否存在虚拟时钟和非虚拟时钟？",
        "place 时所有时钟周期都大于 5 ps 吗？",
        "place 所有时钟周期都小于 3 吗？",
        "Only some clock periods below 3 ns at cts?",
        "place 时钟列表，排除虚拟时钟",
        "全局布线 核心区和宏面积并重新布线",
        "place core utilization",
        "在place保存的max报告中找裕量最低的一条，把起点、终点和原因一起给我",
        "从布局到全局布线，宏数或实例数是否没有增加",
        "列出 place 和 cts 的宏、网络和实例数，以及前者减后者的网络和实例数量变化。",
        "place stage brief, generate missing paths",
        "global_route stage brief excluding reset",
        "cts 设计规模、时钟表、时钟表",
    ],
)
def test_refuse_ambiguity(text):
    assert parse(text) is None


def test_sections_and_range():
    assert parse("查一下布局 时钟列表、规模统计") == dict(
        snapshot="a", task="stage_facts", sections="clocks,inventory"
    )
    assert parse("时钟表")["snapshot"] == "b"
    assert parse(
        "请列出 cts 和 place 的实例、网络和宏数，及后者减前者的实例和网数量变化。"
    ) == dict(task="inventory_history", snapshot="b", to="a")
    assert (
        parse("在 cts 保存的 min 报告中选出裕量最小的路径，给出终点、裕量、起点")[
            "sections"
        ]
        == "min"
    )
    assert (
        parse("在布局时一共有多少网络与实例？实例按标准单元与宏统计")["sections"]
        == "inventory"
    )
    assert parse("区域实例与宏名单 [0,0,1,1] 微米")["task"] == "region_macros"
    assert parse("区域实例与宏名单 [0,0,1,0] 微米") is None
    terms = "delta_max_slack_ns>=0,macro_area_percent<8.5"
    assert measurement_domains(terms) == {"physical", "timing"}
    assert origin_domains(terms) == {"timing"}
    assert origin_domains("delta_net_count>=-2,min_period_ns>2") == {"physical"}
    for s in ("max,max", "min,", "max,setup", "", []):
        with pytest.raises(ValueError):
            selectors("stage_facts", dict(sections=s))
    for m in (
        "delta_min_slack_ns>=0",
        "physical_clock_count=-1",
        "min_period_ns,macro_count>0",
        "max_period_ns=nan",
    ):
        with pytest.raises(ValueError):
            selectors("measure", dict(measures=m))


def test_host_schema_cannot_supply_missing_scope():
    schema = dict(type="object", properties={"clocks": dict(type="array")})
    assert compile_report("List all clocks", STAGES, schema) is None
    for text in (
        "List clocks at missing",
        "For unknown report clocks",
        "List all clocks sorted by period",
        "List clocks at cts, then optimize power",
    ):
        assert compile_report(text, STAGES, schema, current="cts") is None
    assert (
        compile_report("List clocks at place", STAGES, schema, current="cts")[
            "snapshot"
        ]
        == "a"
    )


def test_brief_offline(monkeypatch, capsys, tmp_path):
    calls = []

    def get(self, base, path, params):
        calls.append(path)
        scope = dict(snapshot_id="a", stage="place")
        data = dict(
            version=1,
            scope=scope,
            snapshot_id="a",
            selectors=dict(task="stage_facts", sections="inventory"),
            answer=dict(
                macro_count=8, instance_count=80, standard_cell_count=72, net_count=5
            ),
            missing_fields=[],
            proof=dict(inventory=dict(snapshot=scope)),
        )
        h = hashlib.sha256(
            json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return dict(
            tool="engineering_facts",
            contract_version="0.2",
            scope=scope,
            status="available",
            missing=[],
            data=dict(data, receipt=h),
            evidence=[{"sha256": h}],
        )

    monkeypatch.setattr(EdaAiClient, "_get", get)
    session = StageSession(EdaAiClient(), STAGES)
    result = session.brief("place", fields="macro_count")
    assert result["answer"] == {"macro_count": 8}
    receipt = result["receipt"]
    assert (
        session.select_brief(receipt, fields="clocks")["status"]
        == "needs_investigation"
    )
    schema = dict(type="object", properties={"instance_count": dict(type="integer")})
    assert session.select_brief(receipt, schema=schema)["answer"] == {
        "instance_count": 80
    }
    for args in (
        dict(fields="max,max"),
        dict(fields="instance_count", schema=schema),
        dict(fields="invalid"),
    ):
        with pytest.raises(ValueError):
            session.brief("place", **args)
    f = tmp_path / "receipt.json"
    assert (
        main(
            [
                "--stage",
                "place=a",
                "--brief",
                "place",
                "--fields",
                "macro_count",
                "--save",
                str(f),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["receipt"] == receipt
    assert (
        main(
            [
                "--stage",
                "place=a",
                "--replay",
                str(f),
                "--receipt",
                receipt,
                "--fields",
                "net_count",
                "--answer-only",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"answer": {"net_count": 5}}
    assert len(calls) == 2


def test_one_rule_across_runs(monkeypatch, capsys, tmp_path):
    from eda_ai_client import EdaAiError, scan_runs

    calls = []

    class Bound:
        def __init__(self, run):
            self.run = run

        def inspect(self, plan):
            assert plan == dict(
                task="measure",
                snapshot="place",
                measures="delta_max_slack_ns>=0",
                to="global_route",
            )
            return dict(
                status="partial" if self.run == "partial" else "available",
                receipt=self.run,
                answer={}
                if self.run == "partial"
                else dict(all_match=self.run == "good"),
            )

        def proof(self, receipt):
            return {"receipt": receipt}

    def resolve(client, run, stages):
        assert stages == ["place", "global_route"]
        calls.append(run)
        if run == "bad":
            raise EdaAiError("unbound")
        return Bound(run)

    monkeypatch.setattr(StageSession, "from_run", staticmethod(resolve))
    question = "Is global_route worst max slack no worse than at place?"
    for runs, text in [
        (["a", "a"], question),
        (["bad"], "place 时钟表"),
        (["one"], "recompute setup"),
    ]:
        with pytest.raises(ValueError):
            scan_runs(EdaAiClient(), runs, text, exceptions_only=True)
    assert not calls
    f = tmp_path / "proofs.json"
    assert (
        main(
            [
                "--run",
                "good",
                "--run",
                "bad",
                "--run",
                "failed",
                "--run",
                "partial",
                "--ask",
                question,
                "--exceptions-only",
                "--save",
                str(f),
            ]
        )
        == 2
    )
    report = json.loads(capsys.readouterr().out)
    assert calls == ["good", "bad", "failed", "partial"]
    assert report["matched"] == report["unmatched"] == 1
    assert report["unavailable"] == 2 and report["status"] == "partial"
    assert [row["run_id"] for row in report["results"]] == calls[1:]
    assert set(json.loads(f.read_bytes())) == {"good", "failed", "partial"}
