"""Explicit completion, durable retry and offline replay for a timing review."""

import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path

from .client import EdaAiError, _segment
from .inspections import StageSession
from .sheet import _load
from .timing_review import request, review


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _save(path, record, previous):
    raw = json.dumps(
        record, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            name.unlink(missing_ok=True)
            raise
    try:
        if previous is None:
            os.link(name, path)
        else:
            if path.is_symlink() or path.read_bytes() != previous:
                raise ValueError("timing review record changed")
            os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)
    return raw


def _verify(record):
    if json.dumps(record["worksheet"], sort_keys=True) != json.dumps(
        review(record), sort_keys=True
    ):
        raise EdaAiError("saved timing worksheet does not match evidence")


def _output(record, raw):
    return dict(record["worksheet"], receipt=_digest(raw))


def replay_timing(raw: bytes, receipt: str) -> dict:
    """Use a separately trusted SHA-256. No service or tool is consulted."""
    if _digest(raw) != receipt:
        raise ValueError("timing review receipt mismatch")
    record = _load(raw)
    _verify(record)
    return _output(record, raw)


def review_timing(
    client,
    run: str,
    before: str,
    after: str,
    save,
    *,
    check="both",
    complete_missing=False,
    resume=False,
    wait_seconds=120,
) -> dict:
    """Read by default. Explicit completion may submit one job for the pinned comparison."""
    if (
        check not in ("setup", "hold", "both")
        or type(wait_seconds) is not int
        or not 0 <= wait_seconds <= 120
        or type(complete_missing) is not bool
        or type(resume) is not bool
    ):
        raise ValueError("invalid check, completion mode or wait (0..120)")
    path = Path(save)
    if path.is_symlink() or (not resume and path.exists()):
        raise ValueError("use a new file or explicitly resume an existing review")
    intent = dict(
        version=1,
        run=run,
        before=before,
        after=after,
        check=check,
        service_sha256=_digest(client.data_url.encode()),
    )
    if resume:
        raw = path.read_bytes()
        record = _load(raw)
        if any(record[k] != v for k, v in intent.items()):
            raise ValueError("different saved timing review or service")
        _verify(record)
    else:
        session = StageSession.from_run(client, run, [before, after])
        result = session.call(
            dict(
                task="timing_regressions",
                coverage="negative",
                snapshot=before,
                to=after,
                check=check,
            )
        )
        record = dict(
            intent,
            scopes=session.pinned_scopes(),
            stored=session.proof(result["receipt"]),
        )
        record["worksheet"] = review(record)
        raw = _save(path, record, None)

    def checkpoint(previous):
        record["worksheet"] = review(record)
        return _save(path, record, previous)

    summary = record["worksheet"]["summary"]
    state = summary["execution"]
    sid = record["scopes"][0]["snapshot_id"]
    if state in ("stored", "prepared") and complete_missing and summary["eligible"]:
        if summary["eligible"] > 256:
            raise ValueError("more than 256 eligible pairs, stored review retained")
        if "request_id" not in record:
            record["request_id"] = uuid.uuid4().hex
            raw = checkpoint(raw)
        record["submission"] = client.create_analysis(
            sid, "timing-gaps", request(record)
        )
        raw = checkpoint(raw)
        state = "pending"
    if state == "pending":
        ticket = dict(record["submission"]["data"]["ticket"])
        ticket.pop("snapshot_id")
        record["result"] = client._get(
            client.data_url,
            "/snapshots/" + _segment(sid) + "/analyses/timing-gaps",
            dict(ticket, wait_seconds=wait_seconds),
            timeout=max(client.timeout, wait_seconds + 15),
        )
        raw = checkpoint(raw)
    return _output(record, raw)
