import io
import json
import shutil
import threading
import zipfile
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openroad_app_data_foundation import bundle, timing_queries
from openroad_app_data_foundation.repository import DataStore
from openroad_app_data_foundation.server import Handler


def snapshot(snapshot_id):
    return {'snapshot_id': snapshot_id, 'design_id': 'chip', 'revision_id': 'rev',
            'run_id': 'run', 'stage': 'finish', 'created_at': '2026-10-01'}


def handler_for(path, store):
    handler = Handler.__new__(Handler)
    handler.path = path
    handler.store = store
    handler._send = Mock()
    return handler


@pytest.mark.parametrize('read_only', [False, True])
def test_health_does_not_borrow_a_pool_reader(tmp_path, read_only):
    path = tmp_path / 'facts.sqlite'
    writer = DataStore(path)
    writer.register({'snapshot': snapshot('s')})
    store = DataStore(path, read_only=True) if read_only else writer
    try:
        handler = handler_for('/health', store)
        handler.read_pool = Mock()
        with writer.connection:
            writer.connection.execute('INSERT INTO snapshots(snapshot_id, payload) VALUES (?, ?)',
                                      ('pending', json.dumps(snapshot('pending'))))
            handler.do_GET()
            code, payload = handler._send.call_args.args
            assert payload['database'] == store.identity()
            assert payload['database']['snapshots'] == 1
        handler.read_pool.connection.assert_not_called()
        assert code == 200
        assert payload['database']['read_only'] is read_only
        assert store.identity()['snapshots'] == 2
    finally:
        if read_only:
            store.close()
        writer.close()


@pytest.mark.parametrize(('route', 'terminal_status', 'expected_borrows'), [
    ('native', 'failed', 0), ('timing', 'failed', 0), ('timing', 'succeeded', 1),
])
def test_long_poll_uses_pool_only_for_committed_timing_results(
        tmp_path, monkeypatch, route, terminal_status, expected_borrows):
    store = DataStore(tmp_path / 'facts.sqlite')
    artifact = {'artifact_id': 'bundle', 'kind': 'data_snapshot', 'run_id': 'run',
                'logical_path': 'bundle.zip', 'category': 'data_snapshot', 'stage': 'finish',
                'sha256': 'a' * 64, 'size_bytes': 1}
    store.register({'snapshot': {**snapshot('s'), 'source_artifacts': [artifact]}})
    in_use = False
    borrows = 0

    @contextmanager
    def connection():
        nonlocal in_use, borrows
        borrows += 1
        in_use = True
        try:
            yield store
        finally:
            in_use = False

    states = iter(['running', terminal_status])

    def run(_):
        assert not in_use
        return {'project_id': f'eda-ai-{route}-query', 'status': next(states), 'design_id': 'chip'}

    def artifacts(_):
        assert not in_use
        return [artifact]

    monkeypatch.setattr(timing_queries.time, 'sleep', lambda _: None)
    handler = handler_for(f'/{route}-queries/run?wait_seconds=120', store)
    handler.execution_client = SimpleNamespace(run=run, artifacts=artifacts)
    handler.read_pool = SimpleNamespace(connection=connection)
    try:
        handler.do_GET()
        code, payload = handler._send.call_args.args
        assert code == 200
        assert payload['data']['status'] == terminal_status
        assert borrows == expected_borrows
        if expected_borrows:
            assert payload['data']['snapshot_ids'] == ['s']
            assert payload['data']['results'][0]['timing_path_count'] == 0
    finally:
        store.close()


@pytest.mark.parametrize('path', ['/snapshots', '/snapshots/s/analyses/timing-overview'])
def test_post_parses_body_before_acquiring_write_lock(path):
    handler = handler_for(path, Mock(read_only=False))
    handler.request_lock = threading.Lock()
    handler._execute_analysis = Mock()

    def read_body():
        assert not handler.request_lock.locked()
        return {'input': 'parsed'}

    def write(*args):
        assert handler.request_lock.locked()
        assert args[-1] == {'input': 'parsed'}
        return {}

    handler._read_body = read_body
    handler.store.register.side_effect = write
    handler._execute_analysis.side_effect = write
    handler.do_POST()
    code, _ = handler._send.call_args.args
    assert code == (201 if path == '/snapshots' else 200)


@pytest.mark.parametrize('blocked_step', ['download', 'extract', 'nested extract'])
def test_bundle_checks_scratch_space_before_writing(tmp_path, monkeypatch, blocked_step):
    nested = io.BytesIO()
    manifest = json.dumps(snapshot('s'))
    with zipfile.ZipFile(nested, 'w') as archive:
        archive.writestr('manifest.json', manifest)
    source = tmp_path / 'source.zip'
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('nested.zip', nested.getvalue())
    size = source.stat().st_size
    client = Mock()
    client.artifacts.return_value = [{'artifact_id': 'bundle', 'size_bytes': size, 'sha256': 'a' * 64}]
    client.download_artifact_to.side_effect = lambda _, __, path: shutil.copyfile(source, path)
    margin = bundle.MIN_FREE_AFTER_BYTES
    free_by_step = {
        'download': [size + margin - 1],
        'extract': [size + margin, len(nested.getvalue()) + margin - 1],
        'nested extract': [size + margin, len(nested.getvalue()) + margin, len(manifest) + margin - 1],
    }
    free = iter(free_by_step[blocked_step])
    monkeypatch.setattr(bundle, 'SCRATCH_DIR', str(tmp_path))
    disk_usage = Mock(side_effect=lambda _: SimpleNamespace(free=next(free)))
    monkeypatch.setattr(bundle.shutil, 'disk_usage', disk_usage)
    with pytest.raises(OSError, match=f'insufficient scratch space to {blocked_step.split()[-1]}'):
        bundle.load_run_bundle(client, 'run', 'bundle')
    assert client.download_artifact_to.call_count == (blocked_step != 'download')
    assert all(call.args == (tmp_path,) for call in disk_usage.call_args_list)
    assert not list(tmp_path.glob('context-import-*'))
