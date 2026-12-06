"""Provenance: read models and lineage over the runtime's durable state.

Applications may not open the kernel's database (G5), so this is how they see
evidence at all.  Everything here is a **read**; the runtime remains the only
writer, which is what keeps a stored QoR number trustworthy.

Two things this layer is for:

* **Answering questions about runs** without applications learning the schema.
  A run's stored view is a nested document; an app that wants "the metrics of
  the last successful attempt" should not have to walk it by hand, and should
  not be tempted to query the tables directly when that gets awkward.

* **Lineage.**  A metric without a traceable source is an assertion.  For every
  metric this module can name the artifact it was read from, the attempt that
  produced it, and the run that owns the attempt -- which is the chain a reader
  needs in order to check the number themselves.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from openroad_platform_contracts import RuntimeStatus
from openroad_platform_runtime import RuntimeStore

#: How many runs a list query returns when the caller does not say.
DEFAULT_RUN_LIMIT = 50

#: The absolute ceiling, so one caller cannot pull the whole history into
#: memory by passing a large number.
MAX_RUN_LIMIT = 500


@dataclass(frozen=True)
class MetricProvenance:
    """One metric and the chain that justifies it."""

    name: str
    value: Any
    unit: str | None
    parser_id: str | None
    parser_version: str | None
    run_id: str
    attempt_id: str
    artifact_id: str | None
    artifact_kind: str | None
    artifact_sha256: str | None
    artifact_size_bytes: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "value": self.value, "unit": self.unit,
            "parser": {"id": self.parser_id, "version": self.parser_version},
            "run_id": self.run_id, "attempt_id": self.attempt_id,
            "artifact": (
                {"artifact_id": self.artifact_id, "kind": self.artifact_kind,
                 "sha256": self.artifact_sha256,
                 "size_bytes": self.artifact_size_bytes}
                if self.artifact_id is not None else None
            ),
            "complete": self.artifact_id is not None,
        }


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    task_id: str
    status: str
    project_id: str
    design_id: str
    design_revision_id: str | None
    experiment_id: str | None
    input_manifest_sha256: str | None
    plugin_id: str | None
    created_at: str
    started_at: str | None
    ended_at: str | None
    terminal_reason: str | None
    attempts: int
    artifacts: int
    metrics: int
    labels: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result = {
            "run_id": self.run_id, "task_id": self.task_id,
            "status": self.status, "project_id": self.project_id,
            "design_id": self.design_id, "plugin_id": self.plugin_id,
            "created_at": self.created_at, "started_at": self.started_at,
            "ended_at": self.ended_at, "terminal_reason": self.terminal_reason,
            "counts": {"attempts": self.attempts, "artifacts": self.artifacts,
                       "metrics": self.metrics},
            "labels": dict(self.labels),
        }
        for name in ("design_revision_id", "experiment_id", "input_manifest_sha256"):
            value = getattr(self, name)
            if value is not None:
                result[name] = value
        return result


@dataclass
class ArtifactGraph:
    """A bounded graph of runs, attempts and artifacts.

    Nodes are typed and edges are named, so a renderer does not have to infer
    the relationship from the shape of an id.
    """

    nodes: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"nodes": self.nodes, "edges": self.edges}

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for node in self.nodes:
            result[node["kind"]] = result.get(node["kind"], 0) + 1
        return result


class EvidenceIndex:
    """Read-only views over one runtime store."""

    def __init__(self, store: RuntimeStore):
        self.store = store

    def runs(
        self, *, project_id: str | None = None, design_id: str | None = None,
        plugin_id: str | None = None, status: str | None = None,
        run_type: str | None = None, analysis_of_run_id: str | None = None,
        owner_run_ids: set[str] | None = None,
        limit: int = DEFAULT_RUN_LIMIT, offset: int = 0,
    ) -> list[RunSummary]:
        """Filter and page in SQLite before expanding the selected summaries."""
        if not 1 <= limit <= MAX_RUN_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_RUN_LIMIT}")
        if offset < 0:
            raise ValueError("offset must not be negative")
        where, parameters = self._run_where(project_id=project_id, design_id=design_id,
            plugin_id=plugin_id, status=status, run_type=run_type,
            analysis_of_run_id=analysis_of_run_id, owner_run_ids=owner_run_ids)
        with self.store._read_lock:
            rows = self.store._reader.execute(
                "SELECT r.*,"
                " (SELECT COUNT(*) FROM runtime_attempts a JOIN runtime_stage_runs s"
                " ON s.stage_run_id=a.stage_run_id WHERE s.run_id=r.run_id) attempts,"
                " (SELECT COUNT(*) FROM runtime_artifacts v JOIN runtime_attempts a"
                " ON a.attempt_id=v.attempt_id JOIN runtime_stage_runs s"
                " ON s.stage_run_id=a.stage_run_id WHERE s.run_id=r.run_id) artifacts,"
                " (SELECT COUNT(*) FROM runtime_metrics v JOIN runtime_attempts a"
                " ON a.attempt_id=v.attempt_id JOIN runtime_stage_runs s"
                " ON s.stage_run_id=a.stage_run_id WHERE s.run_id=r.run_id) metrics"
                " FROM runtime_runs r" + where + " ORDER BY created_at DESC,run_id DESC LIMIT ? OFFSET ?",
                [*parameters, limit, offset],
            ).fetchall()
        summaries: list[RunSummary] = []
        for row in rows:
            task = json.loads(row['task_spec_json'])
            summaries.append(RunSummary(
                **{key: row[key] for key in ('run_id', 'task_id', 'status', 'created_at',
                   'started_at', 'ended_at', 'terminal_reason', 'attempts', 'artifacts', 'metrics')},
                **{key: task.get(key) for key in ('project_id', 'design_id', 'plugin_id',
                   'design_revision_id', 'experiment_id', 'input_manifest_sha256')},
                labels=task.get('labels', {}),
            ))
        return summaries

    @staticmethod
    def _run_where(*, project_id=None, design_id=None, plugin_id=None, status=None,
                   run_type=None, analysis_of_run_id=None, owner_run_ids=None):
        clauses, parameters = [], []
        if status:
            clauses.append('status=?')
            parameters.append(RuntimeStatus(status).value)
        for key, value in (('project_id', project_id), ('design_id', design_id),
                             ('plugin_id', plugin_id), ('labels.run_type', run_type),
                             ('labels.analysis_of_run_id', analysis_of_run_id)):
            if value:
                clauses.append(f"json_extract(task_spec_json,'$.{key}')=?")
                parameters.append(value)
        if owner_run_ids is not None:
            clauses.append('run_id IN (SELECT value FROM json_each(?))')
            parameters.append(json.dumps(sorted(owner_run_ids)))
        return (' WHERE ' + ' AND '.join(clauses) if clauses else ''), parameters

    def count_runs(self, **filters: Any) -> int:
        """Count all matching runs without the presentation page limit."""
        where, parameters = self._run_where(**filters)
        with self.store._read_lock:
            return self.store._reader.execute(
                'SELECT COUNT(*) FROM runtime_runs' + where, parameters).fetchone()[0]

    def run_detail(self, run_id: str) -> dict[str, Any]:
        return self.store.describe_run(run_id)

    def metrics(self, run_id: str, *, complete_only: bool = False
                ) -> list[MetricProvenance]:
        """Every metric of a run, each tied to the artifact it came from.

        A metric whose source artifact cannot be resolved is still returned,
        with ``complete`` False.  Dropping it silently would hide the fact that
        something unsourced is in the store; the flag makes it visible.
        """
        rows: list[MetricProvenance] = []
        for attempt, artifact_index in self._attempts_of(run_id):
            for metric in self.store.list_metrics(attempt.attempt_id):
                artifact = artifact_index.get(metric.source_artifact_id or "")
                entry = MetricProvenance(
                    name=metric.name, value=metric.value, unit=metric.unit,
                    parser_id=metric.parser_id,
                    parser_version=metric.parser_version,
                    run_id=run_id, attempt_id=attempt.attempt_id,
                    artifact_id=artifact["artifact_id"] if artifact else None,
                    artifact_kind=artifact["kind"] if artifact else None,
                    artifact_sha256=artifact["sha256"] if artifact else None,
                    artifact_size_bytes=artifact["size_bytes"] if artifact else None,
                )
                if complete_only and not entry.artifact_id:
                    continue
                rows.append(entry)
        return rows

    def _attempts_of(self, run_id: str):
        view = self.store.describe_run(run_id)
        for stage in view["stages"]:
            for attempt_view in stage["attempts"]:
                index = {a["artifact_id"]: a for a in attempt_view["artifacts"]}
                attempts = [
                    a for a in self.store.list_attempts(stage["stage_run_id"])
                    if a.attempt_id == attempt_view["attempt_id"]
                ]
                yield attempts[0], index

    def artifacts(self, run_id: str) -> list[dict[str, Any]]:
        """Every registered artifact of a run, flattened, with its attempt."""
        out: list[dict[str, Any]] = []
        view = self.store.describe_run(run_id)
        for stage in view["stages"]:
            for attempt in stage["attempts"]:
                for artifact in attempt["artifacts"]:
                    out.append({
                        **artifact,
                        "run_id": run_id,
                        "stage_key": stage["stage_key"],
                        "attempt_id": attempt["attempt_id"],
                    })
        return out

    def find_artifact(self, run_id: str, artifact_id: str) -> dict[str, Any] | None:
        return next(
            (a for a in self.artifacts(run_id) if a["artifact_id"] == artifact_id),
            None,
        )

    def timeline(
        self, run_id: str, *, after_event_id: str | None = None, limit: int | None = None
    ) -> list[dict[str, Any]]:
        """The run's events in order -- what happened, produced by whom."""
        if limit is not None and not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        events = self.store.list_events(run_id)
        if after_event_id is not None:
            for i, event in enumerate(events):
                if event.event_id == after_event_id:
                    events = events[i + 1 :]
                    break
            else:
                raise ValueError(f"unknown after_event_id: {after_event_id}")
        return [
            {"event_id": e.event_id, "event_type": e.event_type, "occurred_at": e.occurred_at,
             "producer": e.producer, "payload": e.payload,
             "stage_run_id": e.stage_run_id, "attempt_id": e.attempt_id}
            for e in events[:limit]
        ]

    def artifact_graph(self, run_ids: Iterable[str]) -> ArtifactGraph:
        """Runs, stages, attempts and artifacts, with named edges.

        Bounded by the caller's ``run_ids``: this is a view for a reader, not a
        crawl of the whole store.
        """
        graph = ArtifactGraph()
        for run_id in run_ids:
            view = self.store.describe_run(run_id)
            graph.nodes.append({
                "id": f"run:{run_id}", "kind": "run",
                "label": view["task_id"], "status": view["status"],
            })
            for stage in view["stages"]:
                stage_node = f"stage:{stage['stage_run_id']}"
                graph.nodes.append({
                    "id": stage_node, "kind": "stage",
                    "label": stage["stage_key"], "status": stage["status"],
                    "plugin_id": stage["plugin_id"],
                    "plugin_version": stage["plugin_version"],
                })
                graph.edges.append({
                    "from": f"run:{run_id}", "to": stage_node,
                    "kind": "has_stage",
                })
                for attempt in stage["attempts"]:
                    attempt_node = f"attempt:{attempt['attempt_id']}"
                    graph.nodes.append({
                        "id": attempt_node, "kind": "attempt",
                        "label": f"attempt {attempt['attempt_number']}",
                        "status": attempt["status"],
                        "worker_id": attempt["worker_id"],
                    })
                    graph.edges.append({
                        "from": stage_node, "to": attempt_node,
                        "kind": "has_attempt",
                    })
                    for artifact in attempt["artifacts"]:
                        artifact_node = f"artifact:{artifact['artifact_id']}"
                        graph.nodes.append({
                            "id": artifact_node, "kind": "artifact",
                            "label": artifact["store_key"],
                            "artifact_kind": artifact["kind"],
                            "sha256": artifact["sha256"],
                            "size_bytes": artifact["size_bytes"],
                        })
                        graph.edges.append({
                            "from": attempt_node, "to": artifact_node,
                            "kind": "produced",
                        })
                        for metric in attempt["metrics"]:
                            if metric.get("source_artifact_id") != artifact["artifact_id"]:
                                continue
                            graph.edges.append({
                                "from": artifact_node,
                                "to": f"metric:{attempt['attempt_id']}:{metric['name']}",
                                "kind": "sources",
                            })
                    for metric in attempt["metrics"]:
                        metric_node = (f"metric:{attempt['attempt_id']}:"
                                       f"{metric['name']}")
                        graph.nodes.append({
                            "id": metric_node, "kind": "metric",
                            "label": metric["name"], "value": metric["value"],
                            "unit": metric.get("unit"),
                            "sourced": metric.get("source_artifact_id") is not None,
                        })
                        graph.edges.append({
                            "from": attempt_node, "to": metric_node,
                            "kind": "measured",
                        })
        return graph


def unsourced_metrics(index: EvidenceIndex, run_id: str) -> list[MetricProvenance]:
    """Metrics in a run that cannot be traced to an artifact.

    This is the query a reviewer runs.  An unsourced metric is not necessarily
    wrong, but it is not evidence either, and it should be visible rather than
    buried.
    """
    return [m for m in index.metrics(run_id) if not m.artifact_id]
