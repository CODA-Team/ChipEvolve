"""SQLite connection settings and bounded per-store caches."""

import sqlite3

import pytest

from openroad_app_data_foundation.repository import (
    _COUNT_CACHE_MAX,
    _SNAPSHOT_CACHE_MAX,
    DataStore,
)
from test_data_foundation import pack


def test_writable_store_enforces_foreign_keys_and_checkpoints_wal(tmp_path):
    path = tmp_path / 'store.sqlite'
    wal = tmp_path / 'store.sqlite-wal'
    writer = DataStore(path)
    reader = DataStore(path, read_only=True)
    try:
        try:
            assert writer.connection.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
            assert writer.connection.execute('PRAGMA foreign_keys').fetchone()[0] == 1
            with writer.connection, pytest.raises(sqlite3.IntegrityError, match='FOREIGN KEY'):
                writer.connection.execute('INSERT INTO records VALUES (?, ?, ?, ?, ?)',
                                          ('missing', 'entities', 'instance', 0, '{}'))

            writer.register(pack())
            assert wal.stat().st_size > 0
        finally:
            writer.close()
        assert wal.stat().st_size == 0
        assert reader.snapshot('snap-1')['record_counts']['entities'] == 2
    finally:
        reader.close()


@pytest.mark.parametrize(('configured', 'expected'), [(None, -65536), ('4096', -4096)])
def test_sqlite_page_cache_budget(tmp_path, monkeypatch, configured, expected):
    if configured is None:
        monkeypatch.delenv('DF_SQLITE_CACHE_KIB', raising=False)
    else:
        monkeypatch.setenv('DF_SQLITE_CACHE_KIB', configured)
    path = tmp_path / 'store.sqlite'
    writer = DataStore(path)
    try:
        assert writer.connection.execute('PRAGMA cache_size').fetchone()[0] == expected
    finally:
        writer.close()
    reader = DataStore(path, read_only=True)
    try:
        assert reader.connection.execute('PRAGMA cache_size').fetchone()[0] == expected
    finally:
        reader.close()


def test_snapshot_cache_evicts_least_recently_used_snapshot(tmp_path):
    store = DataStore(tmp_path / 'store.sqlite')
    value = pack()
    try:
        for index in range(_SNAPSHOT_CACHE_MAX + 1):
            snapshot_id = f'snap-{index}'
            store.register({'snapshot': {**value['snapshot'], 'snapshot_id': snapshot_id},
                            'entities': value['entities']})
            if index == _SNAPSHOT_CACHE_MAX:
                assert len(store.records('snap-0', 'entities')) == 2
            assert len(store.records(snapshot_id, 'entities')) == 2

        assert len(store._snapshot_cache) == 256
        assert 'snap-0' in store._snapshot_cache
        assert 'snap-1' not in store._snapshot_cache
    finally:
        store.close()


def test_count_cache_evicts_least_recently_used_filter(tmp_path):
    store = DataStore(tmp_path / 'store.sqlite')
    where = 'record_id = ?'
    try:
        store.register(pack())
        for index in range(_COUNT_CACHE_MAX):
            assert store.count_records('snap-1', 'entities', where=where, params=(f'absent-{index}',)) == 0

        assert store.count_records('snap-1', 'entities', where=where, params=('absent-0',)) == 0
        assert store.count_records('snap-1', 'entities', where=where, params=('top/u1',)) == 1

        assert len(store._count_cache) == 2048
        assert ('snap-1', 'entities', where, ('absent-0',)) in store._count_cache
        assert ('snap-1', 'entities', where, ('absent-1',)) not in store._count_cache
    finally:
        store.close()
