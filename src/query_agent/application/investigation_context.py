"""Bounded model views; durable evidence remains complete and expandable."""

from __future__ import annotations

import json
import re
from typing import cast

from query_agent.domain.evidence import Evidence, JsonValue
from query_agent.domain.investigation import OperationReceipt

SOURCE_METADATA = frozenset(
    (
        "artifact_id",
        "run_id",
        "attempt_id",
        "sha256",
        "logical_path",
        "category",
        "size_bytes",
        "stage",
        "format",
        "schema_version",
    )
)


def compact(value: JsonValue, *, depth: int = 0) -> JsonValue:
    """Keep explicit expansion markers; complete responses stay in state/evidence."""
    if isinstance(value, dict):
        if isinstance(value.get("artifact_id"), str) and isinstance(
            value.get("sha256"), str
        ):
            # An excerpt carries these identifiers too. Only deduplicate metadata;
            # preserve text, offsets, coverage and all other observation payloads.
            return {
                "source_ref": value["artifact_id"],
                **{
                    key: compact(item, depth=depth + 1)
                    for key, item in value.items()
                    if key not in SOURCE_METADATA
                },
            }
        if depth > 5:
            # Preserve observed scalar values at any nesting depth. A source
            # point's arrival/cell/pin must not disappear because it sits under
            # a fragment envelope; only nested detail is preview-limited.
            return {
                **{
                    key: item
                    for key, item in value.items()
                    if not isinstance(item, (dict, list))
                },
                "preview_omitted_nested_keys": [
                    key for key, item in value.items() if isinstance(item, (dict, list))
                ],
            }
        return {key: compact(item, depth=depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        if len(value) > 8:
            return {
                "items": [compact(item, depth=depth + 1) for item in value[:8]],
                "omitted_count": len(value) - 8,
                "preview_only": True,
                "original_item_count": len(value),
                "expand": (
                    "saved response contains every original item; "
                    "use evidence pagination"
                ),
            }
        return [compact(item, depth=depth + 1) for item in value]
    if isinstance(value, str) and len(value) > 3072:
        return {
            "text": value[:3072],
            "omitted_characters": len(value) - 3072,
            "preview_only": True,
            "expand": "fetch next original source excerpt",
        }
    return value


def collect_sources(value: JsonValue, catalog: dict[str, JsonValue]) -> None:
    if isinstance(value, dict):
        key = value.get("artifact_id")
        if isinstance(key, str) and isinstance(value.get("sha256"), str):
            metadata = {
                name: item for name, item in value.items() if name in SOURCE_METADATA
            }
            # A later excerpt may contain fewer metadata fields than its reference.
            catalog[key] = {
                **cast(dict[str, JsonValue], catalog.get(key, {})),
                **metadata,
            }
        for item in value.values():
            collect_sources(item, catalog)
    elif isinstance(value, list):
        for item in value:
            collect_sources(item, catalog)


def scalar_first(value: JsonValue) -> JsonValue:
    """Place observed scalars before verbose nested details in preview text."""
    if isinstance(value, dict):
        return {
            key: scalar_first(item)
            for key, item in sorted(
                value.items(), key=lambda pair: isinstance(pair[1], (dict, list))
            )
        }
    if isinstance(value, list):
        return [scalar_first(item) for item in value]
    return value


FACT_CATALOG = """Read /snapshots/{id}/facts on fixed scopes only. Supply arguments
as separate name/value strings. Prefer ONE read below, then answer with evidence IDs,
units, corner and limitations. Never invent facts or claim causality.
Metrics scope: task=metrics names=WS,WNS,TNS,HOLD_WS,HOLD_WNS,HOLD_TNS,AREA,POWER_TOTAL
(select only requested names; WS signed, WNS clipped at zero). Optional corner, scene.
Timing: task=critical check=setup|hold|both limit=1..10 per check (default setup, 1).
Use profile instead for peak reported slew/load. Both include endpoints,
slack, arrival, required and adjacent source_path cell/wire
increments. Optional endpoint,startpoint,group,corner. Stored sample only. No match
cannot establish absence. Never transfer path IDs across snapshots.
Physical: task=inventory, task=instance name=..., task=net name=... (limit on examples).
task=pair name=... with_instance=... compares bboxes and shared SIGNAL nets.
Metrics scope: task=summary timing={id} physical={id} combines these domains for
one run and database. Optional names and check. For comparisons start on baseline,
to={candidate id}, task=compare with names, or task=changes on physical snapshots.
Only use reported candidate-minus-baseline deltas. Missing fields remain unknown.
Full proof is saved. Read /evidence/{evidence_id}/page with pointer=/data/proof
and offset,max_characters when necessary. If insufficient, read a scoped summary,
constraints, timing-paths, objects or original excerpts for further diagnosis.
Analysis is a separate authorized action. Stop when the question is answered."""


def fact_question(question: str) -> bool:
    """Use the smaller catalog only for recognizable fact requests."""
    return bool(
        re.search(
            r"(?<![a-z0-9_])((?:hold_)?(?:wns|ws|tns)|area|power|slack|setup|hold|"
            r"fanout|instances?|nets?|macros?|inventory|critical|metrics?|ppa|worst|"
            r"paths?|slew|capacitance)(?![a-z0-9_])|"
            "面积|功耗|时序|路径|扇出|实例|指标|裕量|单元|网络|宏块|宏单元|电容",
            question,
            re.I,
        )
        and not re.search(
            r"why|caus|hypothes|diagnos|handoff|fail|fresh|rerun|constraint|"
            r"native|root cause|"
            "原因|根因|为什么|为何|分析|故障|失败|假设|重新|重跑|约束|交接|原生",
            question,
            re.I,
        )
    )


def fact_content(item: Evidence) -> dict[str, JsonValue] | None:
    value = item.content
    if isinstance(value, dict) and value.get("tool") == "engineering_facts":
        data = value.get("data")
        if isinstance(data, dict) and "proof" in data:
            return {
                key: data[key]
                for key in ("selectors", "receipt", "answer", "missing_fields")
            }
    return None


def evidence_view(item: Evidence, limit: int) -> dict[str, JsonValue]:
    facts = fact_content(item)
    content = item.content
    if facts is not None:
        content = facts
    elif not isinstance(content, dict) or "original_evidence_id" not in content:
        content = compact(content)
    else:
        # Explicit saved-evidence pages must not be truncated a second time.
        limit = max(limit, len(json.dumps(content, ensure_ascii=False)))
    text = json.dumps(scalar_first(content), ensure_ascii=False)
    return {
        "evidence_id": item.evidence_id,
        "scope": cast(JsonValue, item.scope.model_dump(mode="json")),
        "status": item.status,
        "reason": item.reason,
        "locator": cast(JsonValue, item.locator.model_dump(mode="json")),
        "preview_truncated": has_omissions(content) or len(text) > limit,
        "expand": "/evidence/" + item.evidence_id + "/page",
        "content": content
        if len(text) <= limit
        else {
            "preview": text[:limit],
            "preview_truncated": True,
            "total_characters": len(text),
            "expand": "/evidence/" + item.evidence_id + "/page",
            "arguments": {"offset": "0", "max_characters": "6000"},
            "complete": False,
        },
    }


def has_omissions(value: JsonValue) -> bool:
    if isinstance(value, dict):
        if value.get("preview_only") or value.get("preview_omitted_nested_keys"):
            return True
        return any(has_omissions(item) for item in value.values())
    if isinstance(value, list):
        return any(has_omissions(item) for item in value)
    return False


def operation_views(items: list[OperationReceipt]) -> list[dict[str, JsonValue]]:
    return [
        {
            "operation_id": item.operation_id,
            "kind": item.kind,
            "path": item.request.get("path"),
            "status": item.status,
            "evidence_id": item.evidence_id,
            "run_id": item.run_id,
            "error": item.error,
        }
        for item in items
    ]
