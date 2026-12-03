"""Specialist owners retain independent boundaries and shared 6-arg signatures."""

import inspect

from chip_evolve.workflow import dpl, eco, flow, goal


def test_specialist_adapters_expose_uniform_six_argument_signatures():
    for adapter in (flow.run_flow, dpl.run_dpl, goal.run_goal, eco.run_eco):
        assert list(inspect.signature(adapter).parameters) == [
            "deployment",
            "request",
            "experiment",
            "source",
            "objective",
            "context",
        ]


def test_specialist_owners_do_not_import_each_other():
    from tests.test_result_metric_boundaries import root_import_graph

    graph = root_import_graph()
    specialists = {"flow", "dpl", "goal", "eco"}
    for name in specialists:
        others = specialists - {name}
        assert not (graph[name] & (others | {"professional", "commands"}))
