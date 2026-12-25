import asyncio
import hashlib
import hmac

import pytest

import server

KEY = b"testkey-0123456789abcdef0123456789abcdef"


@pytest.fixture
def cookie(tmp_path, monkeypatch):
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "session_key").write_bytes(KEY)
    monkeypatch.setattr(server, "SECRETS", tmp_path / "secrets")
    return hmac.new(KEY, b"assistant-ok", hashlib.sha256).hexdigest()


def send(path, field, cookie, megabytes, declare=False):
    head = (f'--b\r\nContent-Disposition: form-data; name="{field}"; filename="a.bin"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n").encode()
    chunk = b"x" * 1_000_000
    parts = [head] + [chunk] * megabytes + [b"\r\n--b--\r\n"]
    taken, sent = [0], []
    headers = [(b"host", b"localhost:8765"), (b"content-type", b"multipart/form-data; boundary=b"),
               (b"cookie", f"assistant_session={cookie}".encode())]
    if declare:
        headers.append((b"content-length", str(sum(map(len, parts))).encode()))

    async def receive():
        if taken[0] >= len(parts):
            return {"type": "http.disconnect"}
        body = parts[taken[0]]
        taken[0] += 1
        return {"type": "http.request", "body": body, "more_body": taken[0] < len(parts)}

    async def out(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": headers,
             "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 8765), "state": {}}
    asyncio.run(server.app(scope, receive, out))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status, taken[0]


CASES = [("/api/transcribe", "audio", 200, 55)]


@pytest.mark.parametrize("path,field,size,most", CASES)
def test_reading_stops_at_the_limit(cookie, path, field, size, most):
    status, taken = send(path, field, cookie, size)
    assert status == 413 and taken <= most


@pytest.mark.parametrize("path,field,size,most", CASES)
def test_a_declared_oversize_is_refused_before_any_read(cookie, path, field, size, most):
    status, taken = send(path, field, cookie, size, declare=True)
    assert status == 413 and taken == 0
