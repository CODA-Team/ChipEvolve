"""Keep typed user requests separate from the host's approved templates."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from .inspections import _project
from .link_view import link_schema

_RULES = ("units", "tolerance", "tie_rule", "match_rules")


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _schema(task):
    if (
        not isinstance(task, dict)
        or set(task) != {"design", "question", "answer_schema", *_RULES}
        or any(
            not isinstance(task[k], str) or not task[k].strip()
            for k in ("design", "question", "tie_rule")
        )
        or any(
            not isinstance(task[k], dict) for k in ("units", "tolerance", "match_rules")
        )
    ):
        raise ValueError(
            "expected a complete design, question, answer schema and delivery rules"
        )
    outer = task["answer_schema"]
    if not isinstance(outer, dict) or not isinstance(outer.get("properties"), dict):
        raise ValueError("expected an answer object schema")
    schema = outer["properties"].get("answer")
    if not isinstance(schema, dict) or outer != dict(
        type="object", properties=dict(answer=schema), required=["answer"]
    ):
        raise ValueError("expected exactly one required answer")
    _canonical(task)
    return schema


def prepare(questions, certified):
    """Only a separate host checklist may supply the meanings of typed tasks."""
    if not isinstance(certified, dict) or "tasks" not in certified:
        if isinstance(questions, dict) or (
            isinstance(questions, list) and any(isinstance(q, dict) for q in questions)
        ):
            raise ValueError("typed questions require an approved tasks checklist")
        return questions, certified, None
    if "reports" in certified:
        raise ValueError("choose approved tasks or reports")
    templates = certified["tasks"]
    requests = [questions] if isinstance(questions, dict) else questions
    if not all(isinstance(rows, list) and rows for rows in (requests, templates)):
        raise ValueError("supply typed questions and a nonempty approved task list")
    text_design = certified.get("text_design")
    if "text_design" in certified and (
        not isinstance(text_design, str) or not text_design.strip()
    ):
        raise ValueError("expected a host-bound text design")
    if text_design and all(isinstance(q, str) for q in requests):
        # A bare question has no rules of its own. Do not complete a caller's
        # partial object or allow a mixed batch to bypass rule comparison.
        requests = [dict(question=q, design=text_design) for q in requests]
    else:
        for request in requests:
            _schema(request)
            if text_design and request["design"] != text_design:
                raise ValueError("task and host-bound text design differ")
    if len({r["design"] for r in requests}) != 1:
        raise ValueError("use a single design per run")
    reports = []
    for i, task in enumerate(templates, 1):
        schema = _schema(task)
        reports.append(dict(id=str(i), question=task["question"], answer_schema=schema))
    config = {k: v for k, v in certified.items() if k not in ("tasks", "text_design")}
    return (
        [r["question"] for r in requests],
        dict(config, reports=reports),
        (requests, templates),
    )


def _compatible(approved, requested):
    """A typed array may satisfy unconstrained elements. Never infer a missing field."""
    if not isinstance(approved, dict) or not isinstance(requested, dict):
        return _canonical(approved) == _canonical(requested)
    if approved.keys() != requested.keys():
        return False
    for k, v in approved.items():
        if (
            k == "items"
            and approved.get("type") == "array"
            and requested[k] == {}
            and isinstance(v, dict)
            and v.get("type")
        ):
            continue
        if not _compatible(v, requested[k]):
            return False
    return True


def bind(item, request, templates, match):
    item["request"] = deepcopy(request)
    if match is None:
        item["unmatched"] = ["question"]
        return False
    schema, plan, index = match
    if plan.get("task", "").endswith("_links"):
        try:
            schema = link_schema(plan, schema)
        except (KeyError, ValueError, TypeError):
            item["unmatched"] = ["answer_schema"]
            return False
    template = templates[index]
    if "answer_schema" not in request:
        # Only prepare() can construct this form. Leave unmatched items
        # untouched and record the exact contract used for a matched item.
        request = dict(template, **request)
        item["request"] = deepcopy(request)
        item["inherited_rules"] = True
    different = [k for k in _RULES if _canonical(request[k]) != _canonical(template[k])]
    requested = _schema(request)
    if not _compatible(schema, requested):
        different.append("answer_schema")
    if different:
        item["unmatched"] = different
        return False
    item["answer_schema"] = schema
    item["template"] = str(index + 1)
    if _canonical(schema) != _canonical(requested):
        item["typed_array"] = True
    return True


def task_outputs(sheet: dict, answers: dict[str, Any]) -> list[dict] | dict:
    """Shape one verified result per request. The caller owns answer provenance."""
    items = sheet["items"]
    if sheet.get("task_input") not in ("single", "batch") or not items:
        raise ValueError("expected a typed task sheet")
    if len(items) != len(answers) or set(answers) != {item["id"] for item in items}:
        raise ValueError("incomplete task answers")
    payloads = []
    for item in items:
        if not item.get("template") or "unmatched" in item:
            raise ValueError("unapproved task")
        answer = answers[item["id"]]
        try:
            value = _project(answer, item["answer_schema"])
        except KeyError as exc:
            raise ValueError("answer missing required field") from exc
        if _canonical(value) != _canonical(answer):
            raise ValueError("answer has unexpected fields")
        payloads.append(dict(answer=value))
    if sheet["task_input"] == "single":
        (only,) = payloads
        return only
    return payloads
