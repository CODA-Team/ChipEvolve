"""Follow one exact timing path. Native execution is always an explicit opt-in."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from collections.abc import Mapping
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .client import DEFAULT_DATA_URL, EdaAiClient, EdaAiError
from .inspections import StageSession, compile_inspection
from .path_questions import compile_path_question
from .path_view import DEFAULT, field_schema, project_trace, sections_for
from .stored_path import StoredPath


def _persist(file: Path, record: dict, prior: bytes | None = None) -> bytes:
    data = json.dumps(
        record, ensure_ascii=False, sort_keys=True, allow_nan=False
    ).encode()
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        with name.open("wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if prior is None:
            os.link(name, file)
        else:
            if file.is_symlink() or file.read_bytes() != prior:
                raise ValueError("another writer changed the calculation journal")
            name.replace(file)
    finally:
        name.unlink(missing_ok=True)
    return data


def _ticket(stage_id, entry):
    return dict(
        run={"run_id": entry["run_id"]},
        directed=True,
        parent_snapshot_id=stage_id,
        snapshot_id=stage_id + "-query-" + entry["request_id"],
    )


def _submit(client, sid, entry, startpoint, endpoint):
    reply = client._post(
        "/snapshots/" + quote(sid, safe="") + "/timing-queries",
        dict(
            from_pin=startpoint,
            to_pin=endpoint,
            path_count=20,
            endpoint_path_count=1,
            request_id=entry["request_id"],
            requested_at=entry["requested_at"],
        ),
    )
    run = reply.get("run")
    if (
        not isinstance(run, dict)
        or not isinstance(run.get("run_id"), str)
        or not re.fullmatch("[A-Za-z0-9_-]{1,128}", run["run_id"])
    ):
        raise EdaAiError("expected a timing execution ID")
    ticket = _ticket(sid, dict(entry, run_id=run["run_id"]))
    if (
        reply.get("parent_snapshot_id") != sid
        or reply.get("snapshot_id") != ticket["snapshot_id"]
        or run.get("task_id") != ticket["snapshot_id"]
        or run.get("project_id") != "eda-ai-timing-query"
    ):
        raise EdaAiError("unexpected directed timing receipt")
    return run["run_id"]


def analyze_path(
    client: EdaAiClient,
    stages: dict[str, str],
    *,
    startpoint: str,
    endpoint: str,
    check: str,
    journal: Path,
    mode: str,
    sections: str | None = None,
    schema: Mapping[str, Any] | None = None,
    wait_seconds: int = 60,
    resume_only: bool = False,
    _binding: tuple[str, dict] | None = None,
) -> dict[str, Any]:
    """Explicitly request fresh analyses or supplement only absent samples.

    Reuse one journal and the same stage order to continue. A partial response
    is never a conclusion. No operations are inferred from free-form text.
    """
    submit, collect = _prepare_path(
        client,
        stages,
        startpoint=startpoint,
        endpoint=endpoint,
        check=check,
        journal=journal,
        mode=mode,
        sections=sections,
        schema=schema,
        wait_seconds=wait_seconds,
        resume_only=resume_only,
        _binding=_binding,
    )
    submit()
    return collect()


def _prepare_path(
    client,
    stages,
    *,
    startpoint,
    endpoint,
    check,
    journal,
    mode,
    sections,
    schema,
    wait_seconds,
    resume_only,
    _binding,
    shared=None,
):
    """Validate now. Defer journal writes and execution until the batch is ready."""
    if (
        mode not in ("fresh", "missing")
        or type(wait_seconds) is not int
        or not 0 <= wait_seconds <= 120
    ):
        raise ValueError("select fresh or missing and wait_seconds in 0..120")
    if not isinstance(journal, Path) or journal.is_symlink():
        raise ValueError("use a dedicated local job file")
    session = StageSession(client, stages)
    if resume_only and not journal.is_file():
        raise ValueError("resume requires an existing job")
    if schema is not None and not resume_only and _binding is None:
        if sections is not None:
            raise ValueError("choose sections or schema")
        sections = sections_for(schema, len(stages))
    if sections is None:
        sections = DEFAULT
    query = dict(
        startpoint=startpoint, endpoint=endpoint, check=check, sections=sections
    )
    output = dict(query)
    if resume_only and schema is not None and _binding is None:
        output["sections"] = sections_for(schema, len(stages))
    initial = session.trace(list(stages), **query)
    if _binding and initial["receipt"] != _binding[0]:
        raise ValueError("original path evidence changed since lookup")
    if initial["status"] == "available" and mode == "missing" and not journal.exists():
        return (lambda: None), (lambda: project_trace(initial, schema))
    gaps = {s + ".no_stored_match": s for s in stages}
    if any(item not in gaps for item in initial["missing"]):
        return (lambda: None), (lambda: initial)
    targets = [
        s
        for s in stages
        if mode == "fresh" or s + ".no_stored_match" in initial["missing"]
    ]
    if _binding and list(_binding[1]) != targets:
        raise ValueError("unexpected stages for path calculation")
    request = dict(
        query,
        stages=list(stages.items()),
        mode=mode,
        receipt=initial["receipt"],
        service=hashlib.sha256(client.data_url.encode()).hexdigest(),
    )
    request["stages"] = [list(pair) for pair in request["stages"]]
    if journal.exists():
        prior = journal.read_bytes()
        record = json.loads(prior)
        if (
            not isinstance(record, dict)
            or record.get("request") != request
            or not isinstance(record.get("jobs"), dict)
            or set(record["jobs"]) != set(targets)
        ):
            raise ValueError(
                "job does not match this request, stage order or original read"
            )
    else:
        if resume_only:
            raise ValueError("job disappeared")
        record = dict(
            request=request,
            schema=schema,
            jobs=_binding[1]
            if _binding
            else {
                s: dict(
                    request_id=uuid.uuid4().hex,
                    requested_at=datetime.now(timezone.utc).isoformat(),
                )
                for s in targets
            },
        )
        prior = None
    jobs = record["jobs"]
    for entry in jobs.values():
        if (
            not isinstance(entry, dict)
            or set(entry) - {"run_id", "request_id", "requested_at"}
            or not isinstance(entry.get("request_id"), str)
            or not re.fullmatch("[0-9a-f]{32}", entry["request_id"])
            or not isinstance(entry.get("requested_at"), str)
            or datetime.fromisoformat(entry["requested_at"]).tzinfo != timezone.utc
            or "run_id" in entry
            and (
                not isinstance(entry["run_id"], str)
                or not re.fullmatch("[A-Za-z0-9_-]{1,128}", entry["run_id"])
            )
        ):
            raise ValueError("invalid timing job entry")
    if _binding and any(
        any(entry[k] != _binding[1][stage][k] for k in ("request_id", "requested_at"))
        for stage, entry in jobs.items()
    ):
        raise ValueError("journal belongs to a different sheet")
    if resume_only and (not targets or any("run_id" not in j for j in jobs.values())):
        raise ValueError("unsubmitted stages require the original explicit command")

    # One endpoint at the final stage may also be requested on its own.
    # Share acknowledgments only after validating the original journal keys.
    if shared is None:
        shared = {}
    for job in jobs.values():
        if "run_id" in job:
            key = job["request_id"]
            if shared.setdefault(key, job["run_id"]) != job["run_id"]:
                raise ValueError("inconsistent runs for one path request")

    def submit(stage):
        nonlocal prior
        entry = jobs[stage]
        if "run_id" not in entry:
            key = entry["request_id"]
            if key not in shared:
                shared[key] = _submit(
                    client, stages[stage], entry, startpoint, endpoint
                )
            entry["run_id"] = shared[key]
            prior = _persist(journal, record, prior)

    def start():
        nonlocal prior
        if prior is None:
            prior = _persist(journal, record)
        if _binding:
            for stage in targets:
                submit(stage)

    def collect():
        supplements = {}
        aliases = {}
        runs = {s: e["run_id"] for s, e in jobs.items() if "run_id" in e}
        for i, stage in enumerate(targets):
            if not _binding:
                submit(stage)
            entry = jobs[stage]
            sid = stages[stage]
            ticket = _ticket(sid, entry)
            status = client.resume_endpoint(
                ticket, wait_seconds=wait_seconds, import_result=True
            )
            runs[stage] = entry["run_id"]
            if status.get("import_status") == "waiting_for_writer":
                return dict(
                    status="pending",
                    stage=stage,
                    execution_status=status["status"],
                    import_status="waiting_for_writer",
                    runs=runs,
                )
            if status["status"] != "succeeded":
                state = (
                    "pending"
                    if status["status"]
                    in ("queued", "running", "submitted", "pending", "admitted")
                    else "failed"
                )
                return dict(
                    status=state,
                    stage=stage,
                    execution_status=status["status"],
                    runs=runs,
                    reason=status.get("terminal_reason"),
                )
            alias = f"trace-{i}"
            supplements[alias] = ticket["snapshot_id"]
            aliases[stage] = alias
        verified = StageSession(client, stages, supplements=supplements)
        result = verified.trace(list(stages), **output, supplements=aliases)
        if _binding:
            view = StoredPath(
                verified.proof(result["receipt"]), receipt=result["receipt"]
            )
            if result["status"] == "available" and view.stages != tuple(stages):
                raise EdaAiError("inconsistent directed proof")
        return dict(project_trace(result, schema), runs=runs, supplements=supplements)

    return start, collect


def _read_job(client, journal):
    if not isinstance(journal, Path) or journal.is_symlink() or not journal.is_file():
        raise ValueError("expected a regular job file")
    try:
        record = json.loads(journal.read_bytes())
        request = record["request"]
        stages = dict(request["stages"])
        if (
            not all(isinstance(v, str) for pair in stages.items() for v in pair)
            or request["service"]
            != hashlib.sha256(client.data_url.encode()).hexdigest()
        ):
            raise ValueError("invalid job service or stage binding")
        options = {
            k: request[k]
            for k in ("startpoint", "endpoint", "check", "sections", "mode")
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid job or different service") from exc
    return record, stages, options


def collect_path(client: EdaAiClient, journal: Path, *, receipt: str) -> dict[str, Any]:
    """GET a previously delivered packet. Never poll, import, or submit a run."""
    record, stages, options = _read_job(client, journal)
    entries = record.get("jobs")
    if (
        not isinstance(receipt, str)
        or not re.fullmatch(r"[0-9a-f]{64}", receipt)
        or not isinstance(entries, dict)
        or not entries
        or set(entries) - set(stages)
        or record["request"]["stages"] != [list(pair) for pair in stages.items()]
        or options["mode"] not in ("missing", "fresh")
        or (options["mode"] == "fresh" and set(entries) != set(stages))
    ):
        raise ValueError("expected a completed path job and its final receipt")
    aliases = {}
    supplements = {}
    for stage, entry in entries.items():
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("run_id"), str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", entry["run_id"])
            or not isinstance(entry.get("request_id"), str)
            or not re.fullmatch(r"[0-9a-f]{32}", entry["request_id"])
        ):
            raise ValueError("expected a submitted path job")
        alias = f"trace-{len(aliases)}"
        aliases[stage] = alias
        supplements[alias] = _ticket(stages[stage], entry)["snapshot_id"]
    session = StageSession(client, stages, supplements=supplements)
    options.pop("mode")
    result = session.trace(list(stages), **options, supplements=aliases)
    if result["receipt"] != receipt or result["status"] != "available":
        raise EdaAiError("expected the original completed path observation")
    return session.proof(receipt)


def resume_path(
    client: EdaAiClient,
    journal: Path,
    *,
    wait_seconds: int = 60,
    schema: Mapping[str, Any] | None = None,
    fields: str | None = None,
) -> dict[str, Any]:
    """Poll and import saved runs only. No submission, even after a lost response."""
    record, stages, options = _read_job(client, journal)
    if schema is None and fields is None:
        schema = record.get("schema")
    if fields is not None:
        if schema is not None:
            raise ValueError("choose fields or schema")
        schema = field_schema(fields, len(stages))
    return analyze_path(
        client,
        stages,
        **options,
        journal=journal,
        wait_seconds=wait_seconds,
        schema=schema,
        resume_only=True,
    )


def _sheet_command(args):
    from .sheet_trace import analyze_sheet_path

    if (
        not args.item
        or not args.receipt
        or args.stage
        or not (args.fresh or args.complete_missing or args.resume)
        or any(
            v is not None
            for v in (
                args.run,
                args.path,
                args.check,
                args.sections,
                args.question,
                args.schema,
                args.ask,
                args.fields,
                args.save,
                args.at,
                args.replay,
                args.collect,
            )
        )
        or args.resume
        and (args.fresh or args.complete_missing)
        or args.deliver
        and (
            args.answer_only
            or args.deliver.exists()
            or args.deliver.is_symlink()
            or not args.deliver.parent.is_dir()
        )
    ):
        raise ValueError(
            "use --sheet FILE --receipt SHA --item ID with --fresh JOB, --complete-missing JOB or --resume JOB"
        )
    job = args.fresh or args.complete_missing or args.resume
    if args.deliver and args.deliver.resolve() == job.resolve():
        raise ValueError("use distinct delivery and journal files")
    with EdaAiClient(data_url=args.url) as client:
        mode = (
            _read_job(client, job)[2]["mode"]
            if args.resume
            else ("fresh" if args.fresh else "missing")
        )
        result = analyze_sheet_path(
            client,
            args.sheet.read_bytes(),
            receipt=args.receipt,
            item=args.item,
            mode=mode,
            journal=job,
            wait_seconds=args.wait_seconds,
            resume_only=bool(args.resume),
        )
    if args.deliver and result["status"] == "available":
        raw = _persist(
            args.deliver, dict(result, sheet_receipt=args.receipt, item=args.item)
        )
        answer = result["answer"]
        result = dict(
            status="available",
            record=str(args.deliver),
            sha256=hashlib.sha256(raw).hexdigest(),
            receipt=result["receipt"],
        )
        if "slack_change_ns" in answer:
            result["slack_change_ns"] = answer["slack_change_ns"]
    return _print(result, args.answer_only)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--url", default=DEFAULT_DATA_URL)
    parser.add_argument(
        "--stage",
        action="append",
        default=[],
        metavar="STAGE[=ID]",
        help="repeat in observation order",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--resume",
        type=Path,
        metavar="JOB",
        help="poll and import existing runs only, without resubmission",
    )
    source.add_argument("--replay", type=Path, help="reuse a trusted trace offline")
    source.add_argument(
        "--collect",
        type=Path,
        metavar="JOB",
        help="read an already imported observation without polling or importing",
    )
    parser.add_argument(
        "--receipt", help="trusted receipt for the sheet, replay or collection"
    )
    parser.add_argument(
        "--save", type=Path, help="save read-only trace proof to a new file"
    )
    parser.add_argument(
        "--sheet",
        type=Path,
        help="use a verified pending path from a saved online work list",
    )
    parser.add_argument("--item", help="ID from the sheet pending list")
    parser.add_argument(
        "--deliver",
        type=Path,
        help="write completed sheet answer and provenance to a new file",
    )
    parser.add_argument("--at", help="one stage in the saved trace")
    parser.add_argument("--run", help="resolve --stage names for a read-only trace")
    source.add_argument("--path", nargs=2, metavar=("START", "END"))
    source.add_argument("--question", help="read-only exact path trace request")
    parser.add_argument("--check", choices=("setup", "hold"))
    view_args = parser.add_mutually_exclusive_group()
    view_args.add_argument(
        "--schema", type=Path, help="JSON output schema for the answer object"
    )
    view_args.add_argument(
        "--ask",
        help="field question with --path, --collect or --replay, e.g. '各阶段的单元延迟和连线延迟'",
    )
    view_args.add_argument("--fields", help="e.g. slack_change_ns,slack_ns,net_count")
    view_args.add_argument(
        "--sections",
        help="timing, pins, peaks, footprint, increments (comma-separated)",
    )
    effect = parser.add_mutually_exclusive_group()
    effect.add_argument(
        "--complete-missing",
        type=Path,
        metavar="JOB",
        help="authorize directed runs and imports for missing stages",
    )
    effect.add_argument(
        "--fresh",
        type=Path,
        metavar="JOB",
        help="authorize new directed runs and imports for all stages",
    )
    parser.add_argument("--wait-seconds", type=int, default=60)
    parser.add_argument("--answer-only", action="store_true")
    args = parser.parse_args(argv)
    if all(
        v is None
        for v in (
            args.sheet,
            args.resume,
            args.collect,
            args.replay,
            args.path,
            args.question,
        )
    ):
        parser.error("select a path, question, saved sheet, replay, collection or job")
    try:
        file = args.fresh or args.complete_missing
        if args.sheet is not None:
            return _sheet_command(args)
        if args.item is not None or args.deliver is not None:
            raise ValueError("--item and --deliver require --sheet")
        schema = None
        if args.schema is not None:
            schema = json.loads(args.schema.read_bytes())
            if not isinstance(schema, dict):
                raise ValueError("expected an answer object contract")
        if args.save and (file or args.resume or args.answer_only):
            raise ValueError("save requires a read-only trace and visible receipt")
        if args.replay is not None or args.collect is not None:
            if (
                args.stage
                or args.run is not None
                or args.check
                or args.sections is not None
                or file
                or (args.replay and args.save)
                or not args.receipt
            ):
                raise ValueError(
                    "replay and collect require --receipt and restore the recorded bindings"
                )
            if args.collect:
                with EdaAiClient(data_url=args.url) as client:
                    packet = collect_path(client, args.collect, receipt=args.receipt)
            else:
                packet = json.loads(args.replay.read_bytes())
            path = StoredPath(packet, receipt=args.receipt)
            result = (
                path.ask(args.ask, at=args.at)
                if args.ask is not None
                else path.select(fields=args.fields, schema=schema, at=args.at)
            )
            if args.save:
                _persist(args.save, packet)
            return _print(result, args.answer_only)
        if any(v is not None for v in (args.receipt, args.at)):
            raise ValueError("--receipt and --at require --replay or --collect")
        if args.ask is not None:
            if not args.path or not args.check or file:
                raise ValueError(
                    "--ask requires a read-only --path with --check or --replay"
                )
            args.fields = compile_path_question(args.ask, count=len(args.stage))
            if args.fields is None:
                return _print(
                    dict(status="needs_investigation", question=args.ask), False
                )
        client = EdaAiClient(data_url=args.url)
        if args.run is not None:
            if (
                file
                or args.resume
                or not args.run
                or any("=" in stage for stage in args.stage)
            ):
                raise ValueError(
                    "use --run only with a stored read and bare stage names"
                )
            session = StageSession.from_run(client, args.run, args.stage)
            stages = session.stages
        else:
            stages = dict(item.split("=", 1) for item in args.stage)
            if len(stages) != len(args.stage):
                raise ValueError("duplicate stage")
            if args.resume is None:
                session = StageSession(client, stages)
        if args.resume is not None:
            if args.stage or args.check or args.sections is not None or file:
                raise ValueError("resume takes the original bindings from the job")
            result = resume_path(
                client,
                args.resume,
                schema=schema,
                fields=args.fields,
                wait_seconds=args.wait_seconds,
            )
        elif args.question is not None:
            if args.check or args.sections is not None or file:
                raise ValueError(
                    "question is read-only and supplies its own check and sections"
                )
            plan = compile_inspection(args.question, {k: k for k in stages})
            if not plan or plan["task"] != "path_trace":
                raise ValueError("expected an exact stage-scoped trace")
            if args.fields is not None:
                schema = field_schema(args.fields, 1 + ("via" in plan) + ("to" in plan))
            result = session.inspect(plan, schema=schema)
        else:
            if not args.check:
                raise ValueError("select setup or hold with --check")
            if args.fields is not None:
                schema = field_schema(args.fields, len(stages))
            opts = dict(
                startpoint=args.path[0],
                endpoint=args.path[1],
                check=args.check,
                sections=args.sections,
                schema=schema,
            )
            result = (
                analyze_path(
                    client,
                    stages,
                    **opts,
                    journal=file,
                    mode="fresh" if args.fresh else "missing",
                    wait_seconds=args.wait_seconds,
                )
                if file
                else session.trace(list(stages), **opts)
            )
        if args.save and "receipt" in result:
            packet = session.proof(result["receipt"])
            StoredPath(packet, receipt=result["receipt"])
            _persist(args.save, packet)
        return _print(result, args.answer_only)
    except (ValueError, EdaAiError, OSError, HTTPException) as exc:
        print(json.dumps(dict(error=str(exc))), file=sys.stderr)
        return 1


def _print(result, answer_only):
    view = (
        {"answer": result["answer"]}
        if answer_only and result["status"] == "available"
        else result
    )
    print(json.dumps(view, separators=(",", ":"), ensure_ascii=False, allow_nan=False))
    return {"available": 0, "partial": 2, "pending": 2, "needs_investigation": 2}.get(
        result["status"], 1
    )
