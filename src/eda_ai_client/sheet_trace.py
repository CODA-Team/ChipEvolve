"""Explicit authorization for one pending observation in a trusted work list."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .client import EdaAiClient
from .inspections import StageSession
from .path_view import sections_for
from .sheet import _FORMAT, _load
from .stored_path import StoredPath


def _request(client, raw, receipt, item, mode):
    if (
        not isinstance(raw, bytes)
        or hashlib.sha256(raw).hexdigest() != receipt
        or not isinstance(item, str)
        or not item
        or mode not in ("fresh", "missing")
    ):
        raise ValueError("expected a trusted sheet, item ID and explicit path mode")
    sheet = _load(raw)
    origin = sheet["path_origin"]
    created = origin["requested_at"]
    (question,) = [i for i in sheet["items"] if i["id"] == item]
    (pending,) = [i for i in sheet["summary"]["pending"] if i["id"] == item]
    row = sheet["results"][item]
    operation, state = (
        ("fresh-path", "needs_analysis")
        if mode == "fresh"
        else ("complete-path", "partial")
    )
    if (
        sheet["format"] != _FORMAT
        or origin["service"] != hashlib.sha256(client.data_url.encode()).hexdigest()
        or datetime.fromisoformat(created).tzinfo != timezone.utc
        or row["task"] != "path_trace"
        or "answer" in row
        or row["receipt"] != row["source_receipt"]
        or pending["question"] != question["question"]
        or not pending["question"].strip()
        or any(
            r["status"] != state or r["operation"] != operation for r in (pending, row)
        )
    ):
        raise ValueError("expected matching pending item and original service")
    packet = sheet["proofs"][row["receipt"]]
    StoredPath(packet, receipt=row["receipt"])
    data = packet["data"]
    q = data["selectors"]
    ids = [data["snapshot_id"]] + [q[k] for k in ("via", "to") if k in q]
    original = {s["snapshot_id"]: label for label, s in sheet["scopes"].items()}
    labels = [original[sid] for sid in ids]
    schema = question["answer_schema"]
    required = set(sections_for(schema, len(ids)).split(",")) - {"timing"}
    missing = packet["missing"]
    gaps = [stage for stage in labels if stage + ".no_stored_match" in missing]
    targets = labels if mode == "fresh" else gaps
    if (
        not targets
        or len(original) != len(sheet["scopes"])
        or len(set(ids)) != len(ids)
        or any(k in q for k in ("timing", "via_timing", "to_timing"))
        or packet["status"] != ("partial" if missing else "available")
        or row["check"] != q["check"]
        or required - set(q["sections"].split(","))
        or len(gaps) != len(missing)
        or mode == "missing"
        and (row["missing"] != missing or pending["missing"] != missing)
        or any(r["analysis_stages"] != targets for r in (pending, row))
    ):
        raise ValueError("path, gaps or stage order changed")
    scopes = [sheet["scopes"][label] for label in labels]
    for stage, scope in zip(labels, scopes):
        if scope != data["proof"][stage + ".original"]["snapshot"]:
            raise ValueError("original stage evidence changed")
    path = {k: q[k] for k in ("startpoint", "endpoint", "check", "sections")}
    # Identical stage, path and check on this sheet share a computation even
    # if a second projection or a lost local job file needs a new journal.
    jobs = {}
    for label in targets:
        key = json.dumps(
            [
                receipt,
                mode,
                sheet["scopes"][label]["snapshot_id"],
                q["startpoint"],
                q["endpoint"],
                q["check"],
            ]
        )
        jobs[label] = dict(
            request_id=hashlib.sha256(key.encode()).hexdigest()[:32],
            requested_at=created,
        )
    return sheet["run_id"], labels, scopes, schema, path, (row["receipt"], jobs)


def analyze_sheet_path(
    client: EdaAiClient,
    saved: bytes,
    *,
    receipt: str,
    item: str,
    mode: str,
    journal: Path,
    wait_seconds: int = 60,
    resume_only: bool = False,
):
    """Authorize exactly one fresh or missing path. Recheck all bindings live."""
    from .trace import analyze_path

    try:
        run, labels, scopes, schema, path, binding = _request(
            client, saved, receipt, item, mode
        )
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError(
            "expected an original online sheet with a pending path"
        ) from exc
    if (
        type(resume_only) is not bool
        or type(wait_seconds) is not int
        or not 0 <= wait_seconds <= 120
    ):
        raise ValueError("expected resume flag and wait seconds in 0..120")
    if not isinstance(journal, Path) or journal.is_symlink():
        raise ValueError("use a dedicated local job file")
    if resume_only and not journal.is_file():
        raise ValueError("resume requires an existing job")
    session = StageSession.from_run(client, run, labels)
    if list(session.pinned_scopes()) != scopes:
        raise ValueError("flow stage changed since lookup")
    return analyze_path(
        client,
        session.stages,
        **path,
        journal=journal,
        mode=mode,
        schema=schema,
        wait_seconds=wait_seconds,
        resume_only=resume_only,
        _binding=binding,
    )
