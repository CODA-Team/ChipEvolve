import base64
import hashlib
import io
import json
import socket
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from eda_ai_client import EdaAiClient, EdaAiError


@pytest.fixture
def client():
    return EdaAiClient(kernel_url='http://127.0.0.1:2000')


def opener(monkeypatch, open_request):
    monkeypatch.setattr('urllib.request.build_opener',
                        lambda *_: SimpleNamespace(open=open_request))


@pytest.mark.parametrize('chunk_size', [None, 32 * 1024])
def test_materialize_streams_large_artifacts_and_replaces_destination(
        tmp_path, monkeypatch, client, chunk_size):
    payload = bytes(range(256)) * (17 * 1024)
    sha256 = hashlib.sha256(payload).hexdigest()
    destination = tmp_path / 'artifact.zip'
    destination.write_bytes(b'previous destination')
    offsets = []
    limit = chunk_size or 64 * 1024

    def open_request(request, *, timeout):
        url = urlsplit(request.full_url)
        assert url.path == '/kernel/runs/run%3A1/artifacts/artifact%2F1/chunk'
        params = parse_qs(url.query)
        offset, size = int(params['offset'][0]), int(params['max_bytes'][0])
        assert size == limit
        offsets.append(offset)
        assert destination.read_bytes() == b'previous destination'
        data = payload[offset:offset + size]
        return io.BytesIO(json.dumps({
            'data_base64': base64.b64encode(data).decode(), 'size_bytes': len(payload),
            'sha256': sha256, 'truncated': offset + len(data) < len(payload),
        }).encode())

    opener(monkeypatch, open_request)
    options = {'chunk_size': chunk_size} if chunk_size else {}
    result = client.materialize_artifact('run:1', 'artifact/1', str(destination), **options)
    assert result == {'path': str(destination), 'size_bytes': len(payload), 'sha256': sha256}
    assert offsets == list(range(0, len(payload), limit))
    assert destination.read_bytes() == payload
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize(('data', 'size', 'sha256', 'truncated', 'error'), [
    (b'', 1, '0' * 64, True, 'stalled'),
    (b'a', 2, hashlib.sha256(b'a').hexdigest(), False, 'size'),
    (b'a', 1, '0' * 64, False, 'SHA-256'),
])
def test_failed_artifact_verification_removes_only_the_temp_file(
        tmp_path, monkeypatch, client, data, size, sha256, truncated, error):
    destination = tmp_path / 'artifact.zip'
    destination.write_bytes(b'original')
    response = {'data_base64': base64.b64encode(data).decode(), 'size_bytes': size,
                'sha256': sha256, 'truncated': truncated}
    opener(monkeypatch, lambda *_, **__: io.BytesIO(json.dumps(response).encode()))
    with pytest.raises(EdaAiError, match=error):
        client.materialize_artifact('run', 'artifact', destination)
    assert destination.read_bytes() == b'original'
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize('submit', [False, True])
@pytest.mark.parametrize('phase', ['open', 'response', 'url_error'])
def test_get_and_post_wrap_socket_timeouts(monkeypatch, client, submit, phase):
    class SlowResponse(io.BytesIO):
        def read(self, *_):
            raise socket.timeout('late response')

    def open_request(*_, **__):
        if phase == 'open':
            raise TimeoutError('connection timed out')
        if phase == 'url_error':
            raise URLError(socket.timeout('connection timed out'))
        return SlowResponse()

    opener(monkeypatch, open_request)
    call = (lambda: client.read_batch(['/snapshots'])) if submit else client.health
    with pytest.raises(EdaAiError, match='timed out'):
        call()


@pytest.mark.parametrize('submit', [False, True])
@pytest.mark.parametrize('body', ['{"status":"partial","missing":["facts"]}', 'upstream error'])
def test_get_and_post_expose_decoded_http_error_payload(monkeypatch, client, submit, body):
    def open_request(request, **_):
        raise HTTPError(request.full_url, 503, 'unavailable', {}, io.BytesIO(body.encode()))

    opener(monkeypatch, open_request)
    call = (lambda: client.read_batch(['/snapshots'])) if submit else client.health
    with pytest.raises(EdaAiError) as error:
        call()
    assert error.value.status == 503
    assert error.value.payload == (json.loads(body) if body.startswith('{') else None)
    assert EdaAiError('other failure').payload is None


@pytest.mark.parametrize(('timeout', 'wait', 'expected'), [(60, 120.0, 135), (180, 120, 180), (60, 0, 60)])
def test_native_query_timeout_covers_server_wait(monkeypatch, client, timeout, wait, expected):
    client.timeout = timeout

    def open_request(request, *, timeout):
        assert timeout == expected
        assert parse_qs(urlsplit(request.full_url).query)['wait_seconds'] == [str(int(wait))]
        return io.BytesIO(b'{"status":"succeeded"}')

    opener(monkeypatch, open_request)
    assert client.get_native_query('run', wait_seconds=wait) == {'status': 'succeeded'}


@pytest.mark.parametrize(("timeout", "expected"), [(60, 135), (180, 180)])
def test_pin_geometry_allows_for_synchronous_native_wait(monkeypatch, client, timeout, expected):
    client.timeout = timeout

    def open_request(request, *, timeout):
        assert timeout == expected
        assert request.get_method() == "POST"
        assert urlsplit(request.full_url).path == "/snapshots/s/analyses/pin-engineering"
        return io.BytesIO(b'{"status":"available"}')

    opener(monkeypatch, open_request)
    assert client.create_analysis("s", "pin-engineering", {"name": "a/Q"})["status"] == "available"
