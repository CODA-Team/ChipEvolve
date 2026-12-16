"""Find verbatim object mentions without interpreting intent or choosing a target."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote, urlencode

from .client import EdaAiClient, EdaAiError

# Keep hierarchy, bus indices, escaped characters and generated-name punctuation.
# Quote unconventional identifiers. Never normalize a guessed spelling to a match.
_SPAN = re.compile(r'"([^"]+)"|[A-Za-z0-9_$\\][A-Za-z0-9_.$/\\\[\]:-]*')


def mentions(
    client: EdaAiClient, sid: str, stage: str, question: str, kind: str
) -> dict[str, Any]:
    if kind not in ("instance", "net", "pin"):
        raise ValueError("kind must be instance, net or pin")
    out = dict(status="needs_investigation", stage=stage, kind=kind, mentions=[])
    if (
        not isinstance(question, str)
        or not question.strip()
        or len(question) > 4096
        or any(ord(c) < 32 for c in question)
        or question.count('"') % 2
        or '""' in question
    ):
        return dict(out, reason="need one short question with balanced double quotes")
    spans = []
    for match in _SPAN.finditer(question):
        start, end = match.span(1 if match[1] else 0)
        if not match[1] and question[end - 1] == ".":
            end -= 1
        name = question[start:end]
        if not name.strip() or len(name.encode()) > 4096:
            return dict(out, reason="invalid identifier")
        spans.append((name, start, end))
    names = list(dict.fromkeys(name for name, _, _ in spans))
    if not names or len(names) > 20:
        return dict(out, reason="need 1 to 20 distinct candidate names")
    selectors = [
        dict(kind=kind, name=name, fields="name,object_id", limit="2") for name in names
    ]
    path = "/snapshots/" + quote(sid, safe="") + "/objects?"
    batch = client.read_batch([path + urlencode(item) for item in selectors])
    rows = batch.get("results")
    if (
        not isinstance(rows, list)
        or len(rows) != len(names)
        or batch.get("failed_query_count") != 0
    ):
        raise EdaAiError("incomplete object search")
    ids = {}
    for row, selector in zip(rows, selectors):
        if not isinstance(row, dict) or not isinstance(row.get("data"), dict):
            raise EdaAiError("invalid object response")
        data = row["data"]
        scope = row.get("scope")
        if (
            row.get("contract_version") != "0.2"
            or row.get("tool") != "list_objects"
            or not isinstance(scope, dict)
            or scope.get("stage") != stage
            or scope.get("snapshot_id") != sid
            or data.get("snapshot") != scope
            or data.get("snapshot_id") != sid
            or data.get("filters") != selector
        ):
            raise EdaAiError("object search scope or selector changed")
        objects = data.get("objects")
        if (
            row.get("status") != "available"
            or row.get("missing") != []
            or data.get("truncated") is not False
            or not isinstance(objects, list)
            or type(data.get("count")) is not int
            or data["count"] != len(objects)
            or data.get("returned") != len(objects)
            or len(objects) > 1
        ):
            return dict(out, reason="incomplete or ambiguous object lookup")
        if objects:
            obj = objects[0]
            if (
                not isinstance(obj, dict)
                or obj.get("name") != selector["name"]
                or not isinstance(obj.get("object_id"), str)
                or not obj["object_id"].strip()
            ):
                return dict(out, reason="object lookup requires exact native names")
            ids[selector["name"]] = obj["object_id"]
    return dict(
        out,
        mentions=[
            dict(name=name, object_id=ids[name], start=start, end=end)
            for name, start, end in spans
            if name in ids
        ],
    )
