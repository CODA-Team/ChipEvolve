"""Follow-ups on one trusted path packet. No client, HTTP or job journal."""

from __future__ import annotations

import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from .client import EdaAiError
from .facts import selectors, verify_facts
from .path_questions import compile_path_question
from .path_view import field_schema, project_trace, sections_for, validate_row

_IDENTITY = ("design_id", "revision_id", "run_id")
_SCOPE = (("snapshot", "timing"), ("via", "via_timing"), ("to", "to_timing"))


def _binding(data):
    """Match every ordered stage to its original and (if any) directed evidence."""
    q = data["selectors"]
    root = data["scope"]
    answer = data["answer"]
    proof = data["proof"]
    if root["snapshot_id"] != data["snapshot_id"]:
        raise ValueError
    if not all(isinstance(root[k], str) and root[k] for k in _IDENTITY):
        raise ValueError
    if not all(answer[k] == q[k] for k in ("check", "startpoint", "endpoint")):
        raise ValueError
    ids = [(data["snapshot_id"], q.get("timing"))] + [
        (q[key], q.get(extra)) for key, extra in _SCOPE[1:] if key in q
    ]
    rows = answer["stages"]
    if not isinstance(rows, list) or len(rows) != len(ids):
        raise ValueError
    sections = q.get("sections", "timing").split(",")
    names = []
    for (sid, extra), row in zip(ids, rows):
        validate_row(row, sections)
        stage = row["stage"]
        if (
            not isinstance(stage, str)
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*", stage)
            or stage in names
        ):
            raise ValueError
        names.append(stage)
        expected = {k: root[k] for k in _IDENTITY}
        expected.update(stage=stage, snapshot_id=sid)
        original = proof[stage + ".original"]["snapshot"]
        if any(original[k] != v for k, v in expected.items()) or (
            len(names) == 1 and original != root
        ):
            raise ValueError
        if row["source"] != ("directed" if extra else "stored"):
            raise ValueError
        if "pins" in sections:
            pins = row["data_pin_names"]
            if (
                not isinstance(pins, list)
                or len(pins) < 2
                or not all(isinstance(name, str) and name for name in pins)
                or (pins[0], pins[-1]) != (q["startpoint"], q["endpoint"])
            ):
                raise ValueError
        if extra:
            expected["snapshot_id"] = extra
            if any(
                proof[stage + ".analysis"]["snapshot"][k] != v
                for k, v in expected.items()
            ):
                raise ValueError
        traces = [
            entry
            for label, entry in proof.items()
            if label.startswith(stage + "." + q["check"] + ".")
        ]
        if len(traces) != 1 or any(
            traces[0]["snapshot"][k] != v for k, v in expected.items()
        ):
            raise ValueError
        if "footprint" in sections:
            if (
                proof[stage + ".footprint"]["snapshot"] != original
                or proof[stage + ".mapping"]["snapshot"] != traces[0]["snapshot"]
            ):
                raise ValueError
    all_ids = [key for pair in ids for key in pair if key is not None]
    if len(set(all_ids)) != len(all_ids):
        raise ValueError
    if len(rows) > 1 and (
        len({(r["group"], r["corner"]) for r in rows}) != 1
        or answer["slack_change_ns"] != rows[-1]["slack_ns"] - rows[0]["slack_ns"]
    ):
        raise ValueError
    return tuple(names)


class StoredPath:
    """Verify once and project any number of narrower questions from the same observation."""

    def __init__(self, packet: dict[str, Any], *, receipt: str):
        try:
            packet = deepcopy(packet)
            data = packet["data"]
            query = dict(data["selectors"])
            if (
                not isinstance(receipt, str)
                or not receipt
                or query.pop("task") != "path_trace"
            ):
                raise ValueError
            normalized = selectors("path_trace", query)
            verify_facts(packet, data["snapshot_id"], normalized, receipt=receipt)
            if any(
                not isinstance(reason, str) or not reason
                for reason in packet["missing"]
            ):
                raise ValueError
            if packet["status"] == "partial" and data["answer"]:
                raise ValueError
            self._stages = _binding(data) if packet["status"] == "available" else ()
        except (
            KeyError,
            TypeError,
            ValueError,
            IndexError,
            AttributeError,
            OverflowError,
        ) as exc:
            raise EdaAiError(
                "invalid saved path trace or inconsistent stage evidence"
            ) from exc
        self._receipt = receipt
        self._packet = packet

    @property
    def stages(self) -> tuple[str, ...]:
        return self._stages

    def ask(self, question: str, *, at: str | None = None) -> dict[str, Any]:
        """Recognize complete field requests. Never infer causation or refresh data."""
        if not self._stages:
            return self.select()
        fields = compile_path_question(question, count=len(self._stages), at=at)
        if not fields:
            return dict(
                status="needs_investigation",
                question=question,
                reason="expected a complete stored path field request",
            )
        return self.select(fields=fields, at=at)

    def select(
        self,
        *,
        fields: str | None = None,
        schema: Mapping[str, Any] | None = None,
        at: str | None = None,
    ) -> dict[str, Any]:
        if fields is not None and schema is not None:
            raise ValueError("choose fields or schema")
        packet = self._packet
        data = packet["data"]
        q = data["selectors"]
        common = dict(source_receipt=self._receipt, check=q["check"])
        if packet["status"] != "available":
            return dict(common, status="partial", missing=list(packet["missing"]))
        if at is not None and at not in self._stages:
            raise ValueError("stage outside saved trace")
        stages = self._stages if at is None else (at,)
        common["stages"] = list(stages)
        answer = data["answer"]
        if at is not None:
            answer = {k: answer[k] for k in ("startpoint", "endpoint", "check")}
            answer["stages"] = [data["answer"]["stages"][self._stages.index(at)]]
        if fields is not None:
            if not isinstance(fields, str):
                raise ValueError("expected comma-separated path fields")
            schema = field_schema(fields, len(stages))
        if schema is not None:
            required = set(sections_for(schema, len(stages)).split(","))
            missing = (
                required - {"timing"} - set(q.get("sections", "timing").split(","))
            )
            if missing:
                return dict(
                    common,
                    status="needs_investigation",
                    missing=sorted(missing),
                    reason="not included in saved path",
                )
        selected = project_trace(
            dict(answer=answer, receipt=self._receipt, status="available"), schema
        )
        selected.pop("receipt")
        return dict(common, **deepcopy(selected))
