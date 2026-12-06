"""Exercise HTTP request parsing and JSON responses without a listening socket."""

import json
import threading
from http.client import parse_headers
from io import BytesIO
from types import SimpleNamespace

import pytest
from openroad_app_data_foundation import server
from openroad_app_data_foundation.__main__ import main
from openroad_app_data_foundation.envelope import error_envelope
from openroad_app_data_foundation.repository import DataStore
from openroad_app_data_foundation.server import Handler
from test_data_foundation import pack


def request(handler, method, path, body=None, *, origin=None):
    headers = f'{method} {path} HTTP/1.1\r\nHost: localhost\r\n'
    if origin is not None:
        headers += f'Origin: {origin}\r\n'
        if method == 'OPTIONS':
            headers += 'Access-Control-Request-Method: POST\r\n'
            headers += 'Access-Control-Request-Headers: content-type, authorization\r\n'
    payload = b''
    if body is not None:
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers += f'Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n'
    handler.rfile = BytesIO((headers + '\r\n').encode() + payload)
    handler.wfile = BytesIO()
    handler.handle_one_request()
    response = BytesIO(handler.wfile.getvalue())
    status = int(response.readline().split()[1])
    return status, parse_headers(response), response.read()


def exchange(handler, method, path, body=None):
    status, headers, response_body = request(handler, method, path, body)
    assert headers['Content-Type'] == 'application/json'
    return status, json.loads(response_body)


@pytest.mark.parametrize(('origins', 'origin', 'allowed'), [
    pytest.param((), 'https://web.example', False, id='disabled'),
    pytest.param(('https://preview.example', 'https://web.example'), 'https://web.example', True, id='allowed'),
    pytest.param(('https://web.example',), 'https://web.example:8443', False, id='disallowed'),
    pytest.param(('https://web.example',), None, False, id='no-origin'),
    pytest.param(('*',), '*', False, id='no-wildcard'),
])
def test_cli_cors(tmp_path, monkeypatch, origins, origin, allowed):
    def check(handler_type):
        handler = handler_type.__new__(handler_type)
        for method, path, body, expected_status in (
            ('GET', '/health', None, 200),
            ('POST', '/snapshots', pack(), 201),
            ('OPTIONS', '/snapshots', None, 204 if allowed else 405),
        ):
            status, headers, response_body = request(handler, method, path, body, origin=origin)
            assert status == expected_status
            assert headers.get('Access-Control-Allow-Origin') == (origin if allowed else None)
            assert headers.get('Vary') == ('Origin' if allowed else None)
            preflight = method == 'OPTIONS' and allowed
            assert headers.get('Access-Control-Allow-Methods') == ('GET, POST, OPTIONS' if preflight else None)
            assert headers.get('Access-Control-Allow-Headers') == ('Content-Type, Authorization' if preflight else None)
            if method == 'OPTIONS':
                assert response_body == b''

    def in_memory_server(_address, handler_type):
        return SimpleNamespace(serve_forever=lambda: check(handler_type))

    monkeypatch.setattr(server, 'ThreadingHTTPServer', in_memory_server)
    args = ['--db', str(tmp_path / 'store.sqlite')]
    for allowed_origin in origins:
        args.extend(('--cors-origin', allowed_origin))
    assert main(args) == 0


def test_handler_socket_timeout():
    assert Handler.timeout == 30.0


def test_unexpected_get_exception_returns_json_envelope(monkeypatch):
    handler = Handler.__new__(Handler)

    def fail(path, query):
        raise RuntimeError('unexpected read failure')

    monkeypatch.setattr(handler, '_get', fail)
    path = '/snapshots/snap-1/summary'
    status, payload = exchange(handler, 'GET', path + '?detail=full')
    assert status == 500
    assert payload == error_envelope(path, 'unavailable', 'RuntimeError: unexpected read failure')


@pytest.mark.parametrize('token', ['NaN', 'Infinity', '-Infinity', '1e400'])
def test_post_rejects_nonfinite_json_numbers(tmp_path, token):
    handler = Handler.__new__(Handler)
    handler.store = DataStore(tmp_path / 'store.sqlite')
    handler.request_lock = threading.Lock()
    try:
        status, payload = exchange(handler, 'POST', '/snapshots',
                                   ('{"value": ' + token + '}').encode())
        assert status == 400
        assert payload == {'error': f'non-finite JSON number: {token}'}
    finally:
        handler.store.close()


def test_send_rejects_nonfinite_values_before_writing_response():
    handler = Handler.__new__(Handler)
    handler.wfile = BytesIO()
    with pytest.raises(ValueError):
        handler._send(200, {'value': float('nan')})
    assert handler.wfile.getvalue() == b''


def test_read_only_post_query_accepts_query_string(tmp_path):
    path = tmp_path / 'store.sqlite'
    writer = DataStore(path)
    try:
        writer.register(pack())
    finally:
        writer.close()
    handler = Handler.__new__(Handler)
    handler.store = DataStore(path, read_only=True)
    try:
        status, payload = exchange(handler, 'POST', '/query?foo=1',
                                   {'requests': ['/snapshots/snap-1/summary']})
        assert status == 200
        assert payload['failed_query_count'] == 0
        assert payload['results'][0]['scope']['snapshot_id'] == 'snap-1'
        status, payload = exchange(handler, 'POST', '/query?foo=1', {'requests': []})
        assert status == 400
        assert payload == {'error': 'requests must contain 1 to 20 local snapshot/run query paths'}
    finally:
        handler.store.close()


def test_post_snapshot_with_query_string_registers_under_write_lock(tmp_path, monkeypatch):
    handler = Handler.__new__(Handler)
    handler.store = DataStore(tmp_path / 'store.sqlite')
    handler.request_lock = threading.Lock()
    register = handler.store.register

    def register_locked(value):
        assert handler.request_lock.locked()
        return register(value)

    monkeypatch.setattr(handler.store, 'register', register_locked)
    try:
        status, payload = exchange(handler, 'POST', '/snapshots?foo=1', pack())
        assert status == 201
        assert payload['snapshot']['snapshot_id'] == 'snap-1'
        assert not handler.request_lock.locked()
    finally:
        handler.store.close()


def test_unknown_post_route_returns_json_envelope(tmp_path):
    handler = Handler.__new__(Handler)
    handler.store = DataStore(tmp_path / 'store.sqlite')
    path = '/snapshots/unknown/operation'
    try:
        status, payload = exchange(handler, 'POST', path + '?foo=1', {})
        assert status == 404
        assert payload == error_envelope(path, 'not_found', 'not found')
    finally:
        handler.store.close()
