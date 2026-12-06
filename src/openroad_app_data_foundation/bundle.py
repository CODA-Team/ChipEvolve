"""Execution-platform handoff for a packaged run snapshot."""

from __future__ import annotations

import errno
import os
import shutil
import sys
import tempfile
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from openroad_platform_client import KernelClient, KernelError
from openroad_platform_contracts import ContractError

from .ingest import load_snapshot_directory
from .repository import DataStore

#: Where a bundle is expanded.  A routing stage expands to several GiB, and the
#: database itself now lives on the persistent disk, so the scratch space has to
#: be somewhere that can hold it rather than wherever TMPDIR happens to point.
SCRATCH_DIR = os.environ.get("DF_SCRATCH_DIR") or None


def load_run_bundle(client: KernelClient, run_id: str, artifact_id: str) -> dict[str, Any]:
    """Download one registered bundle, verify it through the client, then import it."""
    artifacts = client.artifacts(run_id)
    matches = [item for item in artifacts if item.get("artifact_id") == artifact_id]
    if len(matches) != 1:
        raise ContractError(f"bundle artifact not found: {artifact_id}")
    artifact = _bundle_ref(matches[0], run_id, artifact_id)
    scratch_root = Path(SCRATCH_DIR or tempfile.gettempdir())
    _require_scratch_space(scratch_root, artifact["size_bytes"], "download")
    with tempfile.TemporaryDirectory(prefix="context-import-", dir=scratch_root) as directory:
        archive = Path(directory) / "run.zip"
        client.download_artifact_to(run_id, artifact_id, str(archive))
        with zipfile.ZipFile(archive) as source:
            _check_members(source, scratch_root)
            source.extractall(directory)
        for nested in sorted(Path(directory).rglob("*.zip")):
            if nested == archive:
                continue
            with zipfile.ZipFile(nested) as source:
                _check_members(source, scratch_root)
                target = nested.with_suffix("")
                target.mkdir(exist_ok=True)
                source.extractall(target)
        manifests = sorted(Path(directory).rglob("manifest.json"))
        if len(manifests) != 1:
            raise ContractError("run bundle must contain exactly one data manifest")
        pack = load_snapshot_directory(manifests[0].parent)
        subject = pack['snapshot']['run_id']
        if subject != run_id:
            producer = client.run(run_id)
            labels = producer.get('labels', {})
            if labels.get('run_type') != 'analysis' or labels.get('analysis_of_run_id') != subject:
                raise ContractError('snapshot run_id is neither artifact owner nor declared analysis parent')
        pack['snapshot']['producer_run_id'] = run_id
        refs = list(pack["snapshot"].get("source_artifacts", []))
        known = {item.get("artifact_id") for item in refs if isinstance(item, dict)}
        for item in (*_run_artifact_refs(artifacts, run_id, excluded={artifact_id}), artifact):
            if item["artifact_id"] not in known:
                refs.append(item)
                known.add(item["artifact_id"])
        pack["snapshot"]["source_artifacts"] = refs
        return pack


def _authoritative_attempt_ids(run: Mapping[str, Any]) -> set[str] | None:
    if 'stages' not in run:
        return None
    attempt_ids = set()
    for stage in run['stages']:
        successful_id = stage.get('successful_attempt_id')
        if successful_id:
            attempt_ids.add(successful_id)
        else:
            attempt_ids.update(attempt['attempt_id'] for attempt in stage.get('attempts', [])
                               if attempt.get('status') == 'succeeded')
    return attempt_ids


def import_bundle(store: DataStore, client: KernelClient,
                  run_id: str, artifact_id: str) -> dict[str, Any]:
    """Import a specified producer artifact and return its durable outcome."""
    receipt = store.import_receipt(artifact_id)
    if receipt is not None and receipt['run_id'] != run_id:
        raise ContractError('artifact import belongs to a different producer run')
    if receipt is not None and receipt['status'] == 'imported':
        snapshot = store.snapshot(receipt['snapshot_id'])
        return {'snapshot': snapshot, 'record_counts': snapshot['record_counts'],
                'import_receipt': receipt}
    try:
        run = client.run(run_id)
        if run['status'] != 'succeeded':
            raise ContractError('snapshot import requires a succeeded producer run')
        artifact = next((item for item in client.artifacts(run_id)
                         if item.get('artifact_id') == artifact_id), None)
        if artifact is None or artifact.get('kind') != 'data_snapshot':
            raise ContractError('specified artifact is not a producer data snapshot')
        attempt_ids = _authoritative_attempt_ids(run)
        attempt_id = artifact.get('attempt_id')
        if attempt_ids and attempt_id is not None and attempt_id not in attempt_ids:
            raise ContractError('specified artifact does not belong to a succeeded attempt')
        result = store.register_import(artifact_id, load_run_bundle(client, run_id, artifact_id))
    except (ContractError, KernelError, OSError, ValueError, zipfile.BadZipFile) as exc:
        receipt = store.import_receipt(artifact_id)
        if receipt is None or receipt['status'] != 'imported':
            store.record_import_failure(artifact_id, run_id, f'{type(exc).__name__}: {exc}')
        raise
    return {**result, 'import_receipt': store.import_receipt(artifact_id)}


def import_ready_bundles(store: DataStore, client: KernelClient) -> int:
    """Scan every page; failed artifacts get three automatic attempts."""
    imported = offset = 0
    while True:
        page = client.runs(status='succeeded', limit=100, offset=offset)
        for run in page:
            run_id = str(run['run_id'])
            producer = run if 'stages' in run else None
            for artifact in client.artifacts(run_id):
                artifact_id = artifact.get('artifact_id')
                if artifact.get('kind') != 'data_snapshot' or not isinstance(artifact_id, str):
                    continue
                if store.imported(artifact_id):
                    continue
                receipt = store.import_receipt(artifact_id)
                if receipt is not None and receipt['attempts'] >= 3:
                    continue
                try:
                    attempt_id = artifact.get('attempt_id')
                    if attempt_id is not None:
                        if producer is None:
                            producer = client.run(run_id)
                        attempt_ids = _authoritative_attempt_ids(producer)
                        if attempt_ids and attempt_id not in attempt_ids:
                            continue
                    import_bundle(store, client, run_id, artifact_id)
                except (ContractError, KernelError, OSError, ValueError, zipfile.BadZipFile) as exc:
                    print(f'import_ready_bundles: failed {artifact_id} ({exc})', file=sys.stderr)
                    continue
                imported += 1
        if len(page) < 100:
            return imported
        offset += len(page)


#: A bundle imported through this function comes from *this host's own* execution
#: service, so the caps below exist to stop a decompression bomb from filling the
#: disk - not to reject a real design.  They were 256 MiB / 1 GiB while every
#: bundle was an 11 MB Ibex stage; an Ariane routing stage legitimately declares a
#: 1.5 GiB member and a ~4 GiB expanded bundle, and the old numbers made a
#: finished 189k-instance design impossible to ingest at all.  The real guard is
#: the free-space preflight in :func:`_check_members`: a bundle may be as large as
#: the disk we are about to write it to, and no larger.
MAX_MEMBER_BYTES = int(os.environ.get("DF_MAX_MEMBER_BYTES", 16 * 1024**3))
MAX_BUNDLE_BYTES = int(os.environ.get("DF_MAX_BUNDLE_BYTES", 64 * 1024**3))
MAX_MEMBERS = 20000
MAX_COMPRESSION_RATIO = 500
#: Refuse to start an extraction that would leave less than this much headroom.
MIN_FREE_AFTER_BYTES = 64 * 1024**2


def _check_members(source: zipfile.ZipFile, directory: Path) -> None:
    members = source.infolist()
    if len(members) > MAX_MEMBERS:
        raise ContractError(f"bundle has {len(members)} members, over the "
                            f"{MAX_MEMBERS} limit")
    total = 0
    for member in members:
        path = Path(member.filename)
        if path.is_absolute() or ".." in path.parts:
            raise ContractError(f"bundle member escapes extraction root: {member.filename}")
        if member.file_size > MAX_MEMBER_BYTES:
            raise ContractError(f"bundle member {member.filename} declares "
                                f"{member.file_size} bytes, over the limit")
        total += member.file_size
        if member.compress_size and member.file_size / member.compress_size > MAX_COMPRESSION_RATIO:
            raise ContractError(f"bundle member {member.filename} expands "
                                f"{member.file_size // max(member.compress_size, 1)}x")
    if total > MAX_BUNDLE_BYTES:
        raise ContractError(f"bundle expands to {total} bytes, over the limit")
    _require_scratch_space(directory, total, "extract")


def _require_scratch_space(directory: Path, size: int, operation: str) -> None:
    free = shutil.disk_usage(directory).free
    if size + MIN_FREE_AFTER_BYTES > free:
        raise OSError(errno.ENOSPC, f"insufficient scratch space to {operation} bundle: "
                      f"need {size} bytes plus {MIN_FREE_AFTER_BYTES} bytes of headroom, "
                      f"have {free} bytes free", directory)


def _bundle_ref(item: Mapping[str, Any], run_id: str, artifact_id: str) -> dict[str, Any]:
    return {
        "schema_version": 3,
        "artifact_id": artifact_id,
        "run_id": run_id,
        "attempt_id": item.get("attempt_id"),
        "sha256": item["sha256"],
        "logical_path": item.get("store_key", artifact_id),
        "category": item.get("kind", "bundle"),
        "stage": item.get("stage_key", "run"),
        "format": "zip",
        "size_bytes": item["size_bytes"],
    }


def _run_artifact_refs(artifacts: list[dict[str, Any]], run_id: str,
                       *, excluded: set[str]) -> list[dict[str, Any]]:
    """Expose registered run artifacts as individual source references.

    A data snapshot is a portable index, not the only raw evidence.  The
    execution platform may also register the original report, database, or
    tool receipt separately.  Keeping those identities in the immutable
    snapshot lets a later query retrieve the exact bytes without unpacking a
    bundle or guessing a path.
    """
    result: list[dict[str, Any]] = []
    for item in artifacts:
        artifact_id = item.get("artifact_id")
        if not isinstance(artifact_id, str) or artifact_id in excluded:
            continue
        kind = item.get("kind")
        if (isinstance(kind, str)
                and (kind.startswith("runtime_")
                     or kind in {"extractor_log", "extractor_receipt"})):
            continue
        required = ("sha256", "store_key", "kind")
        if not all(isinstance(item.get(name), str) and item[name] for name in required):
            raise ContractError(f"run artifact is missing source identity: {artifact_id}")
        result.append({
            "schema_version": 3,
            "artifact_id": artifact_id,
            "run_id": run_id,
            "attempt_id": item.get("attempt_id"),
            "sha256": item["sha256"],
            "logical_path": item["store_key"],
            "category": kind,
            "stage": item.get("stage_key") or "run",
            "format": item.get("media_type") or (
                item.get("metadata", {}).get("format")
                if isinstance(item.get("metadata"), dict) else None
            ),
            "size_bytes": item.get("size_bytes", 0),
        })
    return result
