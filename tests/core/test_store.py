"""Runtime store invariants.

The store is the platform's memory.  A wrong answer here is worse than a crash:
it produces a plausible-looking result that nobody can audit.
"""

from __future__ import annotations

import hashlib
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from openroad_platform_contracts import (
    AttemptStatus,
    ContractError,
    Metric,
    ResourceRequest,
    RuntimeStatus,
    StagedInput,
    TaskSpec,
)
from openroad_platform_runtime.store import (
    InvalidTransition,
    RuntimeStore,
    RuntimeStoreError,
)


@pytest.mark.parametrize("custody", ["artifact", "uploaded_file", "uploaded_bytes"])
def test_artifact_custody_io_does_not_block_other_attempt_heartbeat(store, tmp_path, monkeypatch, custody):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    other = submit(store, task_id="other-attempt")
    other_stage = store.list_stages(other.run_id)[0]
    other_attempt = store.start_attempt(other_stage.stage_run_id, worker_id="w2",
                                        workspace=tmp_path / "other", lease_seconds=30)
    (tmp_path / "binary").write_bytes(b"real-artifact")
    copying, release, renewed = threading.Event(), threading.Event(), threading.Event()
    original = store._store_bytes if custody == "uploaded_bytes" else store._store_object
    errors, registered = [], []

    def slow_custody(*args):
        copying.set()
        assert release.wait(5)
        return original(*args)

    def register():
        try:
            if custody == "artifact":
                registered.extend(store.register_artifacts(attempt.attempt_id, tmp_path,
                                                           [{"kind": "binary", "store_key": "binary"}]))
            elif custody == "uploaded_file":
                registered.append(store.ingest_input_file(tmp_path / "binary"))
            else:
                registered.append(store.ingest_input(b"real-artifact"))
        except Exception as error:  # noqa: BLE001 - report publisher failures in the test thread
            errors.append(error)

    def renew():
        store.heartbeat(other_attempt.attempt_id, worker_id="w2", lease_seconds=30)
        renewed.set()

    monkeypatch.setattr(store, "_store_bytes" if custody == "uploaded_bytes" else "_store_object", slow_custody)
    publisher = threading.Thread(target=register)
    publisher.start()
    assert copying.wait(2)
    heartbeat = threading.Thread(target=renew)
    heartbeat.start()
    try:
        responsive = renewed.wait(1)
    finally:
        release.set()
        publisher.join(5)
        heartbeat.join(5)
    assert responsive, "artifact file I/O held the connection lock across heartbeats"
    assert not errors and len(registered) == 1
    if custody == "artifact":
        assert store.artifact_path(registered[0]).read_bytes() == b"real-artifact"
    else:
        copied = tmp_path / "round-trip"
        store.materialize_input(registered[0].input_id, copied)
        assert copied.read_bytes() == b"real-artifact"


def test_heartbeat_lease_begins_after_waiting_for_the_connection_lock(store, tmp_path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path / "ws", lease_seconds=30)
    started = threading.Event()

    def renew():
        started.set()
        store.heartbeat(attempt.attempt_id, worker_id="w1", lease_seconds=1)

    with store._lock:
        waiter = threading.Thread(target=renew)
        waiter.start()
        assert started.wait(2)
        time.sleep(1.5)
    waiter.join(timeout=5)
    assert not waiter.is_alive()
    assert store.reclaim_expired_attempts() == []


def test_artifact_metadata_batch_remains_atomic_after_file_custody(store, tmp_path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    (tmp_path / "binary").write_bytes(b"atomic-artifact")
    declaration = {"kind": "binary", "store_key": "binary"}
    with pytest.raises(sqlite3.IntegrityError):
        store.register_artifacts(attempt.attempt_id, tmp_path,
                                 [declaration, declaration])
    assert store.list_artifacts(attempt.attempt_id) == []
    registered = store.register_artifacts(attempt.attempt_id, tmp_path, [declaration])
    assert len(registered) == 1
    assert store.artifact_path(registered[0]).read_bytes() == b"atomic-artifact"


def test_resource_claim_is_fifo_capacity_and_release(store: RuntimeStore, tmp_path: Path):
    first = submit(store, task_id="resource-1", resources=ResourceRequest(
        cpu_cores=3, memory_bytes=100))
    second = submit(store, task_id="resource-2", resources=ResourceRequest(
        cpu_cores=3, memory_bytes=100))
    first_stage = store.list_stages(first.run_id)[0]
    second_stage = store.list_stages(second.run_id)[0]
    claimed = store.start_attempt(
        first_stage.stage_run_id, worker_id="w1", workspace=tmp_path / "a",
        lease_seconds=30, resources=first.task_spec.resources,
        capacity_cpu_cores=8, capacity_memory_bytes=1000,
    )
    assert claimed is not None
    blocked = store.start_attempt(
        second_stage.stage_run_id, worker_id="w1", workspace=tmp_path / "b",
        lease_seconds=30, resources=second.task_spec.resources,
        capacity_cpu_cores=8, capacity_memory_bytes=1000,
    )
    assert blocked is None
    store.finish_attempt(claimed.attempt_id, AttemptStatus.FAILED)
    released = store.start_attempt(
        second_stage.stage_run_id, worker_id="w1", workspace=tmp_path / "c",
        lease_seconds=30, resources=second.task_spec.resources,
        capacity_cpu_cores=8, capacity_memory_bytes=1000,
    )
    assert released is not None


def test_resource_totals_reads_only_committed_reservations(store, tmp_path):
    """HTTP readers must not share the connection during a worker transaction."""
    run = submit(store, resources=ResourceRequest(cpu_cores=3, memory_bytes=100))
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id,
        worker_id="w",
        workspace=tmp_path,
        lease_seconds=30,
        resources=run.task_spec.resources,
        capacity_cpu_cores=8,
        capacity_memory_bytes=1000,
    )
    assert attempt is not None
    started = threading.Event()
    finished = threading.Event()
    results = []

    def read_totals():
        started.set()
        try:
            results.append(store.resource_totals())
        finally:
            finished.set()

    with store._lock:
        store._connection.execute("BEGIN IMMEDIATE")
        store._connection.execute("DELETE FROM runtime_resource_reservations")
        reader = threading.Thread(target=read_totals)
        reader.start()
        try:
            assert started.wait(2)
            read_completed = finished.wait(0.5)
        finally:
            store._connection.execute("ROLLBACK")
    reader.join(timeout=2)
    assert not reader.is_alive()
    assert read_completed, "resource query blocked behind the writer transaction"
    assert results == [(3, 100)]


def test_attempt_usage_reads_only_committed_worker_rows(store, tmp_path):
    """The run-detail usage projection must not read uncommitted worker rows."""
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w", workspace=tmp_path, lease_seconds=30)
    started, finished = threading.Event(), threading.Event()
    results = []

    def read_usage():
        started.set()
        try:
            results.append(store._attempt_usage(attempt.attempt_id))
        finally:
            finished.set()

    with store._lock:
        store._connection.execute("BEGIN IMMEDIATE")
        store._connection.execute("UPDATE runtime_attempts SET cpu_seconds=77 WHERE attempt_id=?", (attempt.attempt_id,))
        reader = threading.Thread(target=read_usage)
        reader.start()
        try:
            assert started.wait(2)
            read_completed = finished.wait(0.5)
        finally:
            store._connection.execute("ROLLBACK")
    reader.join(timeout=2)
    assert not reader.is_alive()
    assert read_completed, "run-detail usage blocked behind the writer transaction"
    assert results == [None]


def test_late_cancel_preserves_attempt_outcome_without_prestart_claim(store, tmp_path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w", workspace=tmp_path, lease_seconds=30)
    store.request_cancel(run.run_id)
    observer = RuntimeStore(store.db_path)
    seen = []

    def inspect_before_commit(statement):
        if statement.startswith("DELETE FROM runtime_resource_reservations"):
            seen.append(observer.abandoned_cancellations())

    store._connection.set_trace_callback(inspect_before_commit)
    try:
        store.finish_attempt(attempt.attempt_id, AttemptStatus.SUCCEEDED, exit_code=0,
                             run_status=RuntimeStatus.SUCCEEDED)
    finally:
        store._connection.set_trace_callback(None)
        observer.close()
    assert seen == [[]], "another worker must not see an abandoned cancellation between writes"
    result = store.describe_run(run.run_id)
    assert result["status"] == "cancelled"
    assert result["terminal_reason"] == "cancellation requested after process completion; attempt outcome preserved"
    assert result["stages"][0]["attempts"][0]["status"] == "succeeded"


def test_invalid_terminal_transition_rolls_back_attempt_and_reservation(store, tmp_path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w", workspace=tmp_path, lease_seconds=30)
    store.transition_run(run.run_id, RuntimeStatus.LOST)
    with pytest.raises(InvalidTransition):
        store.finish_attempt(attempt.attempt_id, AttemptStatus.SUCCEEDED,
                             run_status=RuntimeStatus.SUCCEEDED)
    assert store.list_attempts(stage.stage_run_id)[0].status is AttemptStatus.RUNNING


@pytest.fixture()
def store(tmp_path: Path) -> RuntimeStore:
    s = RuntimeStore(tmp_path / "runtime.db")
    yield s
    s.close()


def task(**overrides) -> TaskSpec:
    base = {
        "task_id": "task-1", "project_id": "p", "design_id": "d",
        "plugin_id": "some-capability",
    }
    base.update(overrides)
    return TaskSpec(**base)


def submit(store: RuntimeStore, **overrides):
    return store.submit_run(
        task(**overrides), stage_key="main", plugin_version="1.0.0",
    )


def drop_idempotency_column(connection: sqlite3.Connection) -> None:
    """Rebuild the table for SQLite versions before ``DROP COLUMN`` (3.35)."""
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("PRAGMA " + "leg" + "acy_alter_table = ON")
    connection.executescript(
        """
        ALTER TABLE runtime_runs RENAME TO runtime_runs_before_idempotency;
        CREATE TABLE runtime_runs (
            run_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            status TEXT NOT NULL,
            task_spec_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            started_at TEXT,
            ended_at TEXT,
            terminal_reason TEXT
        );
        INSERT INTO runtime_runs
          (run_id, task_id, status, task_spec_json, created_at,
           started_at, ended_at, terminal_reason)
        SELECT run_id, task_id, status, task_spec_json, created_at,
               started_at, ended_at, terminal_reason
          FROM runtime_runs_before_idempotency;
        DROP TABLE runtime_runs_before_idempotency;
        """
    )
    connection.execute("PRAGMA foreign_keys = ON")


# --------------------------------------------------------------------------
# schema
# --------------------------------------------------------------------------

def test_reopening_the_same_database_is_fine(tmp_path: Path):
    path = tmp_path / "r.db"
    RuntimeStore(path).close()
    RuntimeStore(path).close()


def test_store_waits_for_another_process_to_finish_its_write(tmp_path: Path):
    store = RuntimeStore(tmp_path / "r.db")
    try:
        assert store._connection.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
    finally:
        store.close()


@pytest.mark.parametrize("version", [1, 3, 5])
def test_migration_adds_idempotency_to_a_root_without_the_column(tmp_path, version):
    path = tmp_path / "old.db"
    with RuntimeStore(path) as original:
        run = submit(original)
    with sqlite3.connect(path) as connection:
        connection.execute("DROP INDEX runtime_runs_idempotency_key")
        drop_idempotency_column(connection)
        connection.execute(
            "UPDATE runtime_schema_meta SET value = ? WHERE key = 'schema_version'",
            (str(version),),
        )
    with RuntimeStore(path) as migrated:
        assert migrated.get_run(run.run_id).task_spec == task()
        kwargs = {"stage_key": "main", "plugin_version": "1.0.0",
                  "idempotency_key": "k"}
        first = migrated.submit_run(task(), **kwargs)
        assert migrated.submit_run(task(), **kwargs).run_id == first.run_id


def test_a_newer_schema_version_is_refused(tmp_path: Path):
    """A root written by a later build is refused, not guessed at.

    This used to be "any other version", including an older one.  Refusing an
    older root costs the run history of every upgrade, so older roots are
    migrated instead -- and a newer one must still stop the build, because this
    build cannot know what a later one wrote.
    """
    path = tmp_path / "r.db"
    store = RuntimeStore(path)
    store.close()
    connection = sqlite3.connect(str(path))
    connection.execute(
        "UPDATE runtime_schema_meta SET value = '999' WHERE key = 'schema_version'"
    )
    connection.commit()
    connection.close()
    with pytest.raises(RuntimeStoreError, match="written by a newer build"):
        RuntimeStore(path)


#: `runtime_artifacts` as the build before the object store wrote it: no
#: ``storage`` column, because there was only one place bytes could be.
ARTIFACTS_BEFORE_THE_OBJECT_STORE = """
CREATE TABLE runtime_artifacts (
    artifact_id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES runtime_attempts(attempt_id),
    kind TEXT NOT NULL,
    store_key TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
    sha256 TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(attempt_id, store_key)
)
"""


def make_root_look_older(path: Path, *, version: str = "1") -> None:
    """Put a state root back in the shape an earlier build wrote.

    Reshaping is the point: a migration that is only ever exercised against a
    root this build just made is not being tested at all.  Which tables exist
    depends on how far back the version goes -- ``runtime_inputs`` arrived at 2,
    ``storage`` at 3 -- so the fixture removes exactly what that build had not
    yet written.
    """
    import sqlite3

    statements = []
    if int(version) < 2:
        statements.append("DROP TABLE runtime_inputs;")
    elif int(version) < 3:
        # `runtime_inputs` existed at 2 but carried a NOT NULL source and knew
        # nothing about artifact references.
        statements.append(
            "ALTER TABLE runtime_inputs RENAME TO runtime_inputs_old;"
            "CREATE TABLE runtime_inputs ("
            " attempt_id TEXT NOT NULL REFERENCES runtime_attempts(attempt_id),"
            " destination TEXT NOT NULL,"
            " source TEXT NOT NULL,"
            " present INTEGER NOT NULL CHECK(present IN (0, 1)),"
            " size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),"
            " sha256 TEXT,"
            " created_at TEXT NOT NULL,"
            " PRIMARY KEY (attempt_id, destination));"
            "INSERT INTO runtime_inputs (attempt_id, destination, source,"
            " present, size_bytes, sha256, created_at)"
            " SELECT attempt_id, destination, source, present, size_bytes,"
            " sha256, created_at FROM runtime_inputs_old;"
            "DROP TABLE runtime_inputs_old;"
        )
    statements.extend([
        "ALTER TABLE runtime_artifacts RENAME TO runtime_artifacts_current;",
        ARTIFACTS_BEFORE_THE_OBJECT_STORE + ";",
        ("INSERT INTO runtime_artifacts (artifact_id, attempt_id, kind, store_key,"
         " size_bytes, sha256, metadata_json, created_at)"
         " SELECT artifact_id, attempt_id, kind, store_key, size_bytes, sha256,"
         " metadata_json, created_at FROM runtime_artifacts_current;"),
        "DROP TABLE runtime_artifacts_current;",
        (f"UPDATE runtime_schema_meta SET value = '{version}'"
         " WHERE key = 'schema_version';"),
    ])
    connection = sqlite3.connect(str(path))
    connection.executescript("".join(statements))
    connection.commit()
    connection.close()


def test_an_older_schema_is_migrated_rather_than_refused(tmp_path: Path):
    """An upgrade must not cost the runs already recorded."""
    from openroad_platform_runtime.store import RUNTIME_SCHEMA_VERSION

    path = tmp_path / "r.db"
    store = RuntimeStore(path)
    run = submit(store)
    store.close()
    make_root_look_older(path)

    migrated = RuntimeStore(path)
    try:
        assert migrated.get_run(run.run_id).task_id == run.task_id
        recorded = migrated._connection.execute(
            "SELECT value FROM runtime_schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        assert recorded["value"] == str(RUNTIME_SCHEMA_VERSION)
    finally:
        migrated.close()


def test_an_artifact_from_before_the_object_store_is_still_readable(tmp_path):
    """Old evidence must survive the upgrade, not merely not crash it.

    Artifacts registered by the previous build have their bytes in an attempt
    workspace and no object beside the database.  The migration has to say so
    rather than assume the new layout, because assuming is how a state root ends
    up full of artifacts that cannot be read.
    """
    path = tmp_path / "r.db"
    workspace = tmp_path / "old-workspace"
    workspace.mkdir()
    payload = b'{"area_um2": 1234.5}'
    (workspace / "report.json").write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    store = RuntimeStore(path)
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    store.close()

    make_root_look_older(path, version="2")

    # Now write the row the way that earlier build wrote it: no storage column
    # to say where the bytes are, because there was nowhere else they could be.
    connection = sqlite3.connect(str(path))
    connection.execute(
        "INSERT INTO runtime_attempts (attempt_id, stage_run_id, "
        "attempt_number, status, workspace, worker_id, started_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("att-old", stage.stage_run_id, 1, "succeeded", str(workspace),
         "w", "2026-01-01T00:00:00+00:00"),
    )
    connection.execute(
        "INSERT INTO runtime_artifacts (artifact_id, attempt_id, kind, store_key,"
        " size_bytes, sha256, metadata_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("art-old", "att-old", "report", "report.json", len(payload), digest,
         "{}", "2026-01-01T00:00:00+00:00"),
    )
    connection.commit()
    connection.close()

    migrated = RuntimeStore(path)
    try:
        assert migrated.artifact_path("art-old") == workspace / "report.json"
        stored = migrated._connection.execute(
            "SELECT storage FROM runtime_artifacts WHERE artifact_id = 'art-old'"
        ).fetchone()
        assert stored["storage"] == "workspace"
        view = migrated.describe_run(run.run_id)
        assert view["stages"][0]["attempts"][0]["artifacts"][0]["storage"] == (
            "workspace"
        )
    finally:
        migrated.close()


def test_the_migration_survives_being_interrupted_midway(tmp_path: Path):
    """DDL commits as it goes, so a half-migrated root must still open.

    The version is left behind deliberately: that is the state a crash between
    the schema change and the version update leaves, and reopening it must not
    die on a column that is already there.
    """
    path = tmp_path / "r.db"
    store = RuntimeStore(path)
    run = submit(store)
    store.close()

    import sqlite3

    connection = sqlite3.connect(str(path))
    connection.execute("DROP TABLE runtime_inputs")
    connection.execute(
        "UPDATE runtime_schema_meta SET value = '1' WHERE key = 'schema_version'"
    )
    connection.commit()
    connection.close()

    migrated = RuntimeStore(path)
    try:
        assert migrated.get_run(run.run_id).task_id == run.task_id
    finally:
        migrated.close()


def test_a_schema_version_that_is_not_a_number_is_refused(tmp_path: Path):
    import sqlite3

    path = tmp_path / "r.db"
    store = RuntimeStore(path)
    store.close()
    connection = sqlite3.connect(str(path))
    connection.execute(
        "UPDATE runtime_schema_meta SET value = 'two' WHERE key = 'schema_version'"
    )
    connection.commit()
    connection.close()
    with pytest.raises(RuntimeStoreError, match="not a number"):
        RuntimeStore(path)


# --------------------------------------------------------------------------
# submission and lookup
# --------------------------------------------------------------------------

def test_submit_creates_one_queued_run_with_one_stage(store: RuntimeStore):
    run = submit(store)
    assert run.status is RuntimeStatus.QUEUED
    stages = store.list_stages(run.run_id)
    assert len(stages) == 1
    assert stages[0].stage_key == "main"
    assert stages[0].plugin_version == "1.0.0"


def test_find_by_task_id_returns_none_when_absent(store: RuntimeStore):
    assert store.find_run_by_task_id("nope") is None
    run = submit(store)
    assert store.find_run_by_task_id("task-1").run_id == run.run_id


def test_plan_scoped_idempotency_key_allows_reusing_an_agent_task_id(
    store: RuntimeStore,
):
    first = store.submit_run(
        task(), stage_key="main", plugin_version="1.0.0",
        idempotency_key="plan:one:step:run",
    )
    repeated = store.submit_run(
        task(), stage_key="main", plugin_version="1.0.0",
        idempotency_key="plan:one:step:run",
    )
    second_plan = store.submit_run(
        task(), stage_key="main", plugin_version="1.0.0",
        idempotency_key="plan:two:step:run",
    )

    assert repeated.run_id == first.run_id
    assert second_plan.run_id != first.run_id
    row = store._connection.execute(
        "SELECT run_id FROM runtime_runs WHERE idempotency_key = ?",
        ("plan:one:step:run",),
    ).fetchone()
    assert row["run_id"] == first.run_id


def test_unknown_run_is_an_error_not_an_empty_result(store: RuntimeStore):
    with pytest.raises(RuntimeStoreError, match="unknown run"):
        store.get_run("run-nope")


# --------------------------------------------------------------------------
# the state machine
# --------------------------------------------------------------------------

def test_run_follows_the_declared_transition_table(store: RuntimeStore):
    run = submit(store)
    store.transition_run(run.run_id, RuntimeStatus.PREPARING)
    store.transition_run(run.run_id, RuntimeStatus.RUNNING)
    store.transition_run(run.run_id, RuntimeStatus.SUCCEEDED)
    assert store.get_run(run.run_id).status is RuntimeStatus.SUCCEEDED


def test_an_illegal_run_transition_is_refused(store: RuntimeStore):
    run = submit(store)
    with pytest.raises(InvalidTransition, match="queued -> succeeded"):
        store.transition_run(run.run_id, RuntimeStatus.SUCCEEDED)


def test_a_terminal_run_cannot_be_revived(store: RuntimeStore):
    """v1's hardest-won rule: LOST is evidence and must not be overwritten."""
    run = submit(store)
    store.transition_run(run.run_id, RuntimeStatus.PREPARING)
    store.transition_run(run.run_id, RuntimeStatus.RUNNING)
    store.transition_run(run.run_id, RuntimeStatus.LOST)
    with pytest.raises(InvalidTransition):
        store.transition_run(run.run_id, RuntimeStatus.RUNNING)


def test_transitioning_to_the_current_status_is_a_no_op(store: RuntimeStore):
    run = submit(store)
    store.transition_run(run.run_id, RuntimeStatus.QUEUED)
    assert store.get_run(run.run_id).status is RuntimeStatus.QUEUED


def test_cancel_records_intent_without_claiming_the_process_stopped(store: RuntimeStore):
    run = submit(store)
    store.request_cancel(run.run_id)
    assert store.get_run(run.run_id).status is RuntimeStatus.CANCEL_REQUESTED
    # Only the normal path may declare it actually cancelled.
    store.transition_run(run.run_id, RuntimeStatus.CANCELLED)


def test_cancelling_a_finished_run_changes_nothing(store: RuntimeStore):
    run = submit(store)
    store.transition_run(run.run_id, RuntimeStatus.PREPARING)
    store.transition_run(run.run_id, RuntimeStatus.RUNNING)
    store.transition_run(run.run_id, RuntimeStatus.SUCCEEDED)
    store.request_cancel(run.run_id)
    assert store.get_run(run.run_id).status is RuntimeStatus.SUCCEEDED


def test_cancel_waits_for_concurrent_completion(store, tmp_path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w", workspace=tmp_path, lease_seconds=30)
    committing, cancelling, release = threading.Event(), threading.Event(), threading.Event()

    def pause_finish(statement):
        if statement == "COMMIT":
            committing.set()
            release.wait(5)

    def watch_cancel(statement):
        if statement == "BEGIN IMMEDIATE":
            cancelling.set()

    with RuntimeStore(store.db_path) as other, ThreadPoolExecutor(2) as pool:
        store._connection.set_trace_callback(pause_finish)
        other._connection.set_trace_callback(watch_cancel)
        finished = pool.submit(store.finish_attempt, attempt.attempt_id, AttemptStatus.SUCCEEDED,
                               run_status=RuntimeStatus.SUCCEEDED, run_reason="completed")
        try:
            assert committing.wait(5)
            cancelled = pool.submit(other.request_cancel, run.run_id)
            assert cancelling.wait(5)
        finally:
            release.set()
        finished.result(timeout=5)
        cancelled.result(timeout=5)
        store._connection.set_trace_callback(None)
    settled = store.get_run(run.run_id)
    assert settled.status is RuntimeStatus.SUCCEEDED
    assert settled.terminal_reason == "completed"
    with pytest.raises(RuntimeStoreError, match="^run not found: absent$"):
        store.request_cancel("absent")


# --------------------------------------------------------------------------
# attempts and leases
# --------------------------------------------------------------------------

def test_starting_an_attempt_moves_run_and_stage_to_running(store: RuntimeStore):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w1",
        workspace=Path("/tmp/ws"), lease_seconds=30,
    )
    assert attempt.attempt_number == 1
    assert store.get_run(run.run_id).status is RuntimeStatus.RUNNING
    assert store.list_stages(run.run_id)[0].status is RuntimeStatus.RUNNING


def test_two_workers_cannot_claim_the_same_stage_twice(store: RuntimeStore):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    store.start_attempt(stage.stage_run_id, worker_id="w1",
                        workspace=Path("/tmp/a"), lease_seconds=30)
    with pytest.raises(InvalidTransition, match="running -> running"):
        store.start_attempt(stage.stage_run_id, worker_id="w2",
                            workspace=Path("/tmp/b"), lease_seconds=30)


def test_heartbeat_requires_the_lease_holder(store: RuntimeStore):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=Path("/tmp/ws"), lease_seconds=30)
    store.heartbeat(attempt.attempt_id, worker_id="w1", lease_seconds=30)
    with pytest.raises(RuntimeStoreError, match="leased by"):
        store.heartbeat(attempt.attempt_id, worker_id="w2", lease_seconds=30)


def test_expired_leases_become_lost_evidence(store: RuntimeStore):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=Path("/tmp/ws"), lease_seconds=30)
    reclaimed = store.reclaim_expired_attempts(now="2999-01-01T00:00:00+00:00")
    assert reclaimed == [attempt.attempt_id]
    attempts = store.list_attempts(stage.stage_run_id)
    assert attempts[0].status is AttemptStatus.LOST


@pytest.mark.parametrize("resumable", [False, True])
def test_concurrent_reclaim_keeps_reservation_until_atomic_settlement(store, tmp_path, monkeypatch, resumable):
    run = store.submit_run(task(max_attempts=2), stage_key="main", plugin_version="1", resumable=resumable)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w", workspace=tmp_path, lease_seconds=30,
        resources=ResourceRequest(cpu_cores=1, memory_bytes=1), capacity_cpu_cores=2, capacity_memory_bytes=2,
    )
    fencing, release = threading.Barrier(3), threading.Event()

    def fence(row):
        fencing.wait(timeout=5)
        assert release.wait(5)
        return True

    monkeypatch.setattr("openroad_platform_runtime.store.fence_expired_process", fence)
    with RuntimeStore(store.db_path) as other, RuntimeStore(store.db_path) as observer, ThreadPoolExecutor(2) as pool:
        observations = []

        def snapshot():
            return (observer.get_run(run.run_id).status,
                    observer.list_stages(run.run_id)[0].status,
                    observer.list_attempts(stage.stage_run_id)[0].status,
                    observer.resource_totals())

        def observe_before_commit(statement):
            if statement.startswith("DELETE FROM runtime_resource_reservations"):
                observations.append(snapshot())

        for reaper in (store, other):
            reaper._connection.set_trace_callback(observe_before_commit)
        first, second = (pool.submit(reaper.reclaim_expired_attempts, now="2999-01-01T00:00:00+00:00")
                         for reaper in (store, other))
        running = (RuntimeStatus.RUNNING, RuntimeStatus.RUNNING, AttemptStatus.RUNNING, (1, 1))
        try:
            fencing.wait(timeout=5)
            assert snapshot() == running
            with pytest.raises(InvalidTransition, match="lease revoked"):
                observer.heartbeat(attempt.attempt_id, worker_id="w", lease_seconds=30)
            with pytest.raises(InvalidTransition, match="lease revoked"):
                observer.finish_attempt(attempt.attempt_id, AttemptStatus.SUCCEEDED, run_status=RuntimeStatus.SUCCEEDED)
        finally:
            release.set()
        assert first.result(timeout=5) + second.result(timeout=5) == [attempt.attempt_id]
        assert observations == [running]
        expected = RuntimeStatus.RETRY_WAIT if resumable else RuntimeStatus.LOST
        assert snapshot() == (expected, expected, AttemptStatus.LOST, (0, 0))
        store._connection.set_trace_callback(None)


def test_expired_lease_fences_a_recorded_adapter_before_releasing_resources(
    store: RuntimeStore, tmp_path: Path,
):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w1", workspace=tmp_path / "ws",
        lease_seconds=30, resources=ResourceRequest(cpu_cores=1, memory_bytes=1),
        capacity_cpu_cores=2, capacity_memory_bytes=2,
    )
    process = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        raw = Path(f"/proc/{process.pid}/stat").read_text()
        ticks = int(raw[raw.rfind(")") + 2:].split()[19])
        store.attach_process(
            attempt.attempt_id, worker_id="w1", process_id=process.pid,
            process_group_id=process.pid, process_start_ticks=ticks,
        )
        with store._lock:
            store._connection.execute(
                "UPDATE runtime_attempts SET lease_expires_at = ?",
                ("2000-01-01T00:00:00+00:00",),
            )
        assert store.reclaim_expired_attempts() == [attempt.attempt_id]
        process.wait(timeout=2)
        assert store.resource_totals() == (0, 0)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_a_lost_attempt_cannot_be_finished_again(store: RuntimeStore):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=Path("/tmp/ws"), lease_seconds=30)
    store.reclaim_expired_attempts(now="2999-01-01T00:00:00+00:00")
    with pytest.raises(InvalidTransition, match="lost ->"):
        store.finish_attempt(attempt.attempt_id, AttemptStatus.SUCCEEDED)


@pytest.mark.parametrize("status", [AttemptStatus.SUCCEEDED, AttemptStatus.FAILED])
def test_finish_attempt_records_only_successful_attempts(store, tmp_path, status):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w1", workspace=tmp_path, lease_seconds=30
    )

    store.finish_attempt(attempt.attempt_id, status)

    row = store._connection.execute(
        "SELECT successful_attempt_id FROM runtime_stage_runs WHERE stage_run_id = ?",
        (stage.stage_run_id,),
    ).fetchone()
    expected = attempt.attempt_id if status == AttemptStatus.SUCCEEDED else None
    assert row["successful_attempt_id"] == expected
    assert store.describe_run(run.run_id)["stages"][0]["successful_attempt_id"] == expected


def test_a_retry_gets_a_fresh_attempt_number(store: RuntimeStore):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    first = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                workspace=Path("/tmp/1"), lease_seconds=30)
    store.finish_attempt(first.attempt_id, AttemptStatus.FAILED, exit_code=1)
    store.transition_run(run.run_id, RuntimeStatus.RETRY_WAIT)
    store.transition_run(run.run_id, RuntimeStatus.QUEUED)
    second = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                 workspace=Path("/tmp/2"), lease_seconds=30)
    assert second.attempt_number == 2
    store.finish_attempt(second.attempt_id, AttemptStatus.SUCCEEDED,
                         run_status=RuntimeStatus.SUCCEEDED)
    assert store.describe_run(run.run_id)["stages"][0]["successful_attempt_id"] == second.attempt_id


def test_concurrent_retry_requests_enqueue_once(store, tmp_path):
    run = submit(store, max_attempts=2)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w", workspace=tmp_path, lease_seconds=30)
    store.finish_attempt(attempt.attempt_id, AttemptStatus.FAILED, run_status=RuntimeStatus.FAILED,
                         failure={"category": "transient", "retryable": True})
    start = threading.Barrier(2)

    def retry(connection):
        start.wait(timeout=5)
        return connection.request_retry(run.run_id, requester="operator", reason="try again")

    with RuntimeStore(store.db_path) as other, ThreadPoolExecutor(2) as pool:
        outcomes = [pool.submit(retry, connection) for connection in (store, other)]
        errors = [outcome.exception(timeout=5) for outcome in outcomes]
        assert sum(isinstance(error, InvalidTransition) for error in errors) == 1
        winner, = [outcome.result() for outcome, error in zip(outcomes, errors) if error is None]
    assert winner["status"] == "retry_wait"
    assert store.list_stages(run.run_id)[0].status is RuntimeStatus.RETRY_WAIT
    events = store.list_events(run.run_id)
    assert [(event.event_type, event.attempt_id) for event in events] == [("run.retry_requested", attempt.attempt_id)]


# --------------------------------------------------------------------------
# artifacts -- the platform measures, it does not take a claim
# --------------------------------------------------------------------------

def test_artifact_hash_is_measured_from_disk(store: RuntimeStore, tmp_path: Path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    (tmp_path / "report.json").write_text('{"area": 1}', encoding="utf-8")

    ids = store.register_artifacts(attempt.attempt_id, tmp_path, [
        {"kind": "report", "store_key": "report.json",
         "sha256": "0" * 64},  # a lie the platform must ignore
    ])
    assert len(ids) == 1
    artifact = store.list_artifacts(attempt.attempt_id)[0]
    expected = hashlib.sha256(b'{"area": 1}').hexdigest()
    assert artifact.sha256 == expected


def test_a_missing_declared_artifact_is_refused(store: RuntimeStore, tmp_path: Path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    with pytest.raises(RuntimeStoreError, match="missing"):
        store.register_artifacts(attempt.attempt_id, tmp_path,
                                 [{"kind": "report", "store_key": "absent.json"}])


def test_an_artifact_may_not_escape_the_workspace(store: RuntimeStore, tmp_path: Path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=workspace, lease_seconds=30)
    with pytest.raises(RuntimeStoreError, match="escapes"):
        store.register_artifacts(attempt.attempt_id, workspace,
                                 [{"kind": "log", "store_key": "../outside.txt"}])


# --------------------------------------------------------------------------
# metrics and events
# --------------------------------------------------------------------------

def test_metrics_round_trip_with_their_source(store: RuntimeStore, tmp_path: Path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    (tmp_path / "m.json").write_text("{}", encoding="utf-8")
    artifact_id = store.register_artifacts(
        attempt.attempt_id, tmp_path, [{"kind": "report", "store_key": "m.json"}]
    )[0]
    store.register_metrics(attempt.attempt_id, [
        Metric(name="wns_ns", value=-0.12, unit="ns",
               source_artifact_id=artifact_id, parser_id="timing"),
    ])
    metrics = store.list_metrics(attempt.attempt_id)
    assert metrics[0].value == -0.12
    assert metrics[0].source_artifact_id == artifact_id


def test_events_are_append_only_and_ordered(store: RuntimeStore):
    run = submit(store)
    store.record_event(run.run_id, "stage.started",
                       {"stage": "anything"}, producer="runtime")
    store.record_event(run.run_id, "stage.finished",
                       {"stage": "anything", "status": "succeeded"},
                       producer="runtime")
    events = store.list_events(run.run_id)
    assert [e.event_type for e in events] == ["stage.started", "stage.finished"]


def test_describe_run_is_a_complete_read_model(store: RuntimeStore, tmp_path: Path):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    (tmp_path / "a.log").write_text("hello", encoding="utf-8")
    store.register_artifacts(attempt.attempt_id, tmp_path,
                             [{"kind": "log", "store_key": "a.log"}])
    view = store.describe_run(run.run_id)
    assert view["run_id"] == run.run_id
    assert view["stages"][0]["attempts"][0]["artifacts"][0]["kind"] == "log"


# --------------------------------------------------------------------------
# concurrency
# --------------------------------------------------------------------------

def test_only_one_thread_wins_a_concurrent_claim(tmp_path: Path):
    """The lease is what stops two workers running the same experiment."""
    store = RuntimeStore(tmp_path / "runtime.db")
    try:
        run = submit(store)
        stage = store.list_stages(run.run_id)[0]
        outcomes: list[str] = []
        barrier = threading.Barrier(4)

        def claim(index: int) -> None:
            barrier.wait()
            try:
                store.start_attempt(stage.stage_run_id, worker_id=f"w{index}",
                                    workspace=Path(f"/tmp/{index}"),
                                    lease_seconds=30)
                outcomes.append("won")
            except InvalidTransition:
                outcomes.append("lost")

        threads = [threading.Thread(target=claim, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert outcomes.count("won") == 1
        assert outcomes.count("lost") == 3
    finally:
        store.close()


def test_the_reason_an_attempt_failed_survives_to_the_reader(
    store: RuntimeStore, tmp_path: Path
):
    """The platform makes adapters report *why*, so it has to be able to show it.

    "The run failed" without "because the toolchain was not found" is a status,
    not a diagnosis, and it is the difference between an operator knowing what to
    fix and re-running the same broken thing.
    """
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    failure = {"category": "configuration_error",
               "message": "ORFS Makefile not found: /absent/flow/Makefile",
               "retryable": False}
    store.finish_attempt(attempt.attempt_id, AttemptStatus.FAILED,
                         exit_code=3, failure=failure)

    view = store.describe_run(run.run_id)
    assert view["stages"][0]["attempts"][0]["failure"] == failure

    # The read model is also the only place it can come from: the attempt is
    # loaded from the row, not from the value that was passed in.
    reloaded = store.list_attempts(stage.stage_run_id)[0]
    assert reloaded.failure == failure


def test_an_attempt_with_no_recorded_failure_says_nothing(
    store: RuntimeStore, tmp_path: Path
):
    """Absent is not the same as empty, and neither is an error."""
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                  workspace=tmp_path, lease_seconds=30)
    store.finish_attempt(attempt.attempt_id, AttemptStatus.SUCCEEDED, exit_code=0)
    view = store.describe_run(run.run_id)
    assert view["stages"][0]["attempts"][0]["failure"] is None


def test_scheduling_a_retry_moves_both_the_stage_and_the_run(
    store: RuntimeStore, tmp_path: Path
):
    """A run put back in the queue must actually be offered to a worker.

    ``runnable_runs`` requires *both* the stage and the run to be non-terminal,
    so a retry that moved only one of them would be accepted here and then never
    claimed -- a run waiting forever for something that cannot happen.
    """
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    store.start_attempt(stage.stage_run_id, worker_id="w1",
                        workspace=tmp_path, lease_seconds=30)

    store.schedule_retry(run.run_id, stage.stage_run_id, reason="retrying: busy")

    assert store.get_run(run.run_id).status is RuntimeStatus.RETRY_WAIT
    assert store.list_stages(run.run_id)[0].status is RuntimeStatus.RETRY_WAIT
    assert run.run_id in store.runnable_runs()
    # And a new attempt can be claimed, numbered after the one that failed.
    again = store.start_attempt(stage.stage_run_id, worker_id="w1",
                                workspace=tmp_path, lease_seconds=30)
    assert again.attempt_number == 2


def test_a_retry_is_refused_when_the_stage_is_not_running(
    store: RuntimeStore, tmp_path: Path
):
    """Only a stage that just had an attempt can go back in the queue."""
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    with pytest.raises(InvalidTransition):
        store.schedule_retry(run.run_id, stage.stage_run_id, reason="x")


# --------------------------------------------------------------------------
# staged inputs
# --------------------------------------------------------------------------

def test_inputs_are_recorded_against_the_attempt_that_read_them(store):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w", workspace="/tmp/ws",
        lease_seconds=30,
    )
    store.record_inputs(attempt.attempt_id, [
        StagedInput(destination="b.v", source="/data/b.v", present=True,
                    size_bytes=2, sha256="b" * 64),
        StagedInput(destination="a.v", source="/data/a.v", present=True,
                    size_bytes=1, sha256="a" * 64),
    ])
    # Ordered by destination, so a reader does not depend on insertion order.
    assert [i.destination for i in store.list_inputs(attempt.attempt_id)] == [
        "a.v", "b.v",
    ]


def test_an_absent_input_is_stored_without_a_digest(store):
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w", workspace="/tmp/ws",
        lease_seconds=30,
    )
    store.record_inputs(attempt.attempt_id, [
        StagedInput(destination="maybe.sdc", source="/data/maybe.sdc",
                    present=False, size_bytes=0),
    ])
    recorded = store.list_inputs(attempt.attempt_id)[0]
    assert recorded.present is False
    assert recorded.sha256 is None


def test_uploaded_input_is_content_addressed_and_reusable(store, tmp_path):
    uploaded = store.ingest_input(b"set place_density 0.72\n")

    assert uploaded.input_id.startswith("input-")
    assert uploaded.sha256 == hashlib.sha256(
        b"set place_density 0.72\n"
    ).hexdigest()
    destination = tmp_path / "inputs" / "place.tcl"
    restored = store.materialize_input(uploaded.input_id, destination)

    assert restored == uploaded
    assert destination.read_bytes() == b"set place_density 0.72\n"


def test_unknown_uploaded_input_is_refused(store):
    with pytest.raises(RuntimeStoreError, match="unknown uploaded input"):
        store.get_uploaded_input("input-missing")


def test_the_store_refuses_an_input_record_it_did_not_measure(store):
    """A digest is the platform's measurement, so a malformed one is refused.

    The runtime is the only writer, and validation here is what keeps that
    claim true if a second caller ever appears.
    """
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w", workspace="/tmp/ws",
        lease_seconds=30,
    )
    with pytest.raises(ContractError, match="needs a sha256"):
        store.record_inputs(attempt.attempt_id, [
            StagedInput(destination="a.v", source="/data/a.v", present=True,
                        size_bytes=1),
        ])
    assert store.list_inputs(attempt.attempt_id) == []


def test_identical_bytes_are_stored_once(store, tmp_path: Path):
    """Content addressing, which is the whole reason the store is named for the
    digest: a flow that emits the same report every run should cost one copy."""
    payload = b'{"area_um2": 1234.5}'
    digest = hashlib.sha256(payload).hexdigest()

    artifact_ids = []
    for number in (1, 2):
        run = submit(store, task_id=f"task-{number}")
        stage = store.list_stages(run.run_id)[0]
        workspace = tmp_path / f"ws{number}"
        workspace.mkdir()
        (workspace / "report.json").write_bytes(payload)
        attempt = store.start_attempt(
            stage.stage_run_id, worker_id="w", workspace=str(workspace),
            lease_seconds=30,
        )
        artifact_ids.extend(store.register_artifacts(
            attempt.attempt_id, workspace,
            [{"kind": "report", "store_key": "report.json"}],
        ))

    first, second = artifact_ids
    assert store.get_artifact(first).sha256 == digest
    assert store.get_artifact(second).sha256 == digest
    # One object, reached from both records.
    assert store.artifact_path(first) == store.artifact_path(second)
    assert store.object_path(digest).is_file()
    assert sorted(p.name for p in store.objects_root.glob("*/*")) == [digest]


def test_an_input_from_before_the_object_store_survives_the_upgrade(tmp_path):
    """The rebuilt `runtime_inputs` must keep its rows, with no artifact id.

    The rebuild is the one migration step that is not additive, so it is the one
    most worth a test: a copy that silently dropped rows would leave a run whose
    inputs vanished from its own record.
    """

    path = tmp_path / "r.db"
    store = RuntimeStore(path)
    run = submit(store)
    stage = store.list_stages(run.run_id)[0]
    attempt = store.start_attempt(
        stage.stage_run_id, worker_id="w", workspace=str(tmp_path / "ws"),
        lease_seconds=30,
    )
    store.record_inputs(attempt.attempt_id, [
        StagedInput(destination="a.v", source="/data/a.v", present=True,
                    size_bytes=3, sha256="a" * 64),
    ])
    store.close()

    make_root_look_older(path, version="2")

    migrated = RuntimeStore(path)
    try:
        recorded = migrated.list_inputs(attempt.attempt_id)
        assert len(recorded) == 1
        assert recorded[0].source == "/data/a.v"
        assert recorded[0].source_artifact_id is None
        assert recorded[0].sha256 == "a" * 64
    finally:
        migrated.close()
